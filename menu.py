"""What the dial shows after a press: questions, actions, comments and confirmations."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
import sqlite3

from activity import Activity, REFRESH_SECONDS
from dictation import Dictation
import icons
import pages
import reader
import remote
from remote import ActionError
from sessions import NEW, Session, destinations

IDLE_SECONDS = 120
NOTE_SECONDS = 1.8
END_SECONDS = .25  # Rest on Back this long before another turn leaves, so a fast spin only reaches it.


@dataclass(frozen=True)
class Item:
    id: str
    label: str
    detail: str = ""
    checked: bool | None = None


@dataclass(frozen=True)
class Page:
    """One drawable screen. Equal pages are the same picture."""
    kind: str  # menu, question, text or note
    header: str
    body: str = ""
    items: tuple = ()
    index: int = 0
    tone: str = "running"
    step: tuple = (0, 1, 0, 1)  # For pages to read: which of how many, and which part of how many.
    voice: str = ""       # Who is speaking: agent, user or other.
    voices: tuple = ()    # Who sent each message, oldest first.
    hint: str = "Tap glass to go back"
    title: str = ""       # For menus: written along the top, in the arc that shows how far down the list this is.
    project: str = ""     # For menus, which keep the heading of the thread's card.
    icon: tuple | None = None
    pulls: tuple = ()     # For menus: the thread's pull requests, as (number, state).
    button: str = ""      # What a press does on a page to read, if not going back.
    place: str | None = None  # Beside the name on a page to read. By default, which of how many.


def plural(count, word):
    return f"{count} {word}" + "s" * (count != 1)


class Screen:
    """A list to turn through. Subclasses supply items and handle a press."""
    kind = "menu"
    tone = "running"
    hint = "Crank left to go back"
    title = ""
    start = 1  # The choice selected at first. Back comes before it.

    def __init__(self, menu):
        self.menu = menu
        self.current = None

    def items(self):
        return ()

    @property
    def index(self):
        # Follow the item, not its position, when a refresh changes the list.
        items = self.items()
        return next((i for i, x in enumerate(items) if x.id == self.current), min(self.start, max(0, len(items) - 1)))

    def turn(self, delta):
        items = self.items()
        if items:
            self.current = items[max(0, min(len(items) - 1, self.index + delta))].id

    def page(self):
        thread = self.menu.thread
        return Page(self.kind, self.header(), self.body(), self.items(), self.index, self.tone,
                    hint=self.hint, title=self.title, project=thread.project, icon=thread.icon, pulls=thread.pulls)

    def at_back(self):
        """True on a Back that starts the list. Turning left from there leaves too."""
        items = self.items()
        return bool(items) and items[0].id == "back" and self.index == 0

    def header(self):
        return self.menu.thread.title

    def body(self):
        return ""

    def press(self, item):
        raise NotImplementedError


class Reading(Screen):
    """Read the conversation, starting at the top of the newest one.
    Turning back goes up through the older ones. A press leads back to the actions. A tap does nothing, so swiping is safe."""
    kind = "reader"
    title = "Messages"
    hint = "Press to go back"

    def __init__(self, menu):
        super().__init__(menu)
        self.source = Activity()
        self.names = {"agent": self.source.agent(menu.thread.id), "user": "You", "other": "Other agent"}
        self.messages = ()
        self.texts = {}
        self.part = self.scroll = 0
        self.next = 0
        self.refresh(0)

    def refresh(self, now):
        if now < self.next:
            return
        self.next = now + REFRESH_SECONDS
        messages = self.source.messages(self.menu.thread.id)
        if messages is None:
            return
        self.messages = messages
        if messages:
            # Only the newest can still change.
            self.texts.pop(messages[0][0], None)
        self.part = min(self.part, len(self.parts()) - 1)
        self.scroll = min(self.scroll, self.stops() - 1)

    @property
    def index(self):
        return next((i for i, m in enumerate(self.messages) if m[0] == self.current), 0)

    def text(self):
        if not self.messages:
            return "No messages yet"
        key = self.messages[self.index][0]
        if key not in self.texts:
            text = self.source.read(key)
            if not text:
                return "Loading…"
            self.texts[key] = text
        return self.texts[key]

    def parts(self):
        return reader.parts(self.text())

    def body(self):
        return self.parts()[self.part]

    def stops(self):
        return reader.stops(self.body())

    def turn(self, delta):
        """Move down the thread, toward the newest, or back up it."""
        for _ in range(abs(delta)):
            index = self.index
            if delta > 0:
                if self.scroll + 1 < self.stops():
                    self.scroll += 1
                elif self.part + 1 < len(self.parts()):
                    self.part, self.scroll = self.part + 1, 0
                elif index:
                    self.current, self.part, self.scroll = self.messages[index - 1][0], 0, 0
            elif self.scroll:
                self.scroll -= 1
            elif self.part or index + 1 < len(self.messages):
                if self.part:
                    self.part -= 1
                else:
                    self.current = self.messages[index + 1][0]
                    self.part = len(self.parts()) - 1
                self.scroll = self.stops() - 1
        if self.index == self.part == self.scroll == 0:
            self.current = None  # Stay on the newest as more arrives.
        elif self.messages:
            self.current = self.messages[self.index][0]

    def header(self):
        return self.names[self.voice()]

    def voice(self):
        return self.messages[self.index][1] if self.messages else "agent"

    def page(self):
        return Page(self.kind, self.header(), self.body(), tuple(Item(str(i), "") for i in range(self.stops())),
                    self.scroll, self.tone,
                    (max(0, len(self.messages) - 1 - self.index), max(1, len(self.messages)), self.part, len(self.parts())),
                    self.voice(), tuple(who for _, who in reversed(self.messages)), self.hint,
                    self.title)

    def press(self, item=None):
        self.menu.back()


class Actions(Screen):
    title = "Actions"
    start = 0  # A second press closes what the first one opened.

    def __init__(self, menu, talk=False):
        super().__init__(menu)
        self.approval = False
        self.prs = {}
        if menu.thread.status == "waiting":
            self.approval = True
            return
        if talk:
            self.talk()
        for url in menu.thread.prs:
            menu.load(url, lambda: remote.pull_request(url), self.prs)

    def talk(self):
        """Start listening right away. Turning to another action stops it."""
        self.current = "dictate"
        self.menu.voice.start(self.menu.thread)

    def items(self):
        thread = self.menu.thread
        read = Item("read", "Read messages")
        if self.approval:
            return (Item("back", "Back"), read, Item("open", "Show on Mac", "Needs you on the Mac"))
        voice = self.menu.voice
        items = [Item("back", "Back"),
                 Item("dictate", *{"asking": ("Allow on Mac", "T3 Dial, in Accessibility"),
                                   "starting": ("Starting…", "Get ready to talk"),
                                   "on": ("Listening", "Press to send")}.get(
                                       voice.state, ("Dictate", voice.error or "Talk to the agent"))), read]
        if thread.status == "running":
            items.append(Item("stop", "Stop", "End this turn"))
        several = len(thread.prs) > 1
        merged = False
        for url in thread.prs:
            pr = self.prs.get(url)
            number = url.rsplit("/", 1)[1]
            suffix = f" #{number}" if several else ""
            if isinstance(pr, remote.PullRequest) and pr.state != "OPEN":
                merged = merged or pr.state == "MERGED"
                continue
            if pr is None:
                comments = problem = "Checking GitHub…"
            elif isinstance(pr, str):
                comments = problem = pr
            else:
                comments = f"{len(pr.comments)}{'+' if pr.more else ''} open" if pr.comments else "None open"
                problem = pr.problem or pr.warning or f"#{number} into {pr.base}"
            items += [Item(f"comments {url}", "Comments" + suffix, comments),
                      Item(f"merge {url}", ("Merge" + suffix) if several else "Merge PR", problem)]
        create = Item("create", "Create PR", "Ask the agent to open one")
        settle = Item("settle", "Settle", "Done with this thread")
        if thread.git and not thread.prs and not merged:
            items.append(create)
        if thread.status != "running":
            items.append(settle)
        items.append(Item("model", "Change model", "After this turn" if thread.status == "running" else "For your next message"))
        items.append(Item("compact", "Compact", "After this turn" if thread.status == "running" else "Free up its context"))
        if thread.status != "running":
            items.append(Item("fork", "Fork", "Continue in a copy"))
        return tuple(items)

    def page(self):
        page = super().page()
        return replace(page, hint="Turn to cancel") if self.menu.voice.live else page

    def turn(self, delta):
        self.menu.voice.cancel()
        super().turn(delta)

    def press(self, item):
        menu, thread = self.menu, self.menu.thread
        name, _, url = item.id.partition(" ")
        if name == "back":
            menu.back()
        elif name == "dictate":
            if menu.voice.state == "on":
                menu.voice.send()
                menu.close()
            elif menu.voice.state in ("off", "asking"):  # Asking again brings back a dismissed prompt.
                menu.voice.start(thread)
        elif name == "read":
            menu.push(Reading(menu))
        elif name == "open":
            menu.open_on_mac = True
            menu.close()
        elif name == "stop":
            menu.run("Stopping", lambda: remote.stop(thread.id), "Stopped")
        elif name == "settle":
            menu.run("Settling", lambda: remote.settle(thread.id), leaves=True)
        elif name == "model":
            menu.push(Models(menu))
        elif name == "compact":
            menu.run("Asking to compact", lambda: remote.compact(thread.id), "Compact requested")
        elif name == "fork":
            menu.run("Forking", lambda: remote.fork(thread), "Forked", .6)
        elif name == "create":
            menu.run("Asking for a PR", lambda: remote.create_pr(thread.id), "PR requested")
        else:
            pr = self.prs.get(url)
            if not isinstance(pr, remote.PullRequest):
                return
            if name == "comments":
                if pr.comments:
                    menu.push(Comments(menu, pr))
            elif not pr.problem:
                menu.push(Merge(menu, pr))


class Models(Screen):
    """Choose the model for the rest of the thread, starting on the current one."""
    title = "Models"

    def __init__(self, menu):
        super().__init__(menu)
        self.loaded = {}
        thread = menu.thread.id
        menu.load("models", lambda: remote.models(thread), self.loaded)

    def models(self):
        found = self.loaded.get("models")
        return found if isinstance(found, tuple) else ()

    def items(self):
        back = Item("back", "Back")
        if not self.models():
            return back, Item("wait", self.loaded.get("models", "Loading…"))
        busy = self.menu.thread.status == "running"
        return back, *(Item(self.key(m), m.name, "Current model" if m.current else
                            f"{m.provider}, after this turn" if busy and not m.own else m.provider) for m in self.models())

    @staticmethod
    def key(model):
        # Two providers can offer the same model.
        return f"{model.selection['instanceId']} {model.selection['model']}"

    @property
    def start(self):
        return next((i for i, m in enumerate(self.models(), 1) if m.current), 1)

    def press(self, item):
        model = next((m for m in self.models() if self.key(m) == item.id), None)
        if item.id == "back" or model and model.current:
            return self.menu.back()
        if model:
            thread = self.menu.thread
            self.menu.run("Changing model", lambda: remote.set_model(thread.id, model, thread.status == "running"), model.name)


class Projects(Screen):
    """Choose where a new thread starts. The heading shows the choice as its card will look."""
    title = "Projects"

    def __init__(self, menu, projects):
        super().__init__(menu)
        self.projects = {p.id: p for p in projects}
        self.icons = {}
        for p in projects:
            menu.load(p.id, lambda p=p: icons.find(p.root, p.favicon), self.icons)

    def items(self):
        return (Item("back", "Back"),) + tuple(Item(p.id, p.name) for p in self.projects.values())

    def page(self):
        page = super().page()
        project = self.projects.get(page.items[page.index].id)
        return replace(page, project=project.name, icon=self.icons.get(project.id)) if project else page

    def press(self, item):
        if item.id == "back":
            return self.menu.back()
        project = self.projects[item.id]
        self.menu.run("Creating", lambda: remote.new_thread(project))


class Merge(Screen):
    title = "Merge"
    start = 0

    def __init__(self, menu, pr):
        super().__init__(menu)
        self.pr = pr
        self.tone = "waiting" if pr.warning else "completed"

    def header(self):
        return self.pr.title

    def items(self):
        # Cancel comes first, so a second accidental press cannot merge.
        return (Item("back", "Cancel"),
                Item("merge", f"Merge #{self.pr.number}", self.pr.warning or f"into {self.pr.base}"))

    def press(self, item):
        if item.id == "back":
            return self.menu.back()
        self.menu.run(f"Merging #{self.pr.number}", self.merge)

    def merge(self):
        text = remote.merge(self.pr)
        if text == "Merged":
            self.menu.merged.add(self.pr.url)
        return text


class Comments(Screen):
    """Every comment in one list, then a page for each. A press fixes what is on screen.
    Turning left from the start goes back. A tap does nothing, so swiping is safe."""
    kind = "reader"
    title = "Comments"

    def __init__(self, menu, pr):
        super().__init__(menu)
        self.pr = pr
        self.number = self.part = self.scroll = 0
        self.pages = [(c, c.place, f"**{c.author}**\n\n{c.text or '(No text)'}") for c in pr.comments]
        if len(self.pages) > 1:
            listed = "\n".join(f"- **{c.place}** {c.text or '(No text)'}" for c in pr.comments)
            self.pages.insert(0, (None, plural(len(pr.comments), "comment"), listed))

    def parts(self):
        return reader.parts(self.pages[self.number][2])

    def body(self):
        return self.parts()[self.part]

    def items(self):
        return tuple(Item(str(i), "") for i in range(reader.stops(self.body())))

    @property
    def index(self):
        return self.scroll

    def turn(self, delta):
        """Scroll down this page and on to the next, or back up."""
        for _ in range(abs(delta)):
            if delta > 0:
                if self.scroll + 1 < len(self.items()):
                    self.scroll += 1
                elif self.part + 1 < len(self.parts()):
                    self.part, self.scroll = self.part + 1, 0
                elif self.number + 1 < len(self.pages):
                    self.number, self.part, self.scroll = self.number + 1, 0, 0
            elif self.scroll:
                self.scroll -= 1
            elif self.part or self.number:
                if self.part:
                    self.part -= 1
                else:
                    self.number -= 1
                    self.part = len(self.parts()) - 1
                self.scroll = len(self.items()) - 1

    def at_back(self):
        return self.number == self.part == self.scroll == 0

    def page(self):
        comment, name, _ = self.pages[self.number]
        several = len(self.pages) > 1
        return Page(self.kind, name, self.body(), self.items(), self.scroll, self.tone,
                    (self.number, len(self.pages), self.part, len(self.parts())), "agent", ("agent",) * len(self.pages),
                    self.hint, self.title,
                    button="Fix all" if not comment else "Fix this one" if several else "Fix it",
                    place=f"{self.number} of {len(self.pages) - 1}" if comment and several else "")

    def press(self, item=None):
        thread, url, comment = self.menu.thread.id, self.pr.url, self.pages[self.number][0]
        self.menu.run("Sending to the agent", lambda: remote.fix_comments(thread, url, comment),
                      "Agent is on it")


class Ask(Screen):
    """One question. Later questions stack on top, so back returns to the last."""
    kind = "question"
    tone = "waiting"
    start = 1  # The first answer, just after Back.

    def __init__(self, menu, request, questions, step=0, answers=None):
        super().__init__(menu)
        self.request, self.questions, self.step = request, questions, step
        self.answers = dict(answers or {})
        self.question = questions[step]
        self.chosen = set()

    def header(self):
        q = self.question
        return q.header + (f"  ·  {self.step + 1} of {len(self.questions)}"
                           if len(self.questions) > 1 else "")

    def body(self):
        return self.question.text

    def page(self):
        page = super().page()
        reading = page.items[page.index].id == "read"
        return replace(page, kind="text") if reading else page

    def items(self):
        q = self.question
        items = [Item(f"option {i}", o.label, o.detail, i in self.chosen if q.multiple else None)
                 for i, o in enumerate(q.options)]
        if not pages.round_lines(q.text)[2]:
            # Give it a page of its own before the options.
            items.insert(0, Item("read", "See answers"))
        if q.multiple and len(self.chosen) >= q.minimum:
            last = self.step + 1 == len(self.questions)
            items.append(Item("done", "Send" if last else "Next", f"{len(self.chosen)} selected"))
        items.append(Item("open", "Type it on Mac" if q.options else "Answer on Mac"))
        return (Item("back", "Back"), *items)

    def press(self, item):
        q = self.question
        if item.id == "back":
            return self.menu.back()
        if item.id == "open":
            self.menu.open_on_mac = True
            return self.menu.close()
        if item.id == "read":
            return self.turn(1)
        if item.id == "done":
            value = [q.options[i].value for i in sorted(self.chosen)]
        else:
            choice = int(item.id.split()[1])
            if q.multiple:
                self.chosen ^= {choice}
                return
            value = q.options[choice].value
        answers = {**self.answers, q.id: value}
        if self.step + 1 < len(self.questions):
            return self.menu.push(Ask(self.menu, self.request, self.questions, self.step + 1, answers))
        thread, request = self.menu.thread.id, self.request
        self.menu.run("Sending answer", lambda: remote.answer(thread, request, answers), "Answered")


class Menu:
    def __init__(self, pool=None, voice=None):
        self.pool = pool or ThreadPoolExecutor(max_workers=2)
        self.voice = voice or Dictation()
        self.notice = ""      # Something to say on the thread's card.
        self.thread = None
        self.screens = []
        self.loads = []
        self.job = None
        self.note = None
        self.touched = 0
        self.ended = 0        # When Back was reached, by a turn or by opening.
        self.note_for = NOTE_SECONDS
        self.open_on_mac = False
        self.changed = False
        self.leaving = False  # The running action removes its thread from the list.
        self.left = None      # The thread it removed.
        self.made = None      # The thread it created.
        self.merged = set()   # Links to pull requests merged from here. T3 can take minutes to notice.
        self.folders = ()     # Limits new threads to these projects.

    @property
    def active(self):
        return self.thread is not None

    @property
    def busy(self):
        return self.job is not None

    def open(self, thread, now, talk=False):
        """Open the thread's question, or its actions. Talk starts dictation."""
        self.close()
        self.voice.error = ""
        self.thread, self.touched, self.ended = thread, now, now
        if thread == NEW:
            try:
                return self.push(Projects(self, destinations(self.folders)))
            except sqlite3.Error as exc:
                print("Projects unavailable:", type(exc).__name__)
                self.notice = "T3 unavailable"
                return self.close()
        if thread.status == "waiting":
            try:
                found = remote.pending(thread.id)
            except (sqlite3.Error, ValueError, KeyError) as exc:
                print("Question unavailable:", type(exc).__name__)
                found = None
            if found and found[1]:
                return self.push(Ask(self, *found))
        self.push(Actions(self, talk))

    def close(self):
        # A running action keeps its thread on screen until it reports back.
        self.voice.cancel()
        self.thread = self.job = self.note = None
        self.leaving = False
        self.screens, self.loads = [], []

    def push(self, screen):
        self.screens.append(screen)

    def back(self):
        if self.busy or self.note:
            return
        self.voice.cancel()
        self.screens.pop()
        if not self.screens:
            self.close()

    def load(self, key, work, into):
        self.loads.append((key, self.pool.submit(work), into))

    def run(self, label, work, done=None, note_for=NOTE_SECONDS, leaves=False):
        self.leaving = leaves
        self.note_for = note_for
        self.note = Page("note", self.thread.title, label + "…")
        self.job = self.pool.submit(work), done

    def turn(self, delta, now, stay=False):
        """Move through the page. Stay when the dial itself decides when a turn leaves."""
        self.touched = now
        if self.busy or self.note:
            return
        screen = self.screens[-1]
        if not screen.at_back():
            screen.turn(delta)
            if screen.at_back():
                self.ended = now
        elif delta > 0:
            screen.turn(delta)
        elif not stay:
            # A swipe can run on past the start, so leave only after a pause.
            ready, self.ended = now - self.ended >= END_SECONDS, now
            if ready:
                self.back()

    def leave(self, now):
        """The dial turned past Back, and is already sliding the menu away."""
        self.touched = now
        if self.active and not self.note and self.screens[-1].at_back():
            self.back()

    def press(self, now, hold=False):
        self.touched = now
        if self.busy or self.note:
            return
        screen = self.screens[-1]
        if isinstance(screen, Reading):
            screen.press()  # Back to the actions.
            if hold and not self.screens[-1].approval:
                self.screens[-1].talk()
            return
        screen.press(screen.items()[screen.index])

    def tap(self, now):
        """Choose, like a press. A question goes back, and pages to read ignore it."""
        self.touched = now
        if isinstance(self.screens[-1], Ask):
            self.back()
        elif not isinstance(self.screens[-1], (Reading, Comments)):
            self.press(now)

    def sync(self, items):
        """Keep up with the thread list. Leave when the thread is gone or answered."""
        if not self.active or self.thread == NEW:
            return
        thread = next((t for t in items if t.id == self.thread.id), None)
        if self.leaving and not thread:
            return self.close()
        if self.busy or self.note:
            return
        answering = isinstance(self.screens[0], Ask)
        if not thread or (answering and thread.status != "waiting"):
            return self.close()
        if not answering and thread.status == "waiting" and self.thread.status != "waiting":
            return self.close()
        self.thread = thread

    def poll(self, now):
        """Collect finished work. Call this on every pass of the main loop."""
        heard = self.voice.poll(now)
        if heard == "failed" and not self.active:
            self.notice = self.voice.error
        elif heard == "ended" and self.active:
            self.close()  # Sent or canceled at the Mac.
        if self.voice.state in ("starting", "on"):
            self.touched = now  # Talking should not time out.
        if self.screens and isinstance(self.screens[-1], Reading):
            self.screens[-1].refresh(now)
            if self.thread.status == "running":
                self.touched = now  # Watching live updates should not time out.
        for entry in [x for x in self.loads if x[1].done()]:
            self.loads.remove(entry)
            key, future, into = entry
            try:
                into[key] = future.result()
            except ActionError as exc:
                into[key] = str(exc)
        if self.job and self.job[0].done():
            future, done = self.job
            self.job, self.touched = None, now
            try:
                text = future.result() or done
                self.changed = True
                if isinstance(text, Session):
                    self.made = text
                    return self.close()
                if self.leaving:
                    # The thread is gone, so do not keep its title up to say so.
                    self.left = self.thread.id
                    return self.close()
                self.note = Page("note", self.thread.title, text, tone="completed")
            except ActionError as exc:
                self.leaving = False
                self.note = Page("note", self.thread.title, str(exc), tone="failed")
                self.note_for = NOTE_SECONDS
        elif self.note and not self.busy and now - self.touched > self.note_for:
            self.close()
        elif self.active and not self.busy and now - self.touched > IDLE_SECONDS:
            self.close()

    def page(self):
        return self.note or self.screens[-1].page()
