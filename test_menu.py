from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from activity import Activity, Step, command, describe, plain
import dial
import remote
import screen
from PIL import Image, ImageChops, ImageColor, ImageDraw
from menu import Ask, Comments, Menu, Merge
from sessions import NEW, Project, Session, destinations, open_thread

URL = "https://github.com/o/r/pull/7"

# Tests must never press keys on this Mac or ask for permission to.
patch("dictation.allowed", return_value=False).start()
patch("dictation.press").start()


def setUpModule():
    front = patch("dial.front", return_value=1)  # T3 is the app in front.
    front.start()
    unittest.addModuleCleanup(front.stop)


class Now:
    """Run submitted work at once, in place of a thread pool."""
    def submit(self, work):
        from concurrent.futures import Future
        future = Future()
        try:
            future.set_result(work())
        except Exception as exc:
            future.set_exception(exc)
        return future


def thread(status="completed", prs=(), git=True):
    return Session("t", "Project", "A thread", status, "", "", prs=prs, git=git)


def pr(**changes):
    node = dict(isResolved=False, path="src/a.py", line=3,
                comments={"nodes": [dict(author={"login": "maya"}, bodyText="Fix\nthis", url="c1")]},
                last={"totalCount": 1, "nodes": [{"viewerDidAuthor": False}]})
    base = dict(number=7, title="PR", state="OPEN", isDraft=False, mergeable="MERGEABLE",
                mergeStateStatus="CLEAN", reviewDecision=None, headRefOid="abc", baseRefName="main",
                commits={"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]},
                reviewThreads={"pageInfo": {"hasNextPage": False},
                               "nodes": [node, {**node, "isResolved": True}]})
    return remote.parse_pr(URL, {"viewerDefaultMergeMethod": "SQUASH",
                                 "pullRequest": {**base, **changes}})


def choose(menu, label):
    """Turn to a label and press, drawing every page on the way."""
    current = menu.screens[-1]
    labels = [i.label for i in current.items()]
    menu.turn(labels.index(label) - current.index, 0)
    screen.encode(screen.render_page(menu.page()), 32)
    menu.press(0)


def labels(menu):
    return [i.label for i in menu.screens[-1].items()]


class MenuTests(unittest.TestCase):
    def test_compact_and_fork(self):
        source = Session("a-1", "P", "T", "completed", "https://app.t3.codes/threads/env/a-1", "")
        menu = Menu(Now())
        with patch("remote.pending", return_value=None), patch("remote.subprocess.run") as run:
            menu.open(source, 0)
            choose(menu, "Compact")
        self.assertEqual((run.call_args.args[0][-2:], run.call_args.kwargs["input"]), (["a-1", "-"], b"/compact"))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "userdata").mkdir()
            conn = sqlite3.connect(Path(folder) / "userdata/statev2.sqlite")
            conn.execute("CREATE TABLE orchestration_v2_projection_runs (run_id, thread_id, ordinal, status)")
            conn.commit()
            with patch("remote.HOME", Path(folder)), patch("remote.dispatch") as send, patch("remote.open_thread") as opened:
                with self.assertRaisesRegex(remote.ActionError, "Nothing to fork"):
                    remote.fork(source)
                conn.executemany("INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?)", [
                    ("r1", "a-1", 1, "completed"), ("r2", "a-1", 2, "interrupted"),
                    ("r3", "a-1", 3, "cancelled"), ("other", "b", 9, "completed")])
                conn.commit()
                conn.close()
                menu = Menu(Now())
                menu.open(source, 0)
                choose(menu, "Fork")
            sent, copy = send.call_args.args[0], opened.call_args.args[0]
            self.assertEqual((sent["type"], sent["sourceThreadId"], sent["sourcePoint"]),
                             ("thread.fork", "a-1", {"type": "run", "runId": "r2"}))
            self.assertEqual(copy.id, sent["targetThreadId"])
            self.assertEqual(copy.link, f"https://app.t3.codes/threads/env/{copy.id}")

    def opened(self, *args, **kwargs):
        menu = Menu(Now())
        menu.open(thread(*args, **kwargs), 0)
        menu.poll(0)
        return menu

    def test_actions_match_the_thread(self):
        self.assertEqual(labels(self.opened()), ["Back", "Dictate", "Read messages", "Create PR", "Settle", "Change model", "Compact", "Fork"])
        self.assertEqual(labels(self.opened(git=False)), ["Back", "Dictate", "Read messages", "Settle", "Change model", "Compact", "Fork"])
        menu = Menu(Now())
        menu.open(thread("running"), 0)
        self.assertEqual(labels(menu), ["Back", "Dictate", "Read messages", "Stop", "Create PR", "Change model", "Compact"])
        with patch("remote.pull_request", return_value=pr()):
            self.assertEqual(labels(self.opened(prs=(URL,)))[3:6], ["Comments", "Merge PR", "Settle"])
        with patch("remote.pull_request", return_value=pr(state="MERGED")):
            self.assertEqual(labels(self.opened(prs=(URL,)))[3], "Settle")

    @patch("remote.dispatch")
    def test_stop_a_running_turn(self, send):
        menu = self.opened("running")
        choose(menu, "Stop")
        send.assert_called_once_with({"type": "thread.stop", "threadId": "t"})
        self.assertEqual(menu.page().body, "Stopping…")
        menu.poll(0)
        self.assertEqual((menu.page().body, menu.page().tone), ("Stopped", "completed"))
        # If the turn ends first, Stop leaves and Back is selected instead.
        send.reset_mock()
        menu = self.opened("running")
        menu.turn(3, 0)
        menu.sync([thread()])
        self.assertNotIn("Stop", labels(menu))
        menu.press(0)
        self.assertFalse(menu.active)
        send.assert_not_called()

    @patch("remote.settle")
    def test_settled_thread_is_not_shown_again(self, settle):
        settle.return_value = None
        menu = self.opened()
        choose(menu, "Settle")
        self.assertEqual(menu.page().body, "Settling…")
        menu.poll(0)
        self.assertEqual((menu.active, menu.changed, menu.left), (False, True, "t"))
        # The list can lose the thread before T3 replies.
        menu = self.opened()
        choose(menu, "Settle")
        menu.sync([menu.thread])
        self.assertTrue(menu.active)
        menu.sync([])
        menu.poll(0)
        self.assertFalse(menu.active)
        # A failure is still reported.
        settle.side_effect = remote.ActionError("T3 refused that")
        menu = self.opened()
        choose(menu, "Settle")
        menu.poll(0)
        menu.sync([])
        self.assertEqual((menu.page().body, menu.left), ("T3 refused that", None))

    @patch("remote.settle", return_value=None)
    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    @patch("dial.open_thread")
    def test_dial_moves_on_after_settling(self, opened, encode, send, random, settle):
        menu = self.opened()
        gone, other = menu.thread, replace(menu.thread, id="u", title="Other")
        usb, pool = Mock(in_waiting=0), Mock()
        pool.submit.return_value.result.return_value = [gone, other]
        def lines():
            yield b"DIAL1 0"
            yield b"ACK 2"
            choose(menu, "Settle")
            pool.submit.return_value.done.return_value = False  # The next scan is slow.
            yield b""
            for number in range(3, 9):
                yield b"ACK %d" % number
            raise EOFError
        usb.readline.side_effect = lines()
        with patch("dial.monotonic", return_value=1), patch("builtins.print"), patch("dial.Activity"), \
                self.assertRaises(EOFError):
            dial.run(usb, [], pool, menu=menu)
        opened.assert_called_once_with(other)
        # The actions, then straight to the thread beside it.
        cards = [c.args[2] for c in send.call_args_list]
        self.assertEqual([c.kind if isinstance(c, dial.Page) else c[1] for c in cards],
                         ["Loading sessions", "menu", "Other"])

    @patch("dial.open_thread")
    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_live_settle_before_reply(self, encode, send, random, opened):
        menu = self.opened()
        gone, other = menu.thread, replace(menu.thread, id="u", title="Other")
        usb, pool, live, desktop = Mock(in_waiting=0), Mock(), Mock(), Mock()
        pool.submit.return_value.result.return_value = [gone, other]
        desktop.poll.return_value = None
        live.poll.side_effect = lambda *a, **kw: [other] if menu.leaving else None

        def lines():
            yield b"DIAL1 0"
            yield b"ACK 2"
            menu.pool = Mock()
            menu.pool.submit.return_value.done.return_value = False
            choose(menu, "Settle")
            yield b"ACK 3"
            yield b"ACK 4"
            opened.assert_not_called()
            yield b"ACK 5"
            raise EOFError

        usb.readline.side_effect = lines()
        with patch("dial.monotonic", return_value=1), patch("builtins.print"), patch("dial.Activity"), \
                self.assertRaises(EOFError):
            dial.run(usb, [], pool, desktop, menu, live)
        opened.assert_called_once_with(other)
        desktop.requested.assert_called_once_with(other.id, 1)

    @patch("remote.merge", return_value="Merged")
    @patch("remote.pull_request")
    def test_merge_needs_a_deliberate_choice(self, load, merge):
        load.return_value = pr()
        menu = self.opened(prs=(URL,))
        choose(menu, "Merge PR")
        menu.press(0)  # A bounce lands on Cancel.
        merge.assert_not_called()
        choose(menu, "Merge PR")
        choose(menu, "Merge #7")
        merge.assert_called_once_with(pr())
        menu.poll(0)
        self.assertEqual(menu.page().body, "Merged")
        self.assertTrue(menu.changed)
        menu.poll(5)
        self.assertFalse(menu.active)

    @patch("remote.merge")
    @patch("remote.pull_request")
    def test_blocked_or_unknown_pr_cannot_merge(self, load, merge):
        for state in (pr(isDraft=True), pr(mergeable="CONFLICTING"), pr(mergeStateStatus="BLOCKED")):
            load.return_value = state
            menu = self.opened(prs=(URL,))
            choose(menu, "Merge PR")
            self.assertEqual(len(menu.screens), 1)
        load.side_effect = remote.ActionError("GitHub didn’t respond")
        choose(self.opened(prs=(URL,)), "Merge PR")
        merge.assert_not_called()

    @patch("remote.ask")
    @patch("remote.pull_request", return_value=pr())
    def test_fix_comment_sends_link_not_text(self, load, ask):
        menu = self.opened(prs=(URL,))
        choose(menu, "Comments")
        self.assertIn("Fix this", menu.page().body)
        self.assertEqual((menu.page().header, menu.page().button, menu.page().place), ("a.py:3", "Fix it", ""))
        menu.tap(0)  # Swiping must never send anything.
        ask.assert_not_called()
        menu.press(0)
        self.assertIn("c1", ask.call_args.args[1])
        self.assertNotIn("Fix this", ask.call_args.args[1])

    def ask(self, *questions):
        menu = Menu(Now())
        with patch("remote.pending", return_value=("r", questions)):
            menu.open(thread("waiting"), 0)
        return menu

    def test_back_leaves_a_question(self):
        options = remote.Option("A", "", "a"), remote.Option("B", "", "b")
        menu = self.ask(*(remote.Question(x, x, x, options, False, 1) for x in ("one", "two")))
        self.assertEqual(labels(menu)[0], "Back")
        self.assertEqual(menu.page().items[menu.page().index].label, "A")
        menu.press(1)
        self.assertEqual(menu.page().body, "two")
        menu.turn(-1, 2, stay=True)
        menu.press(2)
        self.assertEqual(menu.page().body, "one")
        menu.turn(-1, 3, stay=True)
        menu.leave(4)
        self.assertFalse(menu.active)

    @patch("remote.answer")
    def test_answers_every_question_once(self, answer):
        a, b = remote.Option("A", "", "a"), remote.Option("B", "why", "b")
        menu = self.ask(remote.Question("one", "One", "x " * 120, (a, b), False, 1),
                        remote.Question("two", "Two", "Pick some", (a, b), True, 1))
        choose(menu, "See answers")
        choose(menu, "B")
        self.assertNotIn("Send", labels(menu))
        choose(menu, "B")
        choose(menu, "A")
        menu.tap(0)  # Back to the first question to change it.
        choose(menu, "A")
        choose(menu, "A")
        answer.assert_not_called()
        choose(menu, "Send")
        answer.assert_called_once_with("t", "r", {"one": "a", "two": ["a"]})
        menu.press(0)
        self.assertEqual(answer.call_count, 1)

    def test_leaves_when_answered_elsewhere(self):
        q = remote.Question("one", "One", "?", (remote.Option("A", "", "a"),), False, 1)
        menu = self.ask(q)
        self.assertIsInstance(menu.screens[0], Ask)
        menu.sync([thread("waiting")])
        self.assertTrue(menu.active)
        menu.sync([thread("running")])
        self.assertFalse(menu.active)

    def test_approvals_stay_on_the_mac(self):
        menu = self.ask()
        self.assertEqual(labels(menu), ["Back", "Read messages", "Show on Mac"])
        choose(menu, "Show on Mac")
        self.assertTrue(menu.open_on_mac)


