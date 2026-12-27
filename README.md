# T3 Dial

A USB session switcher for T3 Code on macOS and the [Elecrow CrowPanel 2.1-inch rotary display](https://www.elecrow.com/crowpanel-2-1inch-hmi-esp32-rotary-display-480-480-ips-round-touch-knob-screen.html) (DHE03921D). The ESP32-S3 drives the screen and reads the inputs. The Mac draws the cards with system fonts and sends only the visible pixels over USB. No network listener, Wi-Fi credentials or API keys are needed.

![T3 Dial showing a working thread](docs/images/hero.png)

[Hardware](#hardware) · [Assembly](#assembly) · [Screens](#screens) · [Controls](#controls) · [Install](#install) · [How the code works](#how-the-code-works) · [Firmware](#firmware-development) · [Tests](#verification)

## Hardware

- **Dial:** [Elecrow CrowPanel 2.1-inch HMI ESP32 Rotary Display](https://www.elecrow.com/crowpanel-2-1inch-hmi-esp32-rotary-display-480-480-ips-round-touch-knob-screen.html), model DHE03921D. It has an ESP32-S3, a 480 × 480 round touchscreen and a knob that turns and presses.
- **Enclosure:** three printed parts that hold the dial at 35 degrees.
- **Weight:** 16 US quarters, optional. The base has two pockets for seven and two for one.
- **Feet:** small self-adhesive rubber pads for the bottom, so the dial does not slide when you turn or press the knob.

### Printed parts

| Part | STL | Sliced for Bambu A1 mini | Filament | Print time |
| --- | --- | --- | --- | --- |
| Cup, clips onto the dial's circuit board | [cup.stl](enclosure/cup.stl) | [cup.3mf](enclosure/cup.3mf) | 11 g black | 36 min |
| Body, the outer shell | [body.stl](enclosure/body.stl) | [body.3mf](enclosure/body.3mf) | 49 g black | 1 h 28 min |
| Base, the bottom plate and accent line | [base.stl](enclosure/base.stl) | [base.3mf](enclosure/base.3mf) | 20 g white | 40 min |

The STLs are in millimetres and already turned the way they should print. The 3MF files use PLA, a 0.4 mm nozzle, 0.2 mm layers, four walls, 25% infill and no supports. The body has a 4 mm outer brim.

To change the design, edit the dimensions at the top of [enclosure/build.py](enclosure/build.py) and regenerate the STLs. The 3MF files must be sliced again separately.

```sh
.venv/bin/pip install cadquery
.venv/bin/python enclosure/build.py
```

## Assembly

The parts snap together without screws or glue. You need the dial, its USB cable, the three printed parts, adhesive rubber pads for the bottom and, for weight, 16 US quarters.

[Install T3 Dial](#install) first, and check that the screen and knob work before you put the dial in the enclosure.

<img src="docs/images/parts.png" width="560" alt="From top to bottom: dial, cup, body, 16 quarters and base">

The pictures are drawn from the STL files. The dial, cable and coins are simplified.

<table>
<tr>
<td width="50%"><img src="docs/images/step-1.png" alt="The dial above the cup, with the USB socket on the same side as the cup's tab"></td>
<td><b>1. Clip the dial into the cup.</b><br>Put the dial's USB socket on the same side as the small tab on the cup's rim. The three brass standoffs go into the three posts. Press evenly until the four arms click over the edge of the circuit board.</td>
</tr>
<tr>
<td><img src="docs/images/step-2.png" alt="The dial and cup above the opening in the body"></td>
<td><b>2. Push the cup into the body.</b><br>Point the tab at the back, the tall side with the cable notch. Press until both latches click. The body has a slot for the tab at every quarter turn, so you can choose another side if the picture is not upright.</td>
</tr>
<tr>
<td><img src="docs/images/step-3.png" alt="The body from below, with the cable plugged in through a window in the cup"></td>
<td><b>3. Plug in the cable.</b><br>Turn it over. Plug the cable into USB IN through the window in the cup, and lead it to the notch at the back.</td>
</tr>
<tr>
<td><img src="docs/images/step-4.png" alt="The base with quarters in its four pockets and the cable between its three pegs"></td>
<td><b>4. Fill the base.</b><br>Put seven quarters in each of the two tall pockets and one in each of the two shallow ones. Weave the cable between the three pegs, so a tug does not reach the socket.</td>
</tr>
<tr>
<td><img src="docs/images/step-5.png" alt="The body above the base, with the cable leaving at the back"></td>
<td><b>5. Snap on the base.</b><br>Keep the base flat on the desk so the quarters stay in. Line up its cable groove with the notch in the body, then press down until all four clips click. Check that the cable is not pinched.</td>
</tr>
</table>

**Last, add the rubber pads.** Turn the dial over, wipe the bottom clean and stick the pads near the edge of the base, spaced evenly. Without them, the smooth plastic slides on the desk as you use the knob.

Then plug the cable into your Mac and [install the helper](#install).

## Screens

These use made-up threads.

| | | |
| :---: | :---: | :---: |
| ![A card with your last prompt, the agent's latest message and the file it is editing](docs/images/working.png) | ![A card filled with amber that shows the agent's question and Push to answer](docs/images/needs-input.png) | ![A card with your last prompt, the agent's reply and a green Done label](docs/images/done.png) |
| **Working**, with the current step | **Needs input** | **Done**, with the context left |
| ![A menu with Back selected](docs/images/actions.png) | ![A conversation, at message 7 of 7](docs/images/messages.png) | ![A menu that says Listening, press to send](docs/images/dictate.png) |
| **Actions**, after a press | **Read messages** | **Dictate**, after a press and hold |
| ![A question with Metric selected](docs/images/question.png) | ![Two review comments in a list, with a Fix all button below](docs/images/comments.png) | ![A card with a plus](docs/images/new-thread.png) |
| **Answer a question** | **Fix review comments** | **Start a thread** |

## Controls

- **Select a thread in T3 Code** to move the dial to that thread. The next turn starts from the new selection.
- **Rotate** one click to switch one thread in T3 Code. The order matches T3's sidebar, with the top of its list just left of the New thread card. Turn counterclockwise to move down the list: pinned threads, then the rest from newest to oldest, then working threads. Threads that need input stay in their normal place. Threads dragged in the sidebar keep their position. Turning past either end wraps around. Fast turns update the dial while T3 follows the final selection after a 140 ms pause. If another app is in front, T3 stays behind it and switches to that thread when you go back to T3.
- **Read the ring** to see every thread at once. Each mark is one thread: blue is working, amber needs input, purple needs you to do something else, such as approve a sign-in, green is done, red failed and gray is everything else. As in T3, a finished thread stays marked Done until you open it. Turning to it opens it once T3 is in front, which clears the mark. The small plus at the right end is the New thread card. The large mark is the card on screen.
- **Look beside the icon** to see which projects are next. The faded icons are the two threads on either side. They slide as you turn, and stop at the ends of the list.
- **See pull requests** after the project name. A green icon is ready to merge, amber is waiting on checks or a review, and a red cross has failing checks, conflicts or requested changes. Gray is a draft and purple is merged. Closed ones are hidden. When there are more than fit, the rest are counted, such as +2. The states are the ones T3 last saw on GitHub.
- **Watch** a working thread. Its card shows the agent's latest message and current step, such as the file it is reading or the command it is running. Activity refreshes every half second. The helper checks all displayed threads for status changes every 100 ms.
- **Read** a finished thread. Its card shows the start of the agent's last message. Tap it to read the rest, including any tables.
- **Press the knob or tap the card** to open the thread's actions. Back is selected, so a second press closes them. Turn clockwise for Dictate, Read messages and the rest. If the thread is waiting on a question, this opens the question instead.
- **Read messages** shows the conversation. It opens at the top of the newest message, with the arc across the top lit almost to its right end. Turn clockwise to scroll down it. Turn counterclockwise to go back up through all its earlier messages. The label at the top says who is speaking: the agent by name in blue, You in solid violet, or Other agent in green for a message from another thread. The text and arc use the same colors. Commands are left out. Tables appear as grids. One that is too wide becomes a list, with each row under its first cell. The arc has a notch between messages, oldest on the left, and lights up as you scroll through each one. Past 100 messages the notches are left out.
- **Start a thread** from the rightmost card, New thread. Press it, turn to a project and press again. The dial creates an empty thread there, opens it on the Mac and moves to its card. It uses the model and permission defaults set in T3, or else the model of your last thread. It works in the project folder, not a new worktree. Choose Back to leave without creating one.
- **Press and hold** for half a second to talk to the agent. The thread opens on the Mac with T3's dictation on, and the dial shows Listening. Press to send what you said and return to the thread's card. Turn to discard it and choose another action instead. A thread waiting on a question opens the question instead.
- **Swipe up or down** in a menu or conversation to scroll it, the same as turning. In a conversation, dragging past the end of a message opens the next one.
- **Go back** from a menu by choosing Back, which comes first, or by turning counterclockwise once more from it. In a conversation, press the knob. Tapping there does nothing, so it cannot get in the way of swiping. A question opens on its first answer, with Back just before it. Tapping a question also leaves it.
- **Tap** in a menu to choose the highlighted action, the same as a press.

### Questions and actions

Turn to an answer and press to send it. For a question that takes several answers, press each one, then choose Send. Questions that need typing, and permission approvals, open on the Mac instead.

The menu keeps the project icon, project name and thread title at the top. The arc above them names the menu, such as Actions or Models, and lights up from left to right as you move down the list. The menu offers what fits the thread:

- **Dictate** starts T3's dictation, the same as holding the knob.
- **Read messages** shows the conversation, starting with the newest message.
- **Stop** ends the agent's current turn and any tasks it delegated, the same as Stop in T3. It appears only while the agent is working.
- **Create PR** asks the thread's agent to commit, push and open one. It appears when the thread has no open pull request.
- **Comments** lists the open review comments. One leaves the list when it is resolved or your GitHub account replies, and returns if the reviewer writes back. Press to have the agent fix them all. Turn or swipe to scroll down the list, then on to a page for each comment, where a press fixes only that one. Turn left from the start of the list to go back.
- **Merge PR** merges on GitHub with the repo's default method after a confirmation that starts on Cancel. It merges only the commit that was checked, and branch protection still applies. Drafts, conflicts and blocked pull requests cannot be merged from the dial.
- **Settle** settles the thread and removes it from the dial right away. T3 opens the next card shown on the dial. Threads settled on the Mac leave just as quickly. It is hidden while the agent is working.
- **Compact** has the agent summarize the conversation to free up its context. If it is working, this waits for the current turn to end.
- **Fork** copies the conversation up to its last turn into a new thread and opens it. It is hidden while the agent is working. As in T3, the copy works in the same folder and branch.
- **Change model** picks another model, starting from the current one. It lists every provider that is on in T3, the thread's own first. The change applies from the next message. Settings such as effort are kept within a provider when the new model has them. T3 hands the conversation over when the provider changes, and does not allow that while the agent is working. Models marked old or hidden in T3 are left out.
- **Show on Mac** appears only for approvals, which need the Mac.

Pull request actions need the [GitHub CLI](https://cli.github.com) signed in on the Mac and work with github.com only. A menu closes after two minutes without input.

Create PR and Fix send a message through the T3 CLI. Answering, stopping, settling, forking, changing the model and starting a thread use T3's local WebSocket with a one-hour token that the CLI issues. The token stays in memory and is only sent to 127.0.0.1. This protocol is internal to T3 and versioned, so a T3 update can stop these actions until the helper is updated.

### Dictation

The first time you hold the knob, macOS asks to let T3 Dial control this Mac. Turn it on under System Settings, Privacy & Security, Accessibility, and dictation starts by itself. The dial waits up to two minutes. The helper needs it because T3 has no command for dictation, so it presses T3's shortcuts: ⌘⇧D to start, Return to send and Escape to discard. It presses them only in T3 Code.

Set up voice input in T3 first, and keep its default shortcut. The dictation shortcut mode must be automatic or toggle, not hold. Without dictation, Escape would stop the agent, so the helper presses it only while macOS reports that T3 is using the microphone and T3 is showing that thread. Text already in the message box is sent along with what you say.

## Install

Open T3 Code and enable its CLI. Plug the included cable into the rear USB IN socket, then run this in Terminal. It sets up both the Mac and the dial.

```sh
npx t3-dial
```

| | |
| :---: | :---: |
| <img src="docs/images/waiting-for-mac.png" width="260" alt="T3 Dial, waiting for Mac"> | <img src="docs/images/guide.png" width="260" alt="New Mac? Run npx t3-dial in Terminal"> |
| **Plugged in** | **No answer after 10 seconds** |

On a new dial, the installer finds that T3 Dial is missing and asks before it changes anything. It saves a copy of the original software in `~/.t3-dial`, which takes a few minutes, then installs the firmware. A dial that already has the firmware connects straight away, and shows this command when no Mac answers for 10 seconds.

That is the only setup. The helper starts now and at every login, restarts if it stops, and connects whenever the dial is plugged in. It remembers your dial's serial number, so it leaves other ESP32 boards alone. Run the command again if you replace the dial. If macOS asks to let T3 Dial read a folder, choose Allow so project icons can show.

| Command | What it does |
| --- | --- |
| `npx t3-dial@latest` | Updates the helper now |
| `npx t3-dial status` | Shows whether it is running and its latest log lines |
| `npx t3-dial uninstall` | Removes everything it installed |

The helper checks npm for a new version every six hours and installs it once the dial has been unused for 10 minutes. The dial pauses for a few seconds while the helper restarts. If a version needs new firmware on the dial, the helper stays on the current one until you run `npx t3-dial@latest`, which offers to update both. To turn updates off, create an empty file named `no-updates` in the folder below.

The installer does not need admin rights. It keeps the helper and its own copy of Python, about 110 MB, in `~/Library/Application Support/T3 Dial`. Without Node.js, clone this repo and run `scripts/install`.

### Run from source

Uninstall the helper or run `scripts/bridge stop` first, since only one copy can use the dial. The default paths are for the Mac beta. Use T3_CLI or T3_APP to override the CLI path or application name.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -u dial.py
```

For a temporary background job during the current macOS login, use these commands instead of running dial.py directly.

```sh
scripts/bridge start
scripts/bridge status
scripts/bridge stop
```

Use the optional flag `--serial AA:BB:CC:DD:EE:FF` with start or dial.py to follow one ESP32 across USB ports. Find its serial with `.venv/bin/python -m serial.tools.list_ports -v`. The helper reconnects automatically and the dial returns to standby after 15 seconds without a heartbeat.

Project discovery uses a read-only query against the local T3 statev2.sqlite project and thread tables. The installed CLI supplies thread summaries and links. To limit project discovery, pass `--project /absolute/path` once per project. The helper scans for changes to the thread list every four seconds, caching inactive projects for up to 90 seconds. Between scans, a read-only query checks the latest run and pending requests for each listed thread. The same query adds a new fork of a listed thread within about 100 ms, without waiting for a scan. If those tables are unavailable the helper falls back to the CLI. Settled and snoozed threads are hidden.

Each thread card shows its title and pull requests, the last prompt you sent beside a bar in the status color, and as much of the agent's latest message as fits below it, without tables. A thread that needs input fills with amber and shows its question instead, or its latest thinking if that is newer. The status curves along the bottom edge: what the agent is doing now, or a solid label when the thread needs you, failed or has a result you have not opened. Once the agent stops, it also shows how much of its context window is left.

Each card shows the project's icon. The helper checks the icon file set in T3, then the same favicon paths T3 uses, then a few other common ones. It uses a sharper version nearby when the favicon is under 64 pixels. Projects without an icon file show two letters of their name, such as TD for t3-dial.

The helper checks T3's local thread-open timestamps (`opens.openedAt`) about every 100 ms for the included threads. A new open updates the dial without telling T3 to navigate again. T3 brings itself to the front whenever it opens a thread link, so after a turn the helper asks macOS twice a second which app is in front and sends the link only once that is T3. Messages and background work alone do not change the selection. New threads must enter the thread list before the dial can follow them. This follows the most recent open recorded in the local environment, so multiple T3 windows share one selection. Discovery and selection depend on T3's internal SQLite schema.

## How the code works

The Mac decides what to show, and the dial draws it and reports input.

```text
T3 Code's SQLite database and CLI
        │ threads, status, activity
        ▼
Mac helper (dial.py) ── opens threads, sends answers and actions ──▶ T3 Code, GitHub CLI
        │ pictures, icons, menus        ▲ turns, presses, taps
        ▼           USB serial          │
ESP32-S3 (firmware.ino)
```

`dial.py` runs one loop. It finds the board, picks up thread changes, reads one input from the dial, and works out which card or menu page should be showing. If that differs from what the dial last acknowledged, it sends the change. Slow work, such as scanning projects and calling GitHub, runs on background threads so the knob stays responsive.

### Mac helper

| File | What it does |
| --- | --- |
| [dial.py](dial.py) | Entry point. Main loop, USB connection and reconnects. |
| [sessions.py](sessions.py) | Finds projects and threads, sorts them like T3's sidebar, tracks the selection and opens threads on the Mac. |
| [live_status.py](live_status.py) | Checks run status every 100 ms, between the slower scans. |
| [activity.py](activity.py) | Turns the agent's recorded steps into short lines such as “Reading” and a file name. |
| [menu.py](menu.py) | Menus, questions, comments and confirmations, and what a press does in each. |
| [dictation.py](dictation.py) | Starts, sends and discards T3's dictation. |
| [remote.py](remote.py) | Carries out actions: answers and settles through T3, handles pull requests through `gh`. |
| [screen.py](screen.py) | Draws the thread cards and still pages with Pillow, and compresses pictures for the dial. |
| [pages.py](pages.py) | Prepares the menus, questions and results that the dial animates. |
| [reader.py](reader.py) | Lays out a long message as a strip the dial can scroll. |
| [icons.py](icons.py) | Finds each project's icon. |
| [background.py](background.py) | Starts the installed helper, finds the right dial, installs updates and keeps the log small. |
| [flash.py](flash.py) | Installs the firmware on a dial that needs it. |
| [link.py](link.py) | Tracks what the dial already has and sends only what changed. |

### Firmware

| File | What it does |
| --- | --- |
| [firmware/firmware.ino](firmware/firmware.ino) | Board setup, touch and knob input, USB messages and drawing to the glass. |
| [firmware/encoder.h](firmware/encoder.h) | Turns the encoder's signals into clicks. |
| [firmware/swipe.h](firmware/swipe.h) | Turns a vertical drag into the same steps as the knob. |
| [firmware/deck.h](firmware/deck.h) | Animates the project icons and the ring marker. |
| [firmware/wheel.h](firmware/wheel.h) | Animates menu choices, the scrolling reader and the progress spinner. |

[scripts/install](scripts/install) is what `npx t3-dial` runs. It starts the helper through `T3 Dial.app`, so macOS shows that name instead of Python when it asks for a permission. [launcher/build](launcher/build) builds the app from [launcher.c](launcher/launcher.c). [launcher/icon.py](launcher/icon.py) draws the icon for the app and the firmware. Rebuild it only when needed, because users must then allow it again. [scripts/bridge](scripts/bridge) runs the source copy in the background, and [scripts/arduino](scripts/arduino) builds and uploads the firmware. Python tests are the `test_*.py` files, and native tests for the firmware headers are in [tests](tests).

### USB protocol

The USB protocol uses newline-delimited commands and binary frames. FULL carries a sequence number, payload length and CRC32. Its deflated payload is a 256-entry little-endian BGR565 palette and pairs of run length and palette index. DELTA also names the sequence number it builds on. In it, index 255 keeps the existing pixels and a zero length skips 256 at a time. The dial rejects a picture that does not cover all 480 × 480 pixels.

The dial draws the project icons and the large ring marker itself, so they follow the knob without waiting for the Mac. ICON stores one 84 × 84 icon in a slot. DECK lists the slot and marker color for each thread, the selected index, and how many clicks the Mac has seen, so clicks still in flight are not undone. Halfway to a click they already lean toward the next thread. Past either end of the list, the marker returns underneath the ring in the direction of the turn. PING replies include deck=6, the version of the drawing messages, and the longest icon frame since the last PING. The helper sends complete FRAME pictures to older firmware, without the animation. OPEN includes the displayed sequence number so a delayed press cannot open a different thread after a refresh. HOLD is the same for a knob held for half a second, and no OPEN follows it. Menus and questions only send OPEN.

Menus and questions work the same way. TEXT stores one choice as a coverage mask, and WHEEL lists the choices on the page, which are checked, and which ones a press finishes. The dial rolls them through the highlight, squeezes it while the knob is held and fills it on release. It also lights the arc across the top of a menu, which arrives fully lit, by dimming the part past the current choice. ORB shows the spinner that ends in a check mark or a cross. The dial sends only the rows that changed to the glass, and its second core draws half of them. firmware/wheel.h has no Arduino code, so it can run on the Mac. PAPER sends a message as a strip of up to 4096 rows, and READER scrolls it. The helper splits a taller message into parts. TAP includes the position of the finger. A vertical swipe sends TURN, like the knob. Turning back past a Back that comes first sends LEAVE instead, and the menu slides away without waiting for the Mac. A page with more than 24 choices is sent as a still picture.

### Knob input

The encoder uses half a quadrature cycle per detent. On this board the two signals match at a notch (00 or 11). If the controller boots between notches (01 or 10), it synchronizes at the first stop without counting a phantom turn. Both pins interrupt on each change, so contact bounce subtracts from the partial count. While scrolling, status colors update immediately. Thread positions stay fixed until two seconds after scrolling stops.

## Firmware development

You only need this to change the firmware, since `npx t3-dial` installs the finished one. The tools take about 5.5 GB, because Arduino includes compilers for every ESP32 chip. Stop the bridge first. On Apple Silicon the setup script downloads Arduino CLI, ESP32 Arduino 3.3.8 and Arduino GFX 1.6.7 into the ignored .local directory. Hardware settings follow [Elecrow's board guide](https://www.elecrow.com/wiki/2.1_Arduino_LVGL_Rotary_Guide.html).

Before first upload, identify the device and save its full original flash outside the repo. Replace the example port with the one for your board. Keep the backup private and never overwrite it with a later snapshot.

```sh
port=/dev/cu.usbmodemXXXXX
python3 -m venv .venv
.venv/bin/pip install esptool
.venv/bin/esptool -p "$port" flash-id
mkdir -p -m 700 ~/.t3-dial
backup="$HOME/.t3-dial/factory-$(date +%Y%m%d-%H%M%S).bin"
.venv/bin/esptool -p "$port" read-flash 0 ALL "$backup"
shasum -a 256 "$backup" > "$backup.sha256"
shasum -a 256 -c "$backup.sha256"
```

Build and upload after confirming the 16 MB ESP32-S3 target and backup. A build also updates `firmware/firmware.bin`, the copy that `npx t3-dial` installs.

```sh
scripts/arduino setup
scripts/arduino build
scripts/arduino upload "$port"
```

To restore the same board, stop the bridge, set the port and backup variables to the correct paths, then verify and write the entire image. This replaces everything on the device.

```sh
shasum -a 256 -c "$backup.sha256" && .venv/bin/esptool -p "$port" write-flash 0 "$backup"
```

## Verification

Run `.venv/bin/python -m unittest -v` on macOS. For a hardware check, watch the helper output for DIAL1, touch=1, and acknowledged frames. Click a different thread in T3 Code and confirm that the log shows “Following Mac” and a new frame without a return switch. Rotate one click each way and check that T3 follows. Press to open the menu, and turn counterclockwise past Back to leave it. The connection log omits titles and conversation bodies.

To check the encoder's startup between notches, both directions, contact bounce, partial turns and skipped phases without an attached board, along with the icon and menu animation, run the native tests.

```sh
mkdir -p .local
c++ -std=c++17 -Wall -Wextra tests/encoder.cpp -o .local/test_encoder
.local/test_encoder
c++ -std=c++17 -Wall -Wextra -fsanitize=address tests/deck.cpp -o .local/test_deck
.local/test_deck
c++ -std=c++17 -Wall -Wextra -Wno-unknown-pragmas -fsanitize=address tests/wheel.cpp -o .local/test_wheel
.local/test_wheel
c++ -std=c++17 -Wall -Wextra -fsanitize=address tests/swipe.cpp -o .local/test_swipe
.local/test_swipe
```

### README pictures

[docs/screens.py](docs/screens.py) draws the screens with the helper's and firmware's own code. [docs/assembly.py](docs/assembly.py) renders the enclosure from its STL files. [docs/header.py](docs/header.py) draws the picture for links to this repository, which has to be uploaded under Social preview in its GitHub settings. Run them again after changing the design.

```sh
.venv/bin/python docs/screens.py
python3 -m venv .local/render
.local/render/bin/pip install vtk pillow
.local/render/bin/python docs/assembly.py
.local/render/bin/python docs/header.py
```
