"""Read thread summaries through T3's bundled CLI. Never read conversation bodies."""
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from time import monotonic
from urllib.parse import unquote

import icons

HOME = Path(os.environ.get("T3CODE_HOME", Path.home() / ".t3"))
CLI = os.environ.get("T3_CLI", str(Path.home() / ".t3/bin/t3"))
APP = os.environ.get("T3_APP", "T3 Code (Beta)")


@dataclass(frozen=True)
class Session:
    id: str
    project: str
    title: str
    status: str
    link: str
    updated: str
    icon: tuple | None = None
    prs: tuple = ()  # URLs of pull requests that were open at the last check.
    pulls: tuple = ()  # (number, state) of each pull request to draw. See pull_state().
    git: bool = False
    unread: bool = False  # Finished since it was last open in T3.
    needs: bool = False  # Its turn ended, but it waits for the user to act outside the thread.

    @property
    def active(self):
        return self.status in ("running", "waiting")

    @property
    def look(self):
        """The state to draw. T3 marks a finished thread Done until it is opened."""
        if self.needs and self.status != "waiting":
            return "needs"
        return "done" if self.unread and self.status == "completed" else self.status


def pull_state(snapshot):
    """How to draw a pull request, from what T3 last saw on GitHub. None hides one that was closed."""
    s = snapshot or {}
    if s.get("state") in ("merged", "closed"):
        return "merged" if s["state"] == "merged" else None
    if s.get("mergeability") == "conflicting" or s.get("checksState") == "failing" or s.get("reviewDecision") == "changes-requested":
        return "broken"
    if s.get("isDraft"):
        return "draft"
    if not s or s.get("checksState") == "pending" or s.get("reviewDecision") == "review-required":
        return "pending"
    return "ready"


# The card in the rightmost slot, which starts a thread instead of showing one.
NEW = Session("new", "", "New thread", "idle", "", "", icons.PLUS)


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    root: str
    favicon: str | None = None


class DesktopSelection:
    """Read T3 open events for the dial's threads without changing T3 state."""

    def __init__(self, path=None):
        self.path = path or HOME / "userdata/statev2.sqlite"
        self.conn = None
        self.last_opened = -1
        self.next_check = 0
        self.sent = {}

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None

    def requested(self, thread_id, now):
        # T3 also records opens triggered by the dial. Consume each echo once.
        self.sent[thread_id] = now + 1

    def poll(self, items, now):
        if not items or now < self.next_check:
            return None
        self.next_check = now + .10
        ids = [t.id for t in items]
        try:
            if self.conn is None:
                self.conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=.01)
            row = self.conn.execute(f"""
                SELECT thread_id, json_extract(payload_json, '$.opens.openedAt') AS opened
                FROM orchestration_v2_projection_threads
                WHERE thread_id IN ({",".join("?" for _ in ids)})
                ORDER BY opened DESC LIMIT 1
            """, ids).fetchone()
        except sqlite3.Error as exc:
            self.close()
            self.next_check = now + 5
            print("Desktop selection temporarily unavailable:", exc)
            return None
        if not row or not isinstance(row[1], (int, float)) or row[1] <= self.last_opened:
            return None
        thread_id, self.last_opened = row
        self.sent = {key: end for key, end in self.sent.items() if end >= now}
        if thread_id in self.sent:
            del self.sent[thread_id]
            return None
        self.sent.clear()
        return thread_id


