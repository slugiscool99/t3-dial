"""The dial must list threads in the same order as T3's sidebar."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from sessions import Browser, Session, order_threads, time_key


def at(clock):
    return f"2026-01-01T{clock}:00.000Z"


class SidebarOrderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite"
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id, payload_json);
            CREATE TABLE orchestration_v2_projection_threads(thread_id, created_at, payload_json);
            CREATE TABLE orchestration_v2_projection_messages(
                thread_id, role, updated_at, message_id INTEGER PRIMARY KEY, payload_json);
            CREATE TABLE orchestration_v2_projection_runs(
                run_id INTEGER PRIMARY KEY, thread_id, status, requested_at, completed_at, ordinal);
            CREATE TABLE orchestration_v2_projection_runtime_requests(thread_id, status, created_at);
        """)
        self.items = []

    def thread(self, key, status, start, end=None, **payload):
        self.items.append(Session(key, "P", key, status, "", at("23:00")))
        self.db.execute("INSERT INTO orchestration_v2_projection_threads VALUES (?,?,?)",
                        (key, at("01:00"), json.dumps(payload)))
        self.db.execute("""INSERT INTO orchestration_v2_projection_runs
                           (thread_id, status, requested_at, completed_at, ordinal) VALUES (?,?,?,?,1)""",
                        (key, status, at(start), end and at(end)))

    def send(self, key, clock, role="user", **payload):
        self.db.execute("""INSERT INTO orchestration_v2_projection_messages
                           (thread_id, role, updated_at, payload_json) VALUES (?,?,?,?)""",
                        (key, role, at(clock), json.dumps(payload)))

    def listed(self, shelf=True):
        """Top of T3's list first."""
        return [t.id for t in reversed(order_threads(self.items, self.path, shelf))]

    def test_input_sits_by_time_and_working_goes_last(self):
        self.thread("old", "completed", "02:00", "03:00")
        self.thread("asks", "waiting", "04:00")
        self.db.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES (?,?,?)",
                        ("asks", "pending", at("05:00")))
        self.thread("new", "completed", "03:00", "06:00")
        self.thread("works", "running", "07:00")
        self.assertEqual(self.listed(), ["new", "asks", "old", "works"])
        self.assertEqual(self.listed(shelf=False), ["works", "new", "asks", "old"])
        b = Browser()
        b.refresh(order_threads(self.items, self.path, True))
        b.follow("new")
        self.assertEqual((b.index, b.number), (3, 1))

    def test_only_a_new_send_reorders_working_threads(self):
        self.thread("a", "running", "02:00")
        self.thread("b", "running", "02:00")
        self.send("a", "03:00", createdBy="user")
        self.send("b", "04:00", createdBy="user")
        self.send("a", "05:00", role="assistant")
        self.send("a", "05:01", createdBy="agent")
        self.send("a", "05:02", createdBy="user", scheduledTaskId="s")
        self.assertEqual(self.listed(), ["b", "a"])
        self.send("a", "06:00", createdBy="user")
        self.assertEqual(self.listed(), ["a", "b"])

    def test_pins_and_dragged_threads_keep_their_place(self):
        self.thread("new", "completed", "02:00", "09:00")
        self.thread("dragged", "completed", "02:00", "03:00", activeOrderKey="0a", activeOrderAt=at("10:00"))
        self.thread("stale", "completed", "02:00", "08:00", activeOrderKey="0a", activeOrderAt=at("07:00"))
        self.thread("pin2", "running", "02:00", pinnedAt=at("02:00"), pinOrderKey="b")
        self.thread("pin1", "completed", "02:00", "02:30", pinnedAt=at("02:00"), pinOrderKey="a")
        self.assertEqual(self.listed(), ["pin1", "pin2", "dragged", "new", "stale"])

    def test_later_times_sort_first(self):
        self.assertLess(time_key(2000), time_key(1000))
        self.assertEqual(len(time_key(0)), 12)

    def test_falls_back_without_the_tables(self):
        self.db.execute("DROP TABLE orchestration_v2_projection_runs")
        items = [Session("x", "P", "x", "completed", "", at("01:00")),
                 Session("y", "P", "y", "completed", "", at("02:00"))]
        self.assertEqual([t.id for t in order_threads(items, self.path)], ["x", "y"])
