"""Run the installed helper, which starts at login and needs no terminal."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from threading import Thread
from time import monotonic, sleep, time
import traceback

APP = Path(__file__).resolve().parent
HOME = APP.parent
SAVED = HOME / "serial"
CHECKED = HOME / "checked"
LOG_BYTES = 1_000_000
REGISTRY = "https://registry.npmjs.org/t3-dial/"
CHECK_SECONDS = 6 * 3600
QUIET_SECONDS = 600  # Leave the dial alone for this long after it is used.


class Log:
    """Append to a file that starts over when it gets large."""
    def __init__(self, path, limit=LOG_BYTES):
        self.file = open(path, "a", encoding="utf-8", buffering=1)
        self.limit = limit
        self.used = monotonic() - QUIET_SECONDS

    def write(self, text):
        if text.startswith(("Turn ", "Menu ")):
            self.used = monotonic()
        if self.file.tell() > self.limit:
            self.file.truncate(0)
        return self.file.write(text)

    def flush(self):
        self.file.flush()


def find_app(folder="/Applications"):
    """T3 Code's name depends on its release channel."""
    names = sorted(p.stem for p in Path(folder).glob("T3 Code*.app"))
    return "T3 Code (Beta)" if "T3 Code (Beta)" in names or not names else names[0]


def pair(seconds=5):
    """Return the serial number of the board that answers as a dial, or None.

    Other ESP32 boards share its USB ID. Saving the serial keeps the helper off them.
    """
    from serial.tools.list_ports import comports
    from dial import connect
    for port in comports():
        if (port.vid, port.pid) != (0x303A, 0x1001):
            continue
        try:
            with connect(port.device) as usb:
                end = monotonic() + seconds
                while monotonic() < end:
                    usb.write(b"PING\n")
                    if usb.readline().startswith(b"DIAL1 "):
                        return port.serial_number
        except OSError:
            continue
    return None


def version(text):
    return tuple(map(int, text.split("."))) if re.fullmatch(r"\d+\.\d+\.\d+", text) else ()


def fetch(url):
    return subprocess.run(["/usr/bin/curl", "-fsSL", "--max-time", "60", url],
                          check=True, capture_output=True).stdout


def update(log):
    """Start the installer from a newer release, if there is one. It replaces this process."""
    if (HOME / "no-updates").exists() or CHECKED.exists() and time() - CHECKED.stat().st_mtime < CHECK_SECONDS:
        return
    CHECKED.touch()
    package = json.loads(fetch(REGISTRY + "latest"))
    installed = json.loads((APP / "package.json").read_text())
    if version(package["version"]) <= version(installed["version"]):
        return
    url, (kind, expected) = package["dist"]["tarball"], package["dist"]["integrity"].split("-", 1)
    data = fetch(url) if url.startswith(REGISTRY) else b""
    if kind != "sha512" or base64.b64encode(hashlib.sha512(data).digest()).decode() != expected:
        raise ValueError("The download is damaged")
    folder = HOME / "update"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    (folder / "package.tgz").write_bytes(data)
    with tarfile.open(folder / "package.tgz") as archive:
        archive.extractall(folder, filter="data")
    # npm cannot update the dial itself, so a release for other firmware waits for the user.
    if json.loads((folder / "package/package.json").read_text())["firmware"] != installed["firmware"]:
        print("Version", package["version"], "needs new firmware on the dial")
        return
    print("Updating to", package["version"])
    with open(HOME / "update.log", "w") as output:
        # Its own session, so it survives when launchd stops this helper.
        subprocess.Popen(["/bin/sh", str(folder / "package/scripts/install")], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                         env={**os.environ, "T3_DIAL_HOME": str(HOME), "T3_DIAL_LABEL": Path(log).stem})


def try_update(log):
    try:
        update(log)
    except (OSError, subprocess.SubprocessError, tarfile.TarError, ValueError, KeyError) as exc:
        print("Update failed:", type(exc).__name__)


def keep_updated(log, output):
    while True:
        sleep(60)
        if monotonic() - output.used >= QUIET_SECONDS:
            try_update(log)


def main():
    if sys.argv[1:] == ["pair"]:
        serial = pair()
        if serial:
            SAVED.write_text(serial)
        sys.exit(not serial)
    path = sys.argv[1]
    sys.stdout = sys.stderr = log = Log(path)
    Thread(target=keep_updated, args=(path, log), daemon=True).start()
    os.environ.setdefault("T3_APP", find_app())
    sys.argv[1:] = ["--serial", SAVED.read_text().strip()] if SAVED.is_file() else []
    try:
        import dial
        dial.main()
    except Exception:
        # launchd starts the helper again. A newer release may be the way out of a crash.
        traceback.print_exc()
        try_update(path)
        sys.exit(1)


if __name__ == "__main__":
    main()