def projects():
    # This version of the CLI has no project list command. Discover names and
    # change timestamps via a short, read-only query, closing before CLI calls.
    db = (HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
        return conn.execute("""
            SELECT p.project_id, p.title, max(t.updated_at), p.workspace_root, p.favicon_path
            FROM projection_projects p JOIN orchestration_v2_projection_threads t
            ON p.project_id = t.project_id
            WHERE p.deleted_at IS NULL AND p.archived_at IS NULL AND t.deleted_at IS NULL
            GROUP BY p.project_id ORDER BY max(t.updated_at) DESC
        """).fetchall()


def destinations(paths=()):
    """List the projects a new thread can start in, most recently used first."""
    db = (HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
        rows = conn.execute("""
            SELECT p.project_id, p.title, p.workspace_root, p.favicon_path
            FROM projection_projects p LEFT JOIN orchestration_v2_projection_threads t
            ON p.project_id = t.project_id AND t.deleted_at IS NULL
            WHERE p.deleted_at IS NULL AND p.archived_at IS NULL
            GROUP BY p.project_id ORDER BY coalesce(max(t.updated_at), p.created_at) DESC
        """).fetchall()
    only = {Path(p).resolve() for p in paths}
    # T3 gives each thread without a project a folder of its own, which the dial cannot do.
    return tuple(Project(*row) for row in rows if Path(row[2]) != HOME / "scratch"
                 and (not only or Path(row[2]).resolve() in only))


def threads(project, name):
    result = subprocess.run([CLI, "thread", "list", "--project", project, "--json"],
                            capture_output=True, timeout=8, check=True)
    items = []
    for row in json.loads(result.stdout):
        if row.get("settled") or row.get("snoozed"):
            continue
        status = "waiting" if row.get("waitingForInput") else row["status"]
        items.append(Session(row["threadId"], name, row["title"] or "Untitled",
                             status, row["link"], row["updatedAt"],
                             needs=any(b.get("needsUserAction") for b in row.get("pendingBackgroundTasks") or []),
                             prs=tuple(p["url"] for p in row.get("pullRequests") or []
                                       if p.get("state") not in ("merged", "closed"))))
    return items


def millis(stamp):
    return int(datetime.fromisoformat(stamp).timestamp() * 1000) if stamp else 0


def time_key(ms):
    """T3's sortable text for a time. A later time gives a smaller key."""
    left = 26 ** 10 - 1 - min(max(ms, 0), 26 ** 10 - 1)
    letters = ""
    for _ in range(10):
        left, digit = divmod(left, 26)
        letters = chr(97 + digit) + letters
    return f"0{letters}n"


def sidebar_facts(items, path=None):
    """Read the times and manual positions that T3's sidebar sorts by."""
    db = (path or HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        return {row["thread_id"]: row for row in conn.execute(f"""
            SELECT t.thread_id, t.created_at,
              json_extract(t.payload_json, '$.unsettledAt') AS unsettled,
              json_extract(t.payload_json, '$.pinnedAt') AS pinned,
              json_extract(t.payload_json, '$.pinOrderKey') AS pin_key,
              json_extract(t.payload_json, '$.activeOrderKey') AS drag_key,
              json_extract(t.payload_json, '$.activeOrderAt') AS dragged,
              r.requested_at AS requested, r.completed_at AS completed,
              (SELECT max(q.created_at) FROM orchestration_v2_projection_runtime_requests q
               WHERE q.thread_id = t.thread_id AND q.status = 'pending') AS asked,
              (SELECT max(json_extract(b.value, '$.needsUserActionAt'))
               FROM orchestration_v2_projection_provider_threads p, json_each(p.payload_json, '$.pendingBackgroundTasks') b
               WHERE p.provider_thread_id = json_extract(t.payload_json, '$.activeProviderThreadId')
                 AND json_extract(b.value, '$.needsUserAction')) AS needed,
              (SELECT m.updated_at FROM orchestration_v2_projection_messages m
               WHERE m.thread_id = t.thread_id AND m.role = 'user'
                 AND json_extract(m.payload_json, '$.createdBy') = 'user'
                 AND json_extract(m.payload_json, '$.scheduledTaskId') IS NULL
                 AND json_extract(m.payload_json, '$.idleCompaction') IS NULL
               ORDER BY m.updated_at DESC, m.message_id DESC LIMIT 1) AS sent
            FROM orchestration_v2_projection_threads t
            LEFT JOIN orchestration_v2_projection_runs r ON r.run_id = (
              SELECT run_id FROM orchestration_v2_projection_runs
              WHERE thread_id = t.thread_id AND status <> 'queued'
              ORDER BY (completed_at IS NULL) DESC, completed_at DESC, ordinal DESC LIMIT 1)
            WHERE t.thread_id IN ({",".join("?" for _ in items)})
        """, [t.id for t in items])}


def working_shelf():
    """T3 lists working threads below the rest unless this setting is off."""
    try:
        data = json.loads((HOME / "userdata/client-settings.json").read_text())
        return data.get("settings", data).get("sidebarWorkingShelfEnabled", True)
    except (OSError, ValueError, AttributeError):
        return True


def order_threads(items, path=None, shelf=None):
    """Sort like T3's sidebar, with the top of its list rightmost."""
    try:
        facts = sidebar_facts(items, path)
    except sqlite3.Error as exc:
        # The CLI still works with explicit project paths on older T3 versions.
        print("Sidebar order unavailable, using last update:", exc)
        facts = {}
    if shelf is None:
        shelf = working_shelf()

    def position(t):
        row = facts.get(t.id)
        if not row:
            return 1, time_key(millis(t.updated)), t.id
        created = millis(row["created_at"])
        if row["pinned"]:
            # Pins without a manual position follow the others, newest first.
            return (0, "0" + row["pin_key"] if row["pin_key"] else "1" + time_key(created), t.id)
        if shelf and t.status == "running" and not t.needs:
            return 2, time_key(max(created, millis(row["sent"]))), t.id
        latest = max(created, *(millis(row[k]) for k in ("unsettled", "requested", "completed", "asked", "needed")))
        key, dragged = time_key(latest), millis(row["dragged"])
        if row["drag_key"] and dragged and latest <= dragged:
            # A dragged thread keeps its place until something new happens in it.
            key = min(row["drag_key"], time_key(dragged + 60_000))
        return 1, key, t.id

    return sorted(items, key=position, reverse=True)


def scan(paths, cache):
    sources = [(str(Path(p).resolve()), Path(p).resolve().name, None, Path(p).resolve(), None) for p in paths] or projects()
    items = []
    failures = 0
    for key, name, stamp, root, custom in sources:
        previous, deadline, batch = cache.get(key, (None, 0, []))
        if stamp != previous or deadline <= monotonic():
            try:
                batch = threads(key, name)
                if batch:
                    icon = icons.find(root, custom)
                    git = (Path(root) / ".git").exists()
                    batch = [replace(t, icon=icon, git=git) for t in batch]
            except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
                print("Thread list unavailable:", name, type(exc).__name__, flush=True)
                failures += 1
                continue
            ttl = 4 if paths or any(t.active for t in batch) else 90
            cache[key] = stamp, monotonic() + ttl, batch
        items.extend(batch)
    if failures and failures == len(sources):
        raise RuntimeError("T3 unavailable")
    return order_threads(items)


def open_thread(item):
    # Resolve turns and presses locally. The dial never supplies a URL.
    if not re.fullmatch(r"https://app\.t3\.codes/threads/[\w.-]+/(?:[\w.-]|%3A)+", item.link):
        raise ValueError("Unexpected thread link")
    if unquote(item.link.rsplit("/", 1)[1]) != item.id:
        raise ValueError("Mismatched thread")
    subprocess.run(["/usr/bin/open", "-a", APP, item.link], check=True, timeout=3)


class Browser:
    """The threads in order, then the card that starts a new one."""

    def __init__(self):
        self.items = []
        self.index = 0
        self.loaded = False

    @property
    def selected(self):
        return self.items[self.index] if self.index < len(self.items) else NEW

    def refresh(self, items):
        old = self.selected if self.loaded else None
        self.items, self.loaded = items, True
        if old == NEW:
            self.index = len(items)
            return
        # When the current thread leaves the list, stay where it was.
        beside = max(0, min(self.index, len(items) - 1))
        self.index = next((i for i, t in enumerate(items) if old and old.id == t.id), beside)

    def follow(self, thread_id):
        target = next((t for t in self.items if t.id == thread_id), None)
        if not target:
            return False
        self.index = self.items.index(target)
        return True

    def turn(self, delta):
        previous = self.index
        self.index = (previous + delta) % (len(self.items) + 1)
        return previous != self.index

    @property
    def number(self):
        # Position in T3's list, whose top is beside the card for a new thread.
        return len(self.items) - self.index

    def card(self, notice="", activity=None):
        t = self.selected
        if t == NEW:
            activity = "", "Press to choose a project", ""
        return (t.project, t.title, t.look, self.index,
                tuple((x.look, x.project, x.icon) for x in (*self.items, NEW)), notice, self.number, t.icon, activity, t.pulls)
