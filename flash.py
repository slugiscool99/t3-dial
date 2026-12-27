"""Put T3 Dial's firmware on a dial that needs it. The installer runs this, never the helper."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep

ESPTOOL = "esptool==5.7.0"
FLASH_BYTES = 16 * 1024 * 1024
BACKUPS = Path.home() / ".t3-dial"


class Failed(Exception):
    pass


def reply(port, seconds=5):
    """Return what a dial says about itself, or "" if the board stays silent. A busy port raises OSError."""
    from dial import connect
    with connect(port.device) as usb:
        end = monotonic() + seconds
        while monotonic() < end:
            usb.write(b"PING\n")
            line = usb.readline()
            if line.startswith(b"DIAL1 "):
                return line.decode("ascii", "replace")
    return ""


def deck(line):
    """The drawing version in a dial's reply. The first firmware did not send one."""
    match = re.search(r"\bdeck=(\d+)", line)
    return int(match[1]) if match else 0


def ask(question):
    """Ask in the terminal. Automatic updates have none, so they never flash."""
    try:
        with open("/dev/tty", "r+b", buffering=0) as terminal:
            terminal.write(f"{question} [y/N] ".encode())
            return terminal.readline().strip().lower() in (b"y", b"yes")
    except OSError:
        return False


def esptool(uv, port, *command, show=False):
    result = subprocess.run(
        [uv, "tool", "run", "--quiet", "--managed-python", "--python", "3.13", "--from", ESPTOOL,
         "esptool", "--chip", "esp32s3", "--port", port.device, *map(str, command)],
        stdin=subprocess.DEVNULL, stdout=None if show else subprocess.PIPE,
        stderr=None if show else subprocess.STDOUT, text=True, errors="replace")
    if result.returncode:
        lines = (result.stdout or "").strip().splitlines()
        raise Failed(lines[-1] if lines else "The USB connection failed.")
    return result.stdout or ""


def back_up(uv, port):
    """Save everything on the board once. A later run never replaces that copy."""
    name = "factory-" + re.sub(r"[^0-9a-z]", "", port.serial_number.lower())
    saved = BACKUPS / f"{name}.bin"
    if saved.exists():
        if saved.stat().st_size != FLASH_BYTES:
            raise Failed(f"{saved} is incomplete. Move it away and try again.")
        print("Already saved:", saved)
        return
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    part = BACKUPS / f"{name}.part"
    print("Saving the original software. This takes a few minutes…", flush=True)
    esptool(uv, port, "read-flash", 0, FLASH_BYTES, part, show=True)
    data = part.read_bytes()
    if len(data) != FLASH_BYTES:
        raise Failed("The original software was not fully saved.")
    part.chmod(0o600)
    (BACKUPS / f"{name}.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  {saved}\n")
    part.rename(saved)
    print("Saved:", saved)


def install(uv, port, image, original):
    """Write the firmware and wait for the dial to answer. Return its serial number."""
    from serial.tools.list_ports import comports
    found = esptool(uv, port, "flash-id")
    if not re.search(r"flash size: 16MB", found) or not re.search(r"PSRAM 8MB", found):
        raise Failed("This board is not a CrowPanel 2.1-inch dial. Nothing was changed.")
    if original:
        back_up(uv, port)
    print("Installing T3 Dial on the dial. Keep it plugged in…", flush=True)
    esptool(uv, port, "write-flash", "0x0", image, show=True)
    end = monotonic() + 30
    while monotonic() < end:
        for candidate in comports():
            if candidate.serial_number == port.serial_number:
                try:
                    if reply(candidate, 2):
                        return candidate.serial_number
                except OSError:
                    pass  # It is still restarting.
        sleep(.5)
    raise Failed("The dial did not start. Unplug it, plug it in and run this again.")


def pair(uv, image, needed):
    """Return the serial number of the user's dial, or None. Offer to flash one that needs it.

    Other ESP32 boards share its USB ID. Only a yes in the terminal changes a silent one.
    """
    from serial.tools.list_ports import comports
    silent = []
    busy = False
    for port in comports():
        if (port.vid, port.pid) != (0x303A, 0x1001):
            continue
        try:
            line = reply(port)
        except OSError:
            busy = True
            continue
        if not line:
            silent.append(port)
            continue
        if deck(line) < needed:
            print("Your dial has older firmware.")
            if ask("Update it now?"):
                return install(uv, port, image, original=False)
            print("Skipped. The dial works, but without its animations.")
        return port.serial_number
    if busy:
        print("Another program is using a USB board. Close it and run this again.")
    if len(silent) > 1:
        print("Found several USB boards without T3 Dial. Leave only your dial plugged in and run this again.")
    elif silent:
        print("Found a board that does not have T3 Dial on it yet.")
        print("If this is a new CrowPanel dial, T3 Dial can replace its software.")
        print(f"A copy of the original is kept in {BACKUPS}.")
        if ask("Install T3 Dial on it?"):
            return install(uv, silent[0], image, original=True)
        print("Nothing was changed on the board.")
    return None
