import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import dial
from live_status import LiveStatus
from sessions import NEW, Browser, Session


def setUpModule():
    front = patch("dial.front", return_value=1)  # T3 is the app in front.
    front.start()
    unittest.addModuleCleanup(front.stop)


class LiveStatusTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "status.sqlite"
        self.db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id, payload_json);
            CREATE TABLE orchestration_v2_projection_threads(thread_id, created_at, payload_json);
            CREATE TABLE orchestration_v2_projection_messages(
                thread_id, role, updated_at, message_id INTEGER PRIMARY KEY, payload_json);
            CREATE TABLE orchestration_v2_projection_runs(
                run_id INTEGER PRIMARY KEY, thread_id, status, requested_at, completed_at,
                ordinal, payload_json);
            CREATE TABLE orchestration_v2_projection_runtime_requests(thread_id, status, created_at);
            INSERT INTO orchestration_v2_projection_threads VALUES
                ('A','2026-01-01','{}'), ('B','2026-01-01','{}');
            INSERT INTO orchestration_v2_projection_runs VALUES
                (1,'A','running','2026-01-02',NULL,1,'{}'),
                (2,'B','completed','2026-01-02','2026-01-03',1,'{}');
        """)
        self.live = LiveStatus(path)
        self.addCleanup(self.live.close)
        self.items = [Session(k, "Demo", k, status, "", "2026-01-02")
                      for k, status in (("A", "running"), ("B", "completed"))]
        shelf = patch("sessions.working_shelf", return_value=True)
        shelf.start()
        self.addCleanup(shelf.stop)

    def finish(self):
        self.db.execute("""UPDATE orchestration_v2_projection_runs
                           SET status='completed', completed_at='2026-01-04' WHERE thread_id='A'""")

    def test_completion_and_late_cli_result_keep_selection(self):
        b = Browser()
        b.refresh(self.items)
        self.assertIsNone(self.live.poll(b.items, 0))
        self.finish()
        b.refresh(self.live.poll(b.items, .101))
        self.assertEqual((b.selected.id, b.selected.status, b.index), ("A", "completed", 1))
        # A scan that started earlier still calls A running.
        self.assertEqual(self.live.poll(self.items, .103, fresh=True), b.items)
        self.assertIsNone(self.live.poll(b.items, .25))

    def test_pull_requests_follow_what_t3_saw(self):
        def link(*snapshots):
            pulls = [{"number": n, "url": f"u{n}", "snapshot": s} for n, s in enumerate(snapshots, 1)]
            self.db.execute("UPDATE orchestration_v2_projection_threads SET payload_json=? WHERE thread_id='A'",
                            (json.dumps({"pullRequests": pulls}),))
        ok = {"state": "open", "isDraft": False, "checksState": "passing", "mergeability": "mergeable"}
        link({"state": "merged"}, ok, {**ok, "checksState": "failing"}, {**ok, "checksState": "pending"}, {**ok, "isDraft": True},
             {**ok, "mergeability": "conflicting"}, {"state": "closed"}, None)
        a = self.live.poll(self.items, 0)[0]
        self.assertEqual(a.pulls, ((2, "ready"), (3, "broken"), (4, "pending"), (5, "draft"), (6, "broken"), (8, "pending"), (1, "merged")))
        self.assertEqual(a.prs, ("u2", "u3", "u4", "u5", "u6", "u8"))
        # One merged from the dial changes at once.
        link(ok)
        self.live.merged = {"u1"}
        a = self.live.poll(self.items, 1)[0]
        self.assertEqual((a.pulls, a.prs), (((1, "merged"),), ()))

    def test_created_thread_stays_until_a_scan_lists_it(self):
        made = Session("N", "Demo", "New thread", "idle", "", "2026-01-05")
        self.db.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('N','2026-01-05','{}')")
        self.live.made["N"] = made
        self.assertEqual([t.id for t in self.live.poll([], 0)], ["N"])  # It can be the only thread.
        # This scan started before the thread was created.
        self.assertIn(made, self.live.poll(self.items, 1, fresh=True))
        self.live.poll([*self.items, made], 2, fresh=True)
        self.assertEqual(self.live.made, {})
        # Settling it before a scan does not bring it back.
        self.live.made["N"] = made
        self.db.execute("""UPDATE orchestration_v2_projection_threads
                           SET payload_json='{"settledOverride":"settled"}' WHERE thread_id='N'""")
        self.assertNotIn(made, self.live.poll([*self.items, made], 3))
        self.assertEqual(self.live.made, {})

    def test_forks_appear_right_away(self):
        self.items = [Session(t.id, "Demo", t.title, t.status, "https://app.t3.codes/threads/env/" + t.id, "2026-01-02",
                              prs=("x",)) for t in self.items]
        self.assertIsNone(self.live.poll(self.items, 0))
        def add(key, **extra):
            lineage = {"parentThreadId": "B", "relationshipToParent": "fork", **extra.pop("lineage", {})}
            self.db.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?, '2026-01-05', ?)",
                            (key, json.dumps({"title": "B fork", "lineage": lineage, **extra})))
        add("side", lineage={"sideChat": True})
        add("old", settledOverride="settled")
        add("stray", lineage={"parentThreadId": "Z"})
        add("sub", lineage={"relationshipToParent": "subagent"})
        self.assertIsNone(self.live.poll(self.items, .2))
        add("mcp:C")
        self.assertIsNone(self.live.poll(self.items, .4, scrolling=True))
        found = self.live.poll(self.items, .6)
        fork = next(t for t in found if t.id == "mcp:C")
        self.assertEqual((len(found), fork.title, fork.status, fork.project, fork.prs, fork.link),
                         (3, "B fork", "idle", "Demo", (), "https://app.t3.codes/threads/env/mcp%3AC"))
        self.assertIsNone(self.live.poll(found, .8))
        # A scan that started before the fork must not drop it.
        self.assertEqual(self.live.poll(self.items, .9, fresh=True), found)

    def test_color_updates_during_turn_but_slots_wait(self):
        self.finish()
        live = self.live.poll(self.items, 0, scrolling=True)
        self.assertEqual([(t.id, t.status) for t in live], [("A", "completed"), ("B", "completed")])
        self.assertIsNone(self.live.poll(live, .11, scrolling=True))
        self.assertEqual([t.id for t in self.live.poll(live, 2)], ["B", "A"])

    def test_question_then_answer_and_new_run(self):
        self.db.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES ('A','pending','2026-01-05')")
        self.assertEqual(self.live.read(self.items)["A"][0], "waiting")
        self.db.execute("UPDATE orchestration_v2_projection_runtime_requests SET status='resolved'")
        self.assertEqual(self.live.read(self.items)["A"][0], "running")
        self.db.execute("INSERT INTO orchestration_v2_projection_runs VALUES (3,'B','starting','2026-01-06',NULL,2,'{}')")
        self.assertEqual(self.live.read(self.items)["B"][0], "running")

    def test_a_step_only_the_user_can_do(self):
        def tasks(*rows):
            self.db.execute("DELETE FROM orchestration_v2_projection_provider_threads")
            self.db.execute("INSERT INTO orchestration_v2_projection_provider_threads VALUES ('p', ?)",
                            (json.dumps({"pendingBackgroundTasks": rows}),))
        self.db.execute("""UPDATE orchestration_v2_projection_threads
                           SET payload_json='{"activeProviderThreadId":"p"}' WHERE thread_id='A'""")
        tasks({"taskId": "server"})
        self.assertIsNone(self.live.poll(self.items, 0))
        tasks({"taskId": "server"}, {"taskId": "sign in", "needsUserAction": True, "needsUserActionAt": "2026-01-05"})
        # Like T3, show Working until the turn ends, then list it with the other threads, newest on top.
        self.assertIsNone(self.live.poll(self.items, 1))
        self.finish()
        items = self.live.poll(self.items, 1.5)
        self.assertEqual([(t.id, t.look) for t in items], [("B", "completed"), ("A", "needs")])
        self.db.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES ('A','pending','2026-01-06')")
        self.assertEqual(self.live.poll(items, 2)[1].look, "waiting")
        self.db.execute("DELETE FROM orchestration_v2_projection_runtime_requests")
        tasks()
        self.assertEqual(self.live.poll(items, 3)[1].look, "completed")

    def test_queued_and_cancelled_prompts_do_not_mask_a_finish(self):
        self.finish()
        self.db.executescript("""
            INSERT INTO orchestration_v2_projection_runs VALUES
              (3,'A','cancelled','2026-01-05','2026-01-06',2,'{}'),
              (4,'A','queued','2026-01-07',NULL,3,'{}');
        """)
        self.assertEqual(self.live.read(self.items)["A"][0], "completed")

    def visit(self, stamp):
        self.db.execute("UPDATE orchestration_v2_projection_threads SET payload_json=? WHERE thread_id='A'",
                        (f'{{"lastVisitedAt":"{stamp}"}}',))

    def test_done_until_opened(self):
        self.visit("2026-01-03")
        self.assertIsNone(self.live.poll(self.items, 0))  # Still running.
        self.finish()
        done = self.live.poll(self.items, 1)
        self.assertEqual([(t.id, t.look, t.status) for t in done],
                         [("B", "completed", "completed"), ("A", "done", "completed")])
        # A CLI scan does not know about visits, so the badge must survive it.
        scanned = [Session(k, "Demo", k, "completed", "", "2026-01-02") for k in "BA"]
        self.assertEqual(self.live.poll(scanned, 1.05, fresh=True), done)
        b = Browser()
        b.refresh(done)
        b.follow("A")
        before = ("A", b.card())
        self.visit("2026-01-05")
        b.refresh(self.live.poll(done, 2))
        self.assertEqual(b.selected.look, "completed")
        # The badge can clear while the knob is being pressed.
        self.assertTrue(dial.same_card(before, ("A", b.card())))

    def settle(self, key):
        self.db.execute("""UPDATE orchestration_v2_projection_threads
                           SET payload_json='{"settledOverride":"settled"}' WHERE thread_id=?""", (key,))

    def test_settled_thread_leaves_at_once(self):
        b = Browser()
        b.refresh(self.items)
        b.follow("B")
        self.settle("B")
        # Slots hold still while the knob turns.
        self.assertIsNone(self.live.poll(b.items, 0, scrolling=True))
        b.refresh(self.live.poll(b.items, 1))
        self.assertEqual((b.selected.id, len(b.items)), ("A", 1))
        # A scan that started before the thread was settled must not restore it.
        self.assertEqual([t.id for t in self.live.poll(self.items, 1.05, fresh=True)], ["A"])
        self.settle("A")
        b.refresh(self.live.poll(b.items, 2))
        self.assertEqual(b.selected, NEW)

    def test_settled_thread_leaves_once_the_turn_lands(self):
        self.settle("B")
        self.assertIsNone(self.live.poll(self.items, 0, scrolling=True, turning=True))
        left = self.live.poll(self.items, 1, scrolling=True, turning=False)
        self.assertEqual([t.id for t in left], ["A"])

    def test_selection_stays_beside_a_removed_thread(self):
        b = Browser()
        items = [Session(k, "Demo", k, "completed", "", "") for k in "abcd"]
        b.refresh(items)
        for removed, expected in (("b", "c"), ("d", "c")):
            b.refresh(items)
            b.follow(removed)
            b.refresh([t for t in items if t.id != removed])
            self.assertEqual(b.selected.id, expected)

    def test_stopped_threads_are_not_done(self):
        self.visit("2026-01-03")
        self.finish()
        self.db.execute("UPDATE orchestration_v2_projection_runs SET status='interrupted' WHERE thread_id='A'")
        self.assertEqual({t.look for t in self.live.poll(self.items, 0)}, {"interrupted", "completed"})

    def test_missing_data_leaves_cli_in_charge(self):
        self.db.execute("DELETE FROM orchestration_v2_projection_runs")
        self.assertIsNone(self.live.poll(self.items, 0))
        self.db.execute("DROP TABLE orchestration_v2_projection_runs")
        with patch("builtins.print"):
            self.assertIsNone(self.live.poll(self.items, .2))

    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.open_thread")
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_display_finishes_without_a_second_cli_scan(self, encode, send, opened, random):
        usb = Mock(in_waiting=0)
        pool = Mock()
        pool.submit.return_value.result.return_value = self.items
        clock = [0]
        def responses():
            yield b"DIAL1 0"
            yield b"ACK 2"
            self.finish()
            clock[0] = .11
            yield b"ACK 3"
            yield b""
            yield b"ACK 4"
            raise EOFError
        usb.readline.side_effect = responses()
        with patch("dial.monotonic", side_effect=lambda: clock[0]), patch("builtins.print"), \
                patch("dial.Activity"), self.assertRaises(EOFError):
            dial.run(usb, [], pool, live=self.live)
        self.assertEqual([call.args[2][2] for call in send.call_args_list], ["idle", "running", "completed"])
        pool.submit.assert_called_once()
        opened.assert_not_called()
