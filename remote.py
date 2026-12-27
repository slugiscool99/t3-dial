"""Actions the dial can take: answer and settle through T3, pull requests through gh."""
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from time import monotonic
from urllib.parse import urlsplit
import uuid

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

import icons
from sessions import CLI, HOME, NEW, Session, open_thread

# T3 refuses the connection if its protocol moves on, so a T3 update can
# disable these actions but cannot make them do something else.
PROTOCOL = 2
TOKEN_MINUTES = 60
# A launchd job does not inherit the shell's PATH.
GH = shutil.which("gh", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")
PR_URL = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")


class ActionError(Exception):
    """A failure with a message short enough for the dial."""


@dataclass(frozen=True)
class Option:
    label: str
    detail: str
    value: str


@dataclass(frozen=True)
class Question:
    id: str
    header: str
    text: str
    options: tuple
    multiple: bool
    minimum: int


@dataclass(frozen=True)
class Model:
    name: str
    provider: str
    selection: dict  # What T3 stores for the thread: provider, model and options.
    current: bool
    own: bool        # From the provider the thread uses now.


@dataclass(frozen=True)
class Comment:
    author: str
    place: str
    text: str
    url: str


@dataclass(frozen=True)
class PullRequest:
    url: str
    number: int
    title: str
    state: str
    base: str
    head: str
    method: str
    problem: str  # Why it cannot be merged, or "".
    warning: str  # Worth knowing before merging, or "".
    comments: tuple
    more: bool


def pending(thread_id, path=None):
    """Return (request id, questions) for the oldest open request.

    The questions are empty for an approval, which the dial does not handle.
    Return None when nothing is waiting.
    """
    db = (path or HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
        row = conn.execute("""
            SELECT r.runtime_request_id, r.kind, i.payload_json
            FROM orchestration_v2_projection_runtime_requests r
            LEFT JOIN orchestration_v2_projection_turn_items i
              ON i.node_id = r.node_id AND i.type = 'user_input_request'
            WHERE r.thread_id = ? AND r.status = 'pending'
            ORDER BY r.created_at LIMIT 1
        """, (thread_id,)).fetchone()
    if not row:
        return None
    request, kind, payload = row
    if kind != "user_input" or not payload:
        return request, ()
    questions = []
    for q in json.loads(payload).get("questions") or []:
        options = []
        for o in q.get("options") or []:
            detail = o.get("description") or ""
            options.append(Option(o["label"], "" if detail == o["label"] else detail,
                                  o.get("value") or o["label"]))
        questions.append(Question(q["id"], q.get("header") or "Question", q["question"],
                                  tuple(options), bool(q.get("multiSelect")),
                                  q.get("minSelections") or 1))
    return request, tuple(questions)


_token = (None, 0)


def token():
    """Ask T3's CLI for a short-lived token. It stays in memory only."""
    global _token
    if _token[1] < monotonic():
        result = subprocess.run(
            [CLI, "auth", "session", "issue", "--scope", "orchestration:read",
             "--scope", "orchestration:operate", "--ttl", f"{TOKEN_MINUTES}m",
             "--label", "T3 Dial", "--token-only"],
            capture_output=True, text=True, timeout=10, check=True)
        _token = result.stdout.strip(), monotonic() + (TOKEN_MINUTES - 5) * 60
    return _token[0]


def dispatch(command):
    request("orchestration.dispatchCommand", {"commandId": str(uuid.uuid4()), **command}, command["type"])


def request(tag, payload, name=None):
    """Ask the T3 server on this Mac for one thing, and return its answer."""
    global _token
    try:
        port = int(json.loads((HOME / "userdata/server-runtime.json").read_text())["port"])
        # Always loopback, so the token never leaves this Mac.
        with connect(f"ws://127.0.0.1:{port}/ws?orchestrationProtocol={PROTOCOL}",
                     additional_headers={"Authorization": f"Bearer {token()}"},
                     open_timeout=5, close_timeout=1, max_size=None, proxy=None) as ws:
            ws.send(json.dumps({"_tag": "Request", "id": "1", "tag": tag, "payload": payload, "headers": []}))
            deadline = monotonic() + 15
            while True:
                reply = json.loads(ws.recv(timeout=max(.1, deadline - monotonic())))
                if reply.get("_tag") == "Exit":
                    break
                if reply.get("_tag") == "Defect":
                    raise ActionError("T3 refused that")
    except (OSError, ValueError, KeyError, WebSocketException, subprocess.SubprocessError) as exc:
        _token = (None, 0)
        print("T3 command failed:", type(exc).__name__)
        raise ActionError("Couldn’t reach T3") from exc
    if reply["exit"]["_tag"] != "Success":
        print("T3 refused", name or tag)
        raise ActionError("T3 refused that")
    return reply["exit"].get("value")


def answer(thread_id, request, answers):
    dispatch({"type": "runtime-request.respond", "threadId": thread_id,
              "requestId": request, "answers": answers})


def settle(thread_id):
    dispatch({"type": "thread.settle", "threadId": thread_id})


def stop(thread_id):
    """End the turn in progress and any tasks it delegated, like Stop in T3. Queued messages wait."""
    dispatch({"type": "thread.stop", "threadId": thread_id})


def models(thread_id):
    """The models this thread can change to, from every provider that is on, in T3's order."""
    db = (HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
            row = conn.execute("""
                SELECT json_extract(payload_json, '$.modelSelection')
                FROM orchestration_v2_projection_threads WHERE thread_id = ?
            """, (thread_id,)).fetchone()
        now = json.loads(row[0])
    except (sqlite3.Error, TypeError, ValueError) as exc:
        raise ActionError("Couldn’t read the thread") from exc
    config = request("server.getConfig", {})
    try:
        return parse_models(config, now)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ActionError("Couldn’t read the models") from exc


def parse_models(config, now):
    found = []
    # The thread's own provider comes first.
    for p in sorted(config["providers"], key=lambda p: p["instanceId"] != now["instanceId"]):
        own = p["instanceId"] == now["instanceId"]
        if not own and not (p["enabled"] and p["installed"] and p["status"] not in ("disabled", "error")):
            continue
        preferences = (config["settings"].get("providerModelPreferences") or {}).get(p["instanceId"], {})
        hidden, order = preferences.get("hiddenModels", []), preferences.get("modelOrder", [])
        for m in sorted(p["models"], key=lambda m: order.index(m["slug"]) if m["slug"] in order else len(order)):
            current = own and now["model"] in (m["slug"], *m.get("aliases", ()))
            if current or not (m.get("isLegacy") or m["slug"] in hidden):
                selection = now if current else choice(m, now) if own else {"instanceId": p["instanceId"], "model": m["slug"]}
                found.append(Model(m["name"], p.get("displayName") or p["instanceId"], selection, current, own))
    if not found:
        raise ActionError("No models to choose")
    return tuple(found)


def choice(model, now):
    """Select a model of the same provider. Keep the thread's options, such as its effort, that it has too."""
    has = {d["id"]: d for d in (model.get("capabilities") or {}).get("optionDescriptors", ())}
    keep = [o for o in now.get("options", ()) if o["id"] in has and (
        "options" not in has[o["id"]] or o["value"] in [x["id"] for x in has[o["id"]]["options"]])]
    return {"instanceId": now["instanceId"], "model": model["slug"], **({"options": keep} if keep else {})}


def set_model(thread_id, model, busy=False):
    if busy and not model.own:
        raise ActionError("Wait for this turn")  # T3 would refuse it.
    dispatch({"type": "thread.model-selection.set", "threadId": thread_id, "modelSelection": model.selection})


def ask(thread_id, text):
    """Send the thread's agent a message. A busy agent gets it as its next turn."""
    try:
        # The CLI would deliver this as the answer to an open question.
        if pending(thread_id):
            raise ActionError("Waiting on a question")
        subprocess.run([CLI, "thread", "send", thread_id, "-"], input=text.encode(),
                       capture_output=True, timeout=20, check=True)
    except (OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print("Send failed:", type(exc).__name__)
        raise ActionError("Couldn’t send that") from exc


def compact(thread_id):
    """Have the agent summarize its context. T3 runs this by itself, after any turn in progress."""
    ask(thread_id, "/compact")


def fork(thread):
    """Copy a thread up to its last turn, and show the copy on the Mac."""
    db = (HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
            row = conn.execute("""
                SELECT run_id FROM orchestration_v2_projection_runs
                WHERE thread_id = ? AND status IN ('completed', 'failed', 'interrupted')
                ORDER BY ordinal DESC LIMIT 1
            """, (thread.id,)).fetchone()
    except sqlite3.Error as exc:
        raise ActionError("Couldn’t read the thread") from exc
    if not row:
        raise ActionError("Nothing to fork yet")
    copy = str(uuid.uuid4())
    dispatch({"type": "thread.fork", "sourceThreadId": thread.id, "targetThreadId": copy,
              "sourcePoint": {"type": "run", "runId": row[0]},
              "createdBy": "user", "creationSource": "web"})
    try:
        open_thread(replace(thread, id=copy, link=thread.link.rsplit("/", 1)[0] + "/" + copy))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print("Open failed:", type(exc).__name__)  # The fork is still in the list.


def new_thread(project):
    """Start an empty thread with T3's defaults and show it on the Mac."""
    key = str(uuid.uuid4())
    try:
        settings = json.loads((HOME / "userdata/settings.json").read_text())
        machine = (HOME / "userdata/environment-id").read_text().strip()
        chosen = {**settings, **settings.get("projectSettingsOverrides", {}).get(project.id, {})}
        model = chosen.get("defaultModelSelection") or last_model()
        branch = subprocess.run(["/usr/bin/git", "-C", project.root, "branch", "--show-current"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
        git = (Path(project.root) / ".git").exists()
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print("New thread failed:", type(exc).__name__)
        raise ActionError("Couldn’t read T3’s settings") from exc
    if not model:
        raise ActionError("Pick a model in T3 first")
    # T3 replaces this title after the first message.
    dispatch({"type": "thread.create", "threadId": key, "projectId": project.id, "title": NEW.title,
              "modelSelection": model, "runtimeMode": chosen.get("defaultRuntimeMode") or "full-access",
              "interactionMode": "default", "branch": branch or None, "worktreePath": None,
              "createdBy": "user", "creationSource": "web"})
    thread = Session(key, project.name, NEW.title, "idle", f"https://app.t3.codes/threads/{machine}/{key}",
                     datetime.now(timezone.utc).isoformat(), icons.find(project.root, project.favicon), git=git)
    try:
        open_thread(thread)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print("Open failed:", type(exc).__name__)  # The thread is still in the list.
    return thread


def last_model():
    """The model of the newest thread the user started in T3, which T3 also reuses."""
    db = (HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
        row = conn.execute("""
            SELECT json_extract(payload_json, '$.modelSelection') FROM orchestration_v2_projection_threads
            WHERE json_extract(payload_json, '$.createdBy') = 'user'
              AND json_extract(payload_json, '$.creationSource') = 'web'
            ORDER BY created_at DESC LIMIT 1
        """).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def create_pr(thread_id):
    ask(thread_id, "Create a pull request for the work in this thread. Commit this thread's "
                   "changes if they are not committed yet, leave unrelated changes alone, push a "
                   "branch, and open the pull request. Do not merge it.")


def fix_comments(thread_id, url, comment=None):
    if comment:
        what = f"Address this review comment on {url}: {comment.url}"
    else:
        what = (f"Address the unresolved review comments on {url}. Read every open thread, "
                "but skip those where this account already replied last.")
    ask(thread_id, what + " Check that each point is right before changing code. Push the fixes to "
                          "the pull request branch, reply on the comment, and resolve what you "
                          "fixed. If you disagree, reply with why and leave it open. Do not merge.")


QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    viewerDefaultMergeMethod
    pullRequest(number: $number) {
      number title state isDraft mergeable mergeStateStatus reviewDecision headRefOid baseRefName
      commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
      reviewThreads(first: 100) {
        pageInfo { hasNextPage }
        nodes { isResolved path line comments(first: 1) {
          nodes { author { login } bodyText url } }
          last: comments(last: 1) { totalCount nodes { viewerDidAuthor } } }
      }
    }
  }
}"""


def gh(*args, timeout=20):
    if not GH:
        raise ActionError("Install gh on the Mac")
    try:
        return subprocess.run([GH, *args], capture_output=True, text=True, timeout=timeout,
                              check=True, env={**os.environ, "GH_PROMPT_DISABLED": "1"}).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        print("gh failed:", type(exc).__name__)
        raise ActionError("GitHub didn’t respond") from exc


def pull_request(url):
    match = PR_URL.fullmatch(url)
    if not match:
        raise ActionError("Not a GitHub PR")
    owner, name, number = match.groups()
    out = gh("api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}",
             "-f", f"name={name}", "-F", f"number={number}")
    try:
        repo = json.loads(out)["data"]["repository"]
        return parse_pr(url, repo)
    except (ValueError, KeyError, TypeError) as exc:
        raise ActionError("GitHub didn’t respond") from exc


def replied(thread):
    """True when this account answered last. A comment opens again if the reviewer writes back."""
    last = thread["last"]
    return last["totalCount"] > 1 and bool(last["nodes"]) and last["nodes"][0]["viewerDidAuthor"]


def parse_pr(url, repo):
    pr = repo["pullRequest"]
    comments = []
    for thread in pr["reviewThreads"]["nodes"]:
        first = (thread["comments"]["nodes"] or [None])[0]
        if thread["isResolved"] or not first or replied(thread):
            continue
        place = thread["path"].rsplit("/", 1)[-1] + (f":{thread['line']}" if thread["line"] else "")
        comments.append(Comment((first["author"] or {}).get("login", "ghost"), place,
                                " ".join(first["bodyText"].split()), first["url"]))
    commits = pr["commits"]["nodes"]
    rollup = commits and commits[0]["commit"]["statusCheckRollup"]
    checks = rollup["state"] if rollup else ""
    problem = warning = ""
    if pr["isDraft"]:
        problem = "Still a draft"
    elif pr["mergeable"] == "CONFLICTING":
        problem = "Has conflicts"
    elif pr["mergeStateStatus"] == "BLOCKED":
        problem = ("Changes requested" if pr["reviewDecision"] == "CHANGES_REQUESTED"
                   else "Needs approval" if pr["reviewDecision"] == "REVIEW_REQUIRED"
                   else "Checks running" if checks in ("PENDING", "EXPECTED")
                   else "Checks failed" if checks in ("FAILURE", "ERROR") else "Blocked on GitHub")
    elif pr["mergeStateStatus"] == "BEHIND":
        problem = "Behind its base"
    elif checks in ("FAILURE", "ERROR"):
        warning = "Checks failed"
    elif checks in ("PENDING", "EXPECTED"):
        warning = "Checks still running"
    elif comments:
        warning = f"{len(comments)} open comment" + "s" * (len(comments) != 1)
    return PullRequest(url, pr["number"], pr["title"], pr["state"], pr["baseRefName"],
                       pr["headRefOid"], repo["viewerDefaultMergeMethod"].lower(), problem, warning,
                       tuple(comments), pr["reviewThreads"]["pageInfo"]["hasNextPage"])


def merge(pr):
    """Merge exactly the commit that was shown. Branch protection still applies."""
    if pr.method not in ("merge", "squash", "rebase"):
        raise ActionError("Merge it on GitHub")
    gh("pr", "merge", pr.url, f"--{pr.method}", "--match-head-commit", pr.head, timeout=45)
    try:
        return "Merged" if pull_request(pr.url).state == "MERGED" else "Merge queued"
    except ActionError:
        return "Merge sent"
