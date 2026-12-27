"""Follow run transitions independently of the slower CLI discovery pass."""
from dataclasses import replace
import json
import sqlite3
from urllib.parse import quote

from sessions import HOME, millis, order_threads, pull_state

POLL_SECONDS = 0.10
STATES = {
    "preparing": "running",
    "starting": "running",
    "running": "running",
    "waiting": "waiting",
    "completed": "completed",
    "failed": "failed",
    "interrupted": "interrupted",
    "cancelled": "interrupted",
}


class LiveStatus:
    def __init__(self, path=None):
        self.path = path or HOME / "userdata/statev2.sqlite"
        self.conn = None
        self.next_check = 0
        self.reorder = False
        self.merged = ()  # Links to pull requests merged from the dial, before T3 knows.
        self.made = {}  # Threads the dial created, until a scan lists them.

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None

    def connect(self):
        if self.conn is None:
            self.conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=.01)

    def read(self, items):
        self.connect()
        # Match T3's last-executed-run index. Queued prompts and cancelled
        # prompts that never started must not eclipse the running agent.
        rows = self.conn.execute(f"""
            SELECT t.thread_id, r.status, r.completed_at,
                   json_extract(t.payload_json, '$.lastVisitedAt') AS visited,
                   EXISTS (SELECT 1 FROM orchestration_v2_projection_runtime_requests q
                           WHERE q.thread_id = t.thread_id AND q.status = 'pending') AS pending,
                   EXISTS (SELECT 1 FROM orchestration_v2_projection_provider_threads p,
                             json_each(p.payload_json, '$.pendingBackgroundTasks') b
                           WHERE p.provider_thread_id = json_extract(t.payload_json, '$.activeProviderThreadId')
                             AND json_extract(b.value, '$.needsUserAction')) AS needs
            FROM orchestration_v2_projection_threads t
            JOIN orchestration_v2_projection_runs r ON r.run_id = (
                SELECT run_id FROM orchestration_v2_projection_runs
                WHERE thread_id = t.thread_id AND status <> 'queued'
                  AND NOT (status = 'cancelled' AND json_extract(payload_json, '$.startedAt') IS NULL)
                ORDER BY (completed_at IS NULL) DESC, completed_at DESC, ordinal DESC, run_id DESC
                LIMIT 1)
            WHERE t.thread_id IN ({','.join('?' for _ in items)})
        """, [item.id for item in items])
        # T3 calls a thread unread when its last run ended after the last visit.
        # It ignores background tasks, and so Needs you, until the turn ends.
        return {key: ("waiting" if pending else STATES.get(status),
                      bool(completed and visited and millis(completed) > millis(visited)),
                      bool(needs) and STATES.get(status) != "running")
                for key, status, completed, visited, pending, needs in rows}

    def pulls(self, items):
        """Return each thread's (open links, pull requests to draw). Open ones come first."""
        found = {}
        for key, text in self.conn.execute(f"""
            SELECT thread_id, json_extract(payload_json, '$.pullRequests')
            FROM orchestration_v2_projection_threads WHERE thread_id IN ({','.join('?' for _ in items)})
        """, [item.id for item in items]):
            if text is None:
                continue  # This T3 keeps them elsewhere. Leave what the scan found.
            links, drawn = [], []
            for pull in json.loads(text):
                state = "merged" if pull["url"] in self.merged else pull_state(pull.get("snapshot"))
                if state not in ("merged", None):
                    links.append(pull["url"])
                if state:
                    drawn.append((pull["number"], state))
            found[key] = tuple(links), tuple(sorted(drawn, key=lambda x: x[1] == "merged"))
        return found

    def settled(self, items):
        """Find threads settled on the dial or the Mac since they were listed."""
        return {key for key, in self.conn.execute(f"""
            SELECT thread_id FROM orchestration_v2_projection_threads
            WHERE json_extract(payload_json, '$.settledOverride') = 'settled'
              AND thread_id IN ({','.join('?' for _ in items)})
        """, [item.id for item in items])}

    def forks(self, items):
        """Find new forks of listed threads, long before a scan would. Side chats stay hidden, as in T3."""
        known = {t.id: t for t in items}
        rows = self.conn.execute("""
            SELECT thread_id, json_extract(payload_json, '$.lineage.parentThreadId') AS parent,
                   json_extract(payload_json, '$.title'), json_extract(payload_json, '$.updatedAt')
            FROM (SELECT thread_id, payload_json FROM orchestration_v2_projection_threads
                  ORDER BY rowid DESC LIMIT 30)
            WHERE json_extract(payload_json, '$.lineage.relationshipToParent') = 'fork'
              AND coalesce(json_extract(payload_json, '$.lineage.sideChat'), 0) = 0
              AND coalesce(json_extract(payload_json, '$.settledOverride'), '') <> 'settled'
              AND coalesce(json_extract(payload_json, '$.snoozedUntil'), json_extract(payload_json, '$.archivedAt'),
                           json_extract(payload_json, '$.deletedAt')) IS NULL
        """)
        return [replace(known[parent], id=key, title=title or "Untitled", status="idle", updated=updated or "",
                        link=known[parent].link.rsplit("/", 1)[0] + "/" + quote(key, safe=""), prs=(), pulls=(), unread=False, needs=False)
                for key, parent, title, updated in rows if parent in known and key not in known]

    def poll(self, items, now, *, scrolling=False, fresh=False, turning=None):
        """Return a replacement list only on change. Check slow scans before display.

        A settled thread leaves as soon as a turn has landed (not turning), while
        other changes to the slots wait until scrolling ends.
        """
        gone = set()
        if fresh:
            for t in items:
                self.made.pop(t.id, None)
        listed = {t.id for t in items}
        made = [t for t in self.made.values() if t.id not in listed]
        if not (items or made) or (not fresh and now < self.next_check):
            return None
        self.next_check = now + POLL_SECONDS
        try:
            self.connect()
            # New slots would move the others under the user's hand.
            new = made + ([] if scrolling else self.forks(items))
            items = [*items, *new]
            statuses, pulls = self.read(items), self.pulls(items)
            if not (scrolling if turning is None else turning):
                gone = self.settled(items)
                for key in gone:
                    self.made.pop(key, None)
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                return None
            self.close()
            self.next_check = now + 5
            print("Live status unavailable, using CLI refresh:", exc)
            return None

        # A scan takes seconds and may have started before the thread was settled.
        result = [t for t in items if t.id not in gone]
        changed = bool(gone or new)
        for i, t in enumerate(result):
            status, unread, needs = statuses.get(t.id, (None, False, False))
            if status and (status, unread, needs) != (t.status, t.unread, t.needs):
                result[i] = replace(t, status=status, unread=unread, needs=needs)
                changed = True
            prs, drawn = pulls.get(t.id, (t.prs, t.pulls))
            if (prs, drawn) != (t.prs, t.pulls):
                result[i] = replace(result[i], prs=prs, pulls=drawn)
                changed = True
        # Keep the physical slots still under the user's hand. Update their
        # colors and the selected card now, and apply sidebar order on release.
        if changed:
            self.reorder = True
        if self.reorder and not scrolling:
            self.reorder = False
            return order_threads(result, self.path)
        return result if changed else None
