import base64
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import background


class BackgroundTests(unittest.TestCase):
    def test_log_stays_small(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "log"
            log = background.Log(path, 100)
            for i in range(50):
                log.write(f"Line {i}\n")
            log.file.close()
            self.assertLess(path.stat().st_size, 120)
            self.assertTrue(path.read_text().endswith("Line 49\n"))

    def test_app_name_follows_the_installed_channel(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(background.find_app(folder), "T3 Code (Beta)")
            (Path(folder) / "T3 Code.app").mkdir()
            self.assertEqual(background.find_app(folder), "T3 Code")
            (Path(folder) / "T3 Code (Beta).app").mkdir()
            self.assertEqual(background.find_app(folder), "T3 Code (Beta)")

    def test_firmware_version_is_the_same_everywhere(self):
        needed = json.loads(Path("package.json").read_text())["firmware"]
        for path in ("dial.py", "firmware/firmware.ino"):
            self.assertEqual({int(n) for n in re.findall(r"deck=(\d+)", Path(path).read_text())}, {needed}, path)

    def test_packaged_firmware_is_built_from_this_source(self):
        sources = sorted([*Path("firmware").glob("*.ino"), *Path("firmware").glob("*.h")])
        digest = hashlib.sha256(b"".join(p.read_bytes() for p in sources)).hexdigest()
        self.assertEqual(Path("firmware/source.sha256").read_text().strip(), digest, "Run scripts/arduino build")
        image = Path("firmware/firmware.bin").read_bytes()
        needed = json.loads(Path("package.json").read_text())["firmware"]
        self.assertIn(b"deck=%d" % needed, image)
        self.assertNotIn(b"/Users/", image)
        self.assertEqual((image[0], image[0x8000:0x8002], image[0x10000]), (0xE9, b"\xaaP", 0xE9))

    def check(self, version="1.10.0", firmware=5, damaged=False):
        """Check twice for updates. Return how many installs and downloads that caused."""
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as archive:
            body = json.dumps({"firmware": firmware}).encode()
            info = tarfile.TarInfo("package/package.json")
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
        digest = base64.b64encode(hashlib.sha512(packed.getvalue()).digest()).decode()
        package = {"version": version, "dist": {"tarball": background.REGISTRY + "-/x.tgz",
                                                "integrity": "sha512-" + ("wrong" if damaged else digest)}}
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "package.json").write_text('{"version": "1.9.0", "firmware": 5}')
            fetch = MagicMock(side_effect=[json.dumps(package), packed.getvalue()])
            with (patch.multiple(background, HOME=home, APP=home, CHECKED=home / "checked", fetch=fetch),
                  patch("subprocess.Popen") as start, patch("builtins.print")):
                background.try_update("/logs/local.t3-dial.log")
                background.try_update("/logs/local.t3-dial.log")
            return start.call_count, fetch.call_count

    def test_only_a_sound_later_release_for_this_firmware_installs(self):
        self.assertEqual(self.check(), (1, 2))
        self.assertEqual(self.check(firmware=6), (0, 2))
        self.assertEqual(self.check(damaged=True), (0, 2))
        for old in ("1.9.0", "1.8.12", "2.0.0-beta"):
            self.assertEqual(self.check(old), (0, 1))


if __name__ == "__main__":
    unittest.main()
