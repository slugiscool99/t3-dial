"""Describe what a thread's agent is doing, from T3's local record of its steps."""
from dataclasses import dataclass
import json
import os
import re
import sqlite3

import reader
from sessions import HOME

REFRESH_SECONDS = 0.5
STEPS = 30
PREVIEW = 1500  # Characters of a message, more than a card can show.
AGENTS = {"claude": "Claude", "codex": "Codex", "antigravity": "Antigravity", "cursor": "Cursor",
          "opencode": "OpenCode", "gemini": "Gemini"}


@dataclass(frozen=True)
class Step:
    id: str
    kind: str    # message, tool or thinking
    label: str
    detail: str = ""


FILE_TOOLS = {"Read": "Reading", "view_image": "Looking at", "Edit": "Editing",
              "MultiEdit": "Editing", "Write": "Writing", "NotebookEdit": "Editing"}


def plain(text):
    """Flatten Markdown to one readable line."""
    text = re.sub(r"```.*?(```|$)", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*(#+|[-*>]|\d+\.)\s+", "", text, flags=re.M)
    return " ".join(re.sub(r"\*\*|__|`", "", text).split())


def preview(text):
    """Shorten a message for a card.

    The first table keeps its rows, one per line with a tab before each cell. The rest is plain text.
    """
    lines = text.splitlines()
    for start, end in reader.tables(lines).items():
        before = "\n".join(lines[:start])
        if len(before) > PREVIEW:
            break
        rows = ["".join("\t" + plain(x) for x in row) for row in reader.table(lines[start:end])[1]]
        after = plain("\n".join(lines[end:])[:PREVIEW])
        return "\n".join(x for x in (plain(before), *rows, after) if x)
    return plain(text[:PREVIEW])


def command(text):
    """Reduce a shell command to (label, its first meaningful program and arguments)."""
    match = re.match(r"""\S*/?(?:ba|z)?sh -l?c (['"])(.*)""", text, re.S)
    if match:
        text = match[2].rstrip(match[1])
    for part in re.split(r"\s*(?:&&|\|\||;|\n)\s*", text):
        part = part.strip()
        # Skip setup such as "cd project" and "NAME=value".
        if not part or re.match(r"(cd|export|set|source|sleep|#)\b|#|[A-Za-z_]\w*=\S*$|\w+\(\)", part):
            continue
        written = re.match(r"(?:cat|tee)\b[^|]*?(?:>>?|tee)\s*([^\s<>|&]+)", part)
        if written:
            return "Writing", os.path.basename(written[1])
        inline = "<<" in part
        part = re.split(r"\s*(?:\||<<|\d?>)", part)[0]
        words = part.split()
        if not words or not re.search(r"\w", words[0]):
            continue
        words[0] = os.path.basename(words[0]) or words[0]
        return "Running", f"{words[0]} script" if inline else " ".join(words[:6])
    return "Running", "a script"


def tool(name, value):
    try:
        value = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        value = {}
    value = value if isinstance(value, dict) else {}
    if name in FILE_TOOLS:
        return FILE_TOOLS[name], os.path.basename(value.get("file_path") or value.get("path") or "a file")
    if name in ("Grep", "Glob"):
        return "Searching", str(value.get("pattern") or "the project")
    # mcp__server__do_thing and server.do_thing both read as "do thing".
    short = re.split(r"__|\.", name or "tool")[-1]
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", short).replace("_", " ").replace("-", " ").strip()
    return "Using", words.lower()


def describe(kind, title, text, value, name, file, patterns):
    """Return (kind, label, detail), or None for bookkeeping."""
    if kind == "assistant_message":
        text = preview(text or "")
        return ("message", "Message", text) if text else None
    if kind == "reasoning":
        return "thinking", "Thinking", preview(text or "")
    if kind == "command_execution":
        return "tool", *command(value or "")
    if kind == "dynamic_tool":
        return "tool", *tool(name, value)
    if kind == "file_change":
        return "tool", "Editing", os.path.basename(file or "a file")
    if kind == "web_search":
        try:
            return "tool", "Searching the web", str(json.loads(patterns)[0])
        except (TypeError, ValueError, IndexError):
            return "tool", "Searching the web", ""
    if kind == "subagent":
        return "tool", "Subagent", plain(title or "working")
    if kind == "compaction":
        return "tool", "Compacting", "earlier context"
    return None


class Activity:
    def __init__(self, path=None):
        self.path = path or HOME / "userdata/statev2.sqlite"
        self.conn = None
        self.thread = None
        self.next = 0
        self.summary = None

    def steps(self, thread_id):
        """Return this turn's steps, newest first."""
        try:
            if self.conn is None:
                self.conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=.05)
            rows = self.conn.execute("""
                SELECT turn_item_id, type, json_extract(payload_json, '$.title'),
                       substr(json_extract(payload_json, '$.text'), 1, 1500),
                       substr(json_extract(payload_json, '$.input'), 1, 2000),
                       json_extract(payload_json, '$.toolName'),
                       json_extract(payload_json, '$.fileName'),
                       json_extract(payload_json, '$.patterns')
                FROM orchestration_v2_projection_turn_items
                WHERE thread_id = ? ORDER BY ordinal DESC LIMIT ?
            """, (thread_id, STEPS)).fetchall()
        except sqlite3.Error as exc:
            if self.conn:
                self.conn.close()
            self.conn = None
            print("Activity unavailable:", exc)
            return None
        steps = []
        for key, kind, *fields in rows:
            if kind == "user_message":
                break
            found = describe(kind, *fields)
            if found:
                steps.append(Step(key, *found))
        return steps

    def query(self, sql, values):
        """Return rows, or None while T3's database is busy or unavailable."""
        try:
            if self.conn is None:
                self.conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=.05)
            return self.conn.execute(sql, values).fetchall()
        except sqlite3.Error as exc:
            if self.conn:
                self.conn.close()
            self.conn = None
            print("History unavailable:", exc)
            return None

    def messages(self, thread_id):
        """List every message as (id, who sent it), newest first.

        The sender is "agent", "user", or "other" for an agent in another thread.
        """
        rows = self.query("""
            SELECT turn_item_id, CASE WHEN type = 'assistant_message' THEN 'agent'
                   WHEN json_extract(payload_json, '$.createdBy') = 'agent' THEN 'other' ELSE 'user' END
            FROM orchestration_v2_projection_turn_items
            WHERE thread_id = ? AND type IN ('assistant_message', 'user_message')
              AND trim(coalesce(json_extract(payload_json, '$.text'), '')) <> ''
            ORDER BY ordinal DESC, turn_item_id DESC
        """, (thread_id,))
        return None if rows is None else tuple(rows)

    def agent(self, thread_id):
        """Return the name of the thread's agent."""
        rows = self.query("""
            SELECT json_extract(payload_json, '$.providerInstanceId')
            FROM orchestration_v2_projection_threads WHERE thread_id = ?
        """, (thread_id,))
        name = (rows and rows[0][0] or "").lower()
        return next((label for key, label in AGENTS.items() if key in name), "Agent")

    def read(self, key):
        """Return one message as Markdown, or None."""
        rows = self.query("""
            SELECT json_extract(payload_json, '$.text') FROM orchestration_v2_projection_turn_items
            WHERE turn_item_id = ?
        """, (key,))
        return rows[0][0].strip() if rows else None

    def last(self, thread_id):
        """Return the agent's latest message as Markdown, or ""."""
        rows = self.query("""
            SELECT json_extract(payload_json, '$.text') FROM orchestration_v2_projection_messages
            WHERE thread_id = ? AND role = 'assistant'
              AND trim(coalesce(json_extract(payload_json, '$.text'), '')) <> ''
            ORDER BY created_at DESC LIMIT 1
        """, (thread_id,))
        return rows[0][0] if rows else ""

    def room(self, thread_id):
        """Say how much of the agent's context window is left, or "" if T3 does not know."""
        rows = self.query("""
            SELECT json_extract(p.payload_json, '$.contextUsage.usedTokens'),
                   json_extract(p.payload_json, '$.contextUsage.maxTokens')
            FROM orchestration_v2_projection_threads t
            JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id = t.active_provider_thread_id
            WHERE t.thread_id = ?
        """, (thread_id,))
        used, most = rows[0] if rows else (None, None)
        if used is None or not most:
            return ""
        return f"{max(0, 100 - round(used * 100 / most))}% context left"

    def poll(self, thread, now):
        """Return (message, label, detail) for a thread, or None.

        A finished thread has no step, so its label is empty. Its detail is the context left.
        """
        if not thread or thread.status == "waiting":
            self.thread = None
            return None
        if thread.status != "running":
            key = thread.id, thread.status
            if key != self.thread or now >= self.next:
                self.thread, self.next = key, now + 2
                message = preview(self.last(thread.id))
                left = self.room(thread.id)
                self.summary = (message, "", left) if message or left else None
            return self.summary
        if thread.id != self.thread or now >= self.next:
            if thread.id != self.thread:
                self.summary = None
            self.thread, self.next = thread.id, now + REFRESH_SECONDS
            steps = self.steps(thread.id)
            if steps is not None:
                # The newest thing the agent wrote, to the user or to itself. Some thinking is empty.
                message = next((s.detail for s in steps if s.kind != "tool" and s.detail), "")
                # Between steps the agent is deciding what to do next.
                doing = steps[0] if steps and steps[0].kind == "tool" else None
                self.summary = (message, doing.label if doing else "Thinking",
                                doing.detail if doing else "")
        return self.summary