class NewThreadTests(unittest.TestCase):
    PROJECTS = Project("p1", "One", "/one"), Project("p2", "Two", "/two")

    @patch("dial.open_thread")
    @patch("dial.order_threads", side_effect=lambda items: items)
    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_choose_a_project_then_create(self, encode, send, random, order, opened):
        made = replace(thread("idle"), id="n", title="New thread")
        usb, pool, menu = Mock(in_waiting=0), Mock(), Menu(Now())
        pool.submit.return_value.result.return_value = [thread()]
        # Turn to the new card, press, turn to the second project and press.
        def lines():
            yield from (b"DIAL1 0", b"ACK 2", b"ACK 3", b"TURN 1", b"ACK 4", b"", b"", b"")
            opened.assert_not_called()  # There is nothing to open yet.
            yield from (b"OPEN 4", b"ACK 5", b"TURN 1", b"", b"ACK 6")
            create.assert_not_called()
            pool.submit.return_value.done.return_value = False  # The next scan is slow.
            yield from (b"OPEN 6", b"", b"ACK 7", b"ACK 8", b"", b"")
            raise EOFError
        usb.readline.side_effect = lines()
        from itertools import count
        clock = count(0, .1)
        with patch("menu.destinations", return_value=self.PROJECTS), patch("remote.new_thread", return_value=made) as create, \
                patch("dial.monotonic", side_effect=lambda: next(clock)), patch("builtins.print"), \
                patch("dial.Activity"), self.assertRaises(EOFError):
            dial.run(usb, [], pool, menu=menu)
        create.assert_called_once_with(self.PROJECTS[1])
        opened.assert_not_called()  # Creating it already did.
        cards = [c.args[2] for c in send.call_args_list]
        self.assertEqual([c.project for c in cards if isinstance(c, dial.Page) and c.kind == "menu"], ["One", "Two"])
        self.assertEqual((cards[-1][0], cards[-1][3], len(cards[-1][4])), ("Project", 1, 3))

    def test_back_and_failure(self):
        for create in (None, remote.ActionError("T3 refused that")):
            menu = Menu(Now())
            with patch("menu.destinations", return_value=self.PROJECTS), patch("remote.new_thread", side_effect=create) as new:
                menu.open(NEW, 0)
                menu.sync([])  # It is never in the list of threads.
                choose(menu, "One" if create else "Back")
                menu.poll(0)
            self.assertEqual(new.called, bool(create))
            self.assertIsNone(menu.made)
            self.assertEqual(menu.page().body if menu.active else "", str(create or ""))
        with patch("menu.destinations", side_effect=sqlite3.OperationalError), patch("builtins.print"):
            menu.open(NEW, 0)
        self.assertEqual((menu.active, menu.notice), (False, "T3 unavailable"))

    def test_uses_the_settings_and_projects_of_t3(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "userdata").mkdir()
            (home / "userdata/environment-id").write_text("env")
            settings = home / "userdata/settings.json"
            settings.write_text("{}")
            conn = sqlite3.connect(home / "userdata/statev2.sqlite")
            conn.executescript("""
                CREATE TABLE projection_projects
                  (project_id, title, workspace_root, favicon_path, created_at, deleted_at, archived_at);
                CREATE TABLE orchestration_v2_projection_threads
                  (thread_id, project_id, created_at, updated_at, deleted_at, payload_json);
                INSERT INTO orchestration_v2_projection_threads VALUES
                  ('a', 'p1', 3, 3, NULL, '{"createdBy":"user","creationSource":"web","modelSelection":{"model":"mine"}}'),
                  ('b', 'p1', 4, 4, NULL, '{"createdBy":"agent","creationSource":"mcp","modelSelection":{"model":"other"}}');
            """)
            conn.executemany("INSERT INTO projection_projects VALUES (?, ?, ?, NULL, ?, NULL, ?)", [
                ("p0", "Unused", "/unused", 1, None), ("p1", "Used", folder, 1, None),
                ("p2", "Gone", "/gone", 9, 9), ("p3", "No project", str(home / "scratch"), 9, None)])
            conn.commit()
            conn.close()
            with patch("sessions.HOME", home), patch("remote.HOME", home), patch("remote.dispatch") as send, \
                    patch("remote.open_thread") as opened:
                found = destinations()
                self.assertEqual([p.name for p in found], ["Used", "Unused"])
                self.assertEqual([p.name for p in destinations([folder])], ["Used"])
                made = remote.new_thread(found[0])
                sent = send.call_args.args[0]
                self.assertEqual((sent["type"], sent["projectId"], sent["threadId"], sent["modelSelection"], sent["branch"]),
                                 ("thread.create", "p1", made.id, {"model": "mine"}, None))
                self.assertEqual(made.link, f"https://app.t3.codes/threads/env/{made.id}")
                opened.assert_called_once_with(made)
                settings.write_text(json.dumps({"defaultRuntimeMode": "auto", "projectSettingsOverrides": {
                    "p1": {"defaultModelSelection": {"model": "set"}}}}))
                remote.new_thread(found[0])
                sent = send.call_args.args[0]
                self.assertEqual((sent["modelSelection"], sent["runtimeMode"]), ({"model": "set"}, "auto"))


class RemoteTests(unittest.TestCase):
    def test_reads_pending_question(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db"
            conn = sqlite3.connect(path)
            conn.executescript("""
                CREATE TABLE orchestration_v2_projection_runtime_requests
                  (runtime_request_id, thread_id, node_id, kind, status, created_at);
                CREATE TABLE orchestration_v2_projection_turn_items (node_id, type, payload_json);
                INSERT INTO orchestration_v2_projection_runtime_requests VALUES
                  ('old', 't', 'n0', 'user_input', 'resolved', 1),
                  ('new', 't', 'n1', 'user_input', 'pending', 2),
                  ('cmd', 'u', 'n2', 'command', 'pending', 2);
            """)
            conn.execute("INSERT INTO orchestration_v2_projection_turn_items VALUES (?, ?, ?)",
                         ("n1", "user_input_request", json.dumps({"questions": [{
                             "id": "q", "header": "H", "question": "Q?", "multiSelect": True,
                             "options": [{"label": "A", "description": "A"}]}]})))
            conn.commit()
            conn.close()
            request, (question,) = remote.pending("t", path)
            self.assertEqual((request, question.id, question.multiple), ("new", "q", True))
            self.assertEqual(question.options, (remote.Option("A", "", "A"),))
            self.assertEqual(remote.pending("u", path), ("cmd", ()))
            self.assertIsNone(remote.pending("missing", path))

    @patch("remote.subprocess.run")
    @patch("remote.pending", return_value=("r", ()))
    def test_message_never_answers_a_question(self, pending, run):
        with self.assertRaises(remote.ActionError):
            remote.create_pr("t")
        run.assert_not_called()

    @patch("remote.pull_request")
    @patch("remote.gh")
    def test_merge_pins_the_commit(self, gh, load):
        load.return_value = pr(state="MERGED")
        self.assertEqual(remote.merge(pr()), "Merged")
        self.assertEqual(gh.call_args.args,
                         ("pr", "merge", URL, "--squash", "--match-head-commit", "abc"))

    def test_status_lines(self):
        failed = {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]}
        self.assertEqual(pr(commits=failed).warning, "Checks failed")
        self.assertEqual(pr(commits=failed, mergeStateStatus="BLOCKED").problem, "Checks failed")
        self.assertEqual(pr().warning, "1 open comment")
        self.assertEqual(pr().comments[0].place, "a.py:3")

    def test_answered_comments_are_not_open(self):
        def left(count, mine):
            node = dict(isResolved=False, path="a.py", line=3,
                        comments={"nodes": [dict(author={"login": "maya"}, bodyText="Fix", url="c1")]},
                        last={"totalCount": count, "nodes": [{"viewerDidAuthor": mine}]})
            found = pr(reviewThreads={"pageInfo": {"hasNextPage": False}, "nodes": [node]})
            return len(found.comments), found.warning
        self.assertEqual(left(2, True), (0, ""))
        self.assertEqual(left(3, False), (1, "1 open comment"))  # The reviewer wrote back.
        self.assertEqual(left(1, True), (1, "1 open comment"))   # A comment of one's own, with no reply yet.

    @patch("sessions.subprocess.run")
    def test_opens_threads_started_from_the_cli(self, run):
        t = Session("mcp:5f", "P", "T", "completed",
                    "https://app.t3.codes/threads/machine/mcp%3A5f", "")
        open_thread(t)
        self.assertEqual(run.call_args.args[0][-1], t.link)


class MessageTests(unittest.TestCase):
    LONG = "Line one.\n\n" * 40

    def source(self, *rows):
        """Replace T3's record with (type, text) rows, newest first."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "state.sqlite"
        db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE orchestration_v2_projection_turn_items"
                   "(turn_item_id, thread_id, ordinal, type, payload_json)")
        db.execute("CREATE TABLE orchestration_v2_projection_threads(thread_id, payload_json)")
        db.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t', '{\"providerInstanceId\":\"codex\"}')")
        def add(ordinal, kind, text, sender="user"):
            db.execute("INSERT INTO orchestration_v2_projection_turn_items VALUES (?,?,?,?,?)",
                       (f"i{ordinal}", "t", ordinal, kind, json.dumps({"text": text, "createdBy": sender})))
        for i, row in enumerate(rows):
            add(1000 - i, *row)
        real = Activity
        patcher = patch("menu.Activity", side_effect=lambda: real(path))
        patcher.start()
        self.addCleanup(patcher.stop)
        return add

    def opened(self, status="completed"):
        menu = Menu(Now())
        menu.open(thread(status), 0)
        choose(menu, "Read messages")
        reading = menu.screens[-1]
        self.addCleanup(lambda: reading.source.conn.close())
        return menu

    def test_actions_come_before_the_conversation(self):
        self.source(("assistant_message", "Hi"))
        for status in ("completed", "running"):
            reading = self.opened(status)
            self.assertEqual(reading.page().kind, "reader")
            reading.press(0, hold=True)
            self.assertEqual((labels(reading)[1], reading.page().index), ("Starting…", 1))
            menu = Menu(Now())
            menu.open(thread(status), 0)
            self.assertIn("Compact", labels(menu))
            menu.back()
            self.assertFalse(menu.active)

    def test_conversation_without_commands(self):
        self.source(("command_execution", "make"), ("assistant_message", self.LONG), ("command_execution", "ls"),
                    ("user_message", "Do it"), ("assistant_message", " "), ("assistant_message", "Shall I?"),
                    ("reasoning", ""), ("assistant_message", "Hi"), ("user_message", "Hello", "agent"))
        menu = self.opened()
        stops = len(menu.page().items)
        self.assertGreater(stops, 3)
        # It starts at the top of the newest message, at the right end of the ring.
        self.assertEqual((menu.page().header, menu.page().index), ("Codex", 0))
        self.assertEqual(menu.page().step, (4, 5, 0, 1))
        seen = []
        for _ in range(4):
            menu.turn(-1, 0)
            seen.append((menu.page().header, menu.page().body))
        self.assertEqual(seen, [("You", "Do it"), ("Codex", "Shall I?"), ("Codex", "Hi"),
                                ("Other agent", "Hello")])
        self.assertEqual(menu.page().voices, ("other", "agent", "agent", "user", "agent"))
        menu.turn(-9, 0)
        self.assertEqual((menu.page().body, menu.page().step), ("Hello", (0, 5, 0, 1)))
        # Clockwise comes back down to the top of the newest, then through it.
        menu.turn(4, 0)
        self.assertEqual((menu.page().index, menu.page().step), (0, (4, 5, 0, 1)))
        menu.turn(99, 0)
        self.assertEqual((menu.page().index, menu.page().step), (stops - 1, (4, 5, 0, 1)))

    def test_very_long_message_is_whole(self):
        text = "\n\n".join(f"Paragraph {i} says something." for i in range(400))
        self.source(("assistant_message", "Done"), ("assistant_message", text), ("assistant_message", "Go"))
        menu = self.opened()
        # Going up enters the message at its end.
        menu.turn(-1, 0)
        self.assertEqual(menu.page().index, len(menu.page().items) - 1)
        self.assertIn("Paragraph 399", menu.page().body)
        seen = [menu.page().body]
        while menu.page().body != "Go":
            menu.turn(-1, 0)
            if menu.page().body != seen[0]:
                seen.insert(0, menu.page().body)
        self.assertGreater(len(seen), 3)
        self.assertEqual("".join("".join(seen[1:]).split()), "".join(text.split()))

    def test_read_then_act(self):
        self.source(("assistant_message", self.LONG))
        menu = self.opened()
        menu.turn(3, 0)
        page = menu.page()
        self.assertEqual((page.kind, page.hint), ("reader", "Press to go back"))
        menu.tap(0)  # Touching is only for swiping here.
        self.assertEqual(menu.page(), page)
        menu.press(0)
        self.assertEqual(menu.page().items[menu.page().index].label, "Read messages")
        menu.tap(0)  # The same as a press.
        self.assertEqual(menu.page().kind, "reader")
        self.addCleanup(menu.screens[-1].source.conn.close)
        menu.press(0)
        choose(menu, "Back")
        self.assertFalse(menu.active)

    def test_turning_left_from_back_leaves(self):
        menu = Menu(Now())
        label = lambda: menu.page().items[menu.page().index].label
        menu.open(thread(), 10)
        self.assertEqual(label(), "Back")
        menu.turn(-1, 10.1)  # Too soon after opening to mean it.
        self.assertTrue(menu.active)
        menu.turn(2, 10.2)
        menu.turn(-99, 10.3)
        for now in (10.35, 10.5):  # The rest of a fast spin.
            menu.turn(-1, now)
            self.assertEqual(label(), "Back")
        menu.turn(1, 11)
        self.assertEqual(label(), "Dictate")
        menu.turn(-1, 12)
        self.assertTrue(menu.active)
        menu.turn(-1, 12.3)
        self.assertFalse(menu.active)
        # A dial that slides the menu away says when.
        menu.open(thread(), 13)
        menu.turn(1, 13)
        menu.leave(13)
        self.assertTrue(menu.active)
        menu.turn(-99, 14, stay=True)
        menu.turn(-1, 19, stay=True)
        self.assertTrue(menu.active)
        menu.leave(19)
        self.assertFalse(menu.active)
        menu.leave(19)
        # The far end never leaves. Cancel comes first when merging, and is selected.
        menu.open(thread(), 20)
        menu.push(Merge(menu, pr()))
        self.assertEqual(label(), "Cancel")
        for now in range(21, 26):
            menu.turn(1, now)
        self.assertEqual(label(), "Merge #7")
        menu.turn(-1, 27)
        menu.turn(-1, 28)
        self.assertEqual((label(), len(menu.screens)), ("Back", 1))

    def test_change_model(self):
        effort = lambda *ids: {"optionDescriptors": [{"id": "effort", "options": [{"id": x} for x in ids]}]}
        listed = [{"slug": "a", "name": "A", "aliases": ["a-1"], "capabilities": effort("low", "high")},
                  {"slug": "b", "name": "B", "capabilities": effort("low", "high")},
                  {"slug": "c", "name": "C", "capabilities": effort("low")},
                  {"slug": "old", "name": "Old", "isLegacy": True}, {"slug": "h", "name": "Hidden"}]
        on = {"enabled": True, "installed": True, "status": "ready"}
        config = {"providers": [{"instanceId": "x", "displayName": "Ex", "models": [{"slug": "b", "name": "B2"}], **on},
                                {"instanceId": "off", "models": [{"slug": "z", "name": "Z"}], **on, "enabled": False},
                                {"instanceId": "p", "displayName": "Pro", "models": listed, **on}],
                  "settings": {"providerModelPreferences": {"p": {"hiddenModels": ["h"], "modelOrder": ["c"]}}}}
        now = {"instanceId": "p", "model": "a-1", "options": [{"id": "effort", "value": "high"}, {"id": "gone", "value": 1}]}
        found = remote.parse_models(config, now)
        self.assertEqual([(m.name, m.current) for m in found], [("C", False), ("A", True), ("B", False), ("B2", False)])
        # Keep the options the model has. T3 fills in the rest.
        self.assertEqual([m.selection for m in found], [
            {"instanceId": "p", "model": "c"}, now,
            {"instanceId": "p", "model": "b", "options": [{"id": "effort", "value": "high"}]},
            {"instanceId": "x", "model": "b"}])
        self.assertEqual([m.name for m in remote.parse_models(config, {"instanceId": "p", "model": "old"})], ["C", "A", "B", "Old", "B2"])
        with self.assertRaises(remote.ActionError):
            remote.parse_models({**config, "providers": []}, now)
        # T3 refuses another provider during a turn.
        for status, detail, note in (("running", "Ex, after this turn", "Wait for this turn"), ("completed", "Ex", "B2")):
            menu = Menu(Now())
            menu.open(thread(status), 0)
            with patch("remote.models", return_value=found), patch("remote.dispatch") as send:
                choose(menu, "Change model")
                menu.poll(0)
                self.assertEqual(menu.page().items[-1].detail, detail)
                choose(menu, "B2")
                menu.poll(0)
            self.assertEqual((menu.page().body, send.called), (note, status != "running"))
        for label, sent in (("B", True), ("A", False), ("Back", False)):
            menu = Menu(Now())
            menu.open(thread(), 0)
            with patch("remote.models", return_value=found), patch("remote.dispatch") as send:
                choose(menu, "Change model")
                self.assertEqual(menu.page().index, 1)
                menu.poll(0)
                page = menu.page()
                self.assertEqual((page.items[page.index].label, page.items[page.index].detail), ("A", "Current model"))
                choose(menu, label)
                menu.poll(0)
            if sent:
                send.assert_called_once_with({"type": "thread.model-selection.set", "threadId": "t",
                                              "modelSelection": found[2].selection})
                self.assertEqual(menu.page().body, "B")
            else:
                send.assert_not_called()
                self.assertIn("Change model", labels(menu))
        with patch("remote.models", side_effect=remote.ActionError("Couldn’t reach T3")):
            choose(menu, "Change model")
            menu.poll(0)
        self.assertEqual(labels(menu), ["Back", "Couldn’t reach T3"])
        menu.press(0)  # Nothing to choose.
        self.assertEqual(labels(menu), ["Back", "Couldn’t reach T3"])

    def comments(self, *texts):
        menu = Menu(Now())
        menu.open(thread(), 0)
        found = tuple(remote.Comment("maya", f"a.py:{i}", x, f"c{i}") for i, x in enumerate(texts, 1))
        menu.push(Comments(menu, replace(pr(), comments=found)))
        return menu

    @patch("remote.ask")
    def test_comments_start_with_a_list(self, ask):
        menu = self.comments("First", "Second")
        first = "t", menu.page()
        self.assertEqual((first[1].header, first[1].button, first[1].hint), ("2 comments", "Fix all", "Crank left to go back"))
        self.assertIn("First", first[1].body)
        self.assertIn("Second", first[1].body)
        menu.turn(2, 1)
        page = menu.page()
        self.assertEqual((page.header, page.place, page.button), ("a.py:2", "2 of 2", "Fix this one"))
        self.assertNotIn("First", page.body)
        # A press aimed at one page must not fix another.
        self.assertFalse(dial.same_card(first, ("t", page)))
        menu.turn(9, 1)
        self.assertEqual(menu.page(), page)
        menu.press(1)
        self.assertIn("c2", ask.call_args.args[1])
        menu = self.comments("First", "Second")
        menu.press(1)
        self.assertIn("every open thread", ask.call_args.args[1])

    def test_long_comment_list_scrolls_before_the_pages(self):
        menu = self.comments(*["word " * 60] * 4)
        stops = len(menu.page().items)
        self.assertGreater(stops, 2)
        menu.turn(stops - 1, 1)
        self.assertEqual((menu.page().step[0], menu.page().index), (0, stops - 1))
        menu.turn(1, 1)
        self.assertEqual((menu.page().step[0], menu.page().index), (1, 0))
        menu.turn(-1, 1)
        self.assertEqual((menu.page().step[0], menu.page().index), (0, stops - 1))
        # A swipe that runs on past the start does not leave. A turn after a pause does.
        menu.turn(-(stops - 1), 2)
        for now in (2.2, 2.4, 2.6):
            menu.turn(-1, now)
        self.assertEqual(len(menu.screens), 2)
        menu.turn(-1, 3)
        self.assertEqual(len(menu.screens), 1)

    def test_new_messages_arrive_while_reading(self):
        add = self.source(("assistant_message", "One"), ("user_message", "Go"))
        menu = self.opened("running")
        old = ("t", menu.page())
        add(1001, "assistant_message", "Two")
        menu.poll(500)
        self.assertEqual(menu.page().body, "Two")
        menu.turn(-1, 500)
        self.assertEqual(menu.page().body, "One")
        add(1002, "assistant_message", "Three")
        menu.poll(501)
        self.assertEqual(menu.page().body, "One")
        # The update must not cancel a press.
        self.assertTrue(dial.same_card(old, ("t", menu.page())))

    def test_card_shows_the_last_message(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.sqlite"
            db = sqlite3.connect(path, isolation_level=None)
            db.execute("CREATE TABLE orchestration_v2_projection_messages(thread_id, role, created_at, payload_json)")
            for when, role, text in ((1, "assistant", "Old"), (2, "assistant", "**New** one"),
                                     (3, "assistant", " "), (4, "user", "**Thanks**")):
                db.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?,?,?,?)",
                           ("t", role, when, json.dumps({"text": text})))
            db.execute("CREATE TABLE orchestration_v2_projection_threads(thread_id, active_provider_thread_id)")
            db.execute("CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id, payload_json)")
            db.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t', 'p')")
            activity = Activity(path)
            self.assertEqual(activity.last("t"), "**New** one")
            self.assertEqual(activity.poll(thread(), 0), ("New one", "", "", "Thanks"))
            self.assertEqual(activity.poll(thread("waiting"), 1), ("", "", "Answer on Mac", "Waiting for your answer"))
            db.execute("INSERT INTO orchestration_v2_projection_provider_threads VALUES ('p', '{}')")
            self.assertEqual(activity.room("t"), "")
            for used, left in ((0, 100), (163938, 84), (1000000, 0), (1200000, 0)):
                db.execute("UPDATE orchestration_v2_projection_provider_threads SET payload_json = ?",
                           (json.dumps({"contextUsage": {"usedTokens": used, "maxTokens": 1000000}}),))
                self.assertEqual(activity.poll(thread(), used + 10), ("New one", "", f"{left}% context left", "Thanks"))
            # Only the user's own words count, not another agent's or a schedule's.
            for when, extra in ((5, {"createdBy": "agent"}), (6, {"scheduledTaskId": "s"}), (7, {"idleCompaction": {}})):
                db.execute("INSERT INTO orchestration_v2_projection_messages VALUES ('t', 'user', ?, ?)",
                           (when, json.dumps({"text": "Not me", **extra})))
            self.assertEqual(activity.asked("t", 2e6), "Thanks")
            self.assertEqual(activity.asked("other", 2e6), "")
            activity.conn.close()
            db.close()


class ActivityTests(unittest.TestCase):
    def test_commands_read_plainly(self):
        for text, expected in {
            "cd /a/b; git status --short | head": ("Running", "git status --short"),
            "/bin/zsh -lc 'npm test'": ("Running", "npm test"),
            "S=/tmp/x\ncat > src/a.py <<'E'\nx=1\nE": ("Writing", "a.py"),
            ".venv/bin/python - <<'E'\nprint()\nE": ("Running", "python script"),
            "cd x": ("Running", "a script"), "": ("Running", "a script"),
        }.items():
            self.assertEqual(command(text), expected)

    def test_descriptions(self):
        def tool(name, value="{}"):
            return describe("dynamic_tool", None, None, value, name, None, None)[1:]
        self.assertEqual(tool("Read", '{"file_path": "/a/b.py"}'), ("Reading", "b.py"))
        self.assertEqual(tool("mcp__t3-code__link_pull_request"), ("Using", "link pull request"))
        self.assertEqual(tool("Edit", "not json"), ("Editing", "a file"))
        self.assertEqual(plain("## Done\n- **a** [b](http://c) `d`"), "Done a b d")
        self.assertIsNone(describe("checkpoint", *[None] * 6))

    def test_card_shows_the_newest_thinking(self):
        activity = Activity("unused")
        say = describe("assistant_message", None, "On it", *[None] * 4)
        think = describe("reasoning", None, "**Plan**\n\nCheck the `log`", *[None] * 4)
        blank = describe("reasoning", None, None, *[None] * 4)
        run = describe("command_execution", None, None, "ls", *[None] * 3)
        for newest_first, expected in (
                ([think, say], ("Plan Check the log", "Thinking", "")),
                ([blank, think, say], ("Plan Check the log", "Thinking", "")),
                ([run, think, say], ("Plan Check the log", "Running", "ls")),
                ([say, think], ("On it", "Thinking", "")),
                ([blank], ("", "Thinking", ""))):
            with patch.object(activity, "steps", return_value=[Step("", *x) for x in newest_first]):
                activity.next = 0
                self.assertEqual(activity.progress(thread("running"), 1), expected)

    def test_only_the_current_turn(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE orchestration_v2_projection_turn_items "
                         "(turn_item_id, thread_id, ordinal, type, payload_json)")
            for i, (kind, data) in enumerate([
                    ("assistant_message", {"text": "Old"}), ("user_message", {"text": "Go"}),
                    ("assistant_message", {"text": "New"}), ("command_execution", {"input": "ls"})]):
                conn.execute("INSERT INTO orchestration_v2_projection_turn_items VALUES (?,?,?,?,?)",
                             (str(i), "t", i, kind, json.dumps(data)))
            conn.commit()
            conn.close()
            activity = Activity(path)
            self.assertEqual(activity.poll(thread("running"), 0), ("New", "Running", "ls", ""))
            self.assertIsNone(activity.poll(thread(), 9))
            self.assertEqual([s.detail for s in activity.steps("t")], ["ls", "New"])
            activity.conn.close()

    def test_waiting_card_asks_its_question(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db"
            conn = sqlite3.connect(path, isolation_level=None)
            conn.execute("CREATE TABLE orchestration_v2_projection_runtime_requests(node_id, thread_id, status, created_at)")
            conn.execute("CREATE TABLE orchestration_v2_projection_turn_items(node_id, type, payload_json)")
            conn.execute("CREATE TABLE orchestration_v2_projection_messages(thread_id, role, created_at, payload_json)")
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES ('t', 'user', 1, ?)",
                         (json.dumps({"text": "Go"}),))
            conn.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES ('n', 't', 'pending', 1)")
            activity = Activity(path)
            self.assertEqual(activity.poll(thread("waiting"), 0), ("", "", "Answer on Mac", "Waiting for your answer"))
            choices = [{"label": "Red"}, {"label": "Blue"}]
            for now, (kind, data, expected) in enumerate((
                    ("user_input_request", {"questions": [{"question": "Which **color**?", "options": choices}]},
                     ("", "", "Push to answer", "Which color?")),
                    ("user_input_request", {"questions": [{"question": "Why?"}]}, ("", "", "Answer on Mac", "Why?")),
                    ("approval_request", {"requestKind": "command", "prompt": "/bin/zsh -lc 'npm test'"},
                     ("npm test", "", "Approve on Mac", "Can I run this command?"))), 1):
                conn.execute("DELETE FROM orchestration_v2_projection_turn_items")
                conn.execute("INSERT INTO orchestration_v2_projection_turn_items VALUES ('n', ?, ?)", (kind, json.dumps(data)))
                self.assertEqual(activity.poll(thread("waiting"), now), expected)
            activity.conn.close()
            conn.close()

    def test_card_clears_the_ring(self):
        card = ("A long project name " * 3, "Mmmm wwww " * 20)
        live = ("wwww mmmm " * 40, "Searching the web", "m" * 80, "wwww mmmm " * 40)
        middle = Image.new("L", (480, 480), 255)
        ImageDraw.Draw(middle).ellipse((40, 40, 440, 440), fill=0)
        for state, activity in (("running", live), ("completed", None)):
            # The status follows the edge on purpose. Text must stay clear of it.
            with (patch.object(screen.Canvas, "ring"), patch.object(screen.Canvas, "rails"),
                  patch.object(screen.Canvas, "arc"), patch.object(screen.Canvas, "curve")):
                image = screen.render(*card, state, 4, ((state, "p", None),) * 9, activity=activity)
            edge = ImageChops.multiply(image.convert("L").point(lambda v: 255 * (v > 40)), middle)
            self.assertIsNone(edge.getbbox(), state)

    def test_question_fills_the_glass_below_the_icons(self):
        allowed = Image.new("L", (480, 480), 255)
        draw = ImageDraw.Draw(allowed)
        draw.ellipse((27, 27, 453, 453), fill=0)
        draw.rectangle((0, 0, 480, screen.ASK_TOP - 1), fill=255)
        with patch.object(screen.Canvas, "ring"), patch.object(screen, "project_line"):
            for question, command in (("Why?", ""), ("wwww mmmm " * 60, ""), ("Can I run this command?", "git " * 90)):
                image = screen.background("P", "T", "waiting", 0, (("waiting", "P", None),), "",
                                          (command, "", "Push to answer", question))
                lit = image.convert("L").point(lambda v: 255 * (v > 40))
                self.assertEqual(image.getpixel((60, 240)), ImageColor.getrgb(screen.STATES["waiting"][1]))
                self.assertIsNone(ImageChops.multiply(lit, allowed).getbbox(), question)

    def test_status_stays_on_the_bottom_edge(self):
        blank = screen.Canvas()
        blank.finish()
        allowed = Image.new("L", (480, 480), 255)
        draw = ImageDraw.Draw(allowed)
        draw.pieslice((6, 6, 474, 474), 25, 155, fill=0)
        draw.ellipse((44, 44, 436, 436), fill=255)
        draw.rectangle((65, 142, 69, 366), fill=0)  # The bar beside the prompt.
        for state, activity in (("running", ("Hi", "Searching the web", "m" * 80)), ("done", None)):
            with patch.object(screen.Canvas, "text"), patch.object(screen.Canvas, "ring"), \
                    patch.object(screen, "beside", return_value=172), \
                    patch.object(screen.Canvas, "rails"), patch.object(screen.Canvas, "neighbors"):
                image = screen.render("P", "Status only", state, 0, ((state, "p", None),), activity=activity)
            lit = image.convert("L").point(lambda v: 255 * (v > 40))
            self.assertIsNotNone(lit.getbbox())
            self.assertIsNone(ImageChops.multiply(lit, allowed).getbbox(), state)

    def test_message_fills_the_glass_without_losing_words(self):
        text = "Read https://example.com/" + "path/" * 20 + " and then reply. " + "word " * 5
        face = screen.font(23)
        lines = screen.round_lines(text, face, 80, 142)
        self.assertEqual("".join("".join(lines).split()), "".join(text.split()))
        lines = screen.round_lines("word " * 200, face, 80, 184)
        self.assertEqual(len(lines), 6)
        self.assertTrue(lines[-1].endswith("…"))
        self.assertEqual(len(screen.round_lines("word " * 200, face, 97, 142, 4)), 4)

    def test_text_keeps_its_size(self):
        sizes = set()
        def note(canvas, lines, face, left, top, color):
            sizes.add((face.size, face.getname()))
            return top + len(lines) * screen.LINE
        with patch.object(screen, "beside", note):
            for title in ("Short", "A much longer thread title " * 5):
                for message in ("", "Done.", "A long reply that goes on " * 30):
                    for prompt in ("", "Fix it", "Please change the way that " * 30):
                        screen.render("P", title, "completed", 0, (("completed", "P", None),),
                                      activity=(message, "", "", prompt))
        self.assertEqual({size for size, _ in sizes}, {23})

    def test_only_live_details_reuse_a_frame_number(self):
        a = ("t", ("P", "T", "running", 0, (), "", 1, None, ("m", "Running", "a")))
        b = ("t", (*a[1][:-1], ("m", "Running", "b")))
        self.assertTrue(dial.same_card(a, b))
        self.assertFalse(dial.same_card(a, ("t", ("P", "T", "completed", *a[1][3:]))))
        self.assertFalse(dial.same_card(a, ("u", a[1])))
        self.assertFalse(dial.same_card(None, a))
