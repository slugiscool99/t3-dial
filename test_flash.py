import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import flash

BOARD = "Embedded PSRAM 8MB (AP_3v3)\nDetected flash size: 16MB\n"
NEW = "DIAL1 0 touch=1 deck=6\n"


def port(name, pid=0x1001):
    return MagicMock(device=name, vid=0x303A, pid=pid, serial_number="AA:" + name.upper())


class FlashTests(unittest.TestCase):
    def pair(self, replies, answer=False, board=BOARD, saved=None, size=flash.FLASH_BYTES):
        """Run the installer's dial check. Return its result, the esptool commands and the saved files."""
        self.replies = {name: list(lines) for name, lines in replies.items()}

        def reply(item, seconds=5):
            lines = self.replies[item.device]
            line = lines.pop(0) if len(lines) > 1 else lines[0]
            if line is None:
                raise OSError("busy")
            return line

        def esptool(uv, item, *command, show=False):
            commands.append(command[0])
            if command[0] == "read-flash":
                Path(command[3]).write_bytes(b"\1" * size)
            return board
        commands = []
        self.output = io.StringIO()
        with (tempfile.TemporaryDirectory() as folder,
              patch("serial.tools.list_ports.comports", return_value=[port("other", 2), *map(port, replies)]),
              patch.multiple(flash, BACKUPS=Path(folder), reply=reply, esptool=esptool, sleep=lambda _: None),
              patch.object(flash, "ask", return_value=answer) as self.ask, contextlib.redirect_stdout(self.output)):
            if saved:
                (Path(folder) / "factory-aadial.bin").write_bytes(saved)
            try:
                result = flash.pair("uv", "image", 6)
            except flash.Failed as exc:
                result = exc
            files = {p.name: p.read_bytes() for p in Path(folder).iterdir()}
        return result, commands, files

    def test_a_ready_dial_is_left_alone(self):
        result, commands, files = self.pair({"busy": [None], "board": [""], "dial": [NEW]}, answer=True)
        self.assertEqual((result, commands, files), ("AA:DIAL", [], {}))
        self.ask.assert_not_called()

    def test_a_new_dial_is_saved_then_flashed(self):
        result, commands, files = self.pair({"dial": ["", None, NEW]}, answer=True)
        self.assertEqual(result, "AA:DIAL")
        self.assertEqual(commands, ["flash-id", "read-flash", "write-flash"])
        self.assertEqual(set(files), {"factory-aadial.bin", "factory-aadial.sha256"})

    def test_the_first_copy_is_never_replaced(self):
        original = b"\2" * flash.FLASH_BYTES
        _, commands, files = self.pair({"dial": ["", NEW]}, answer=True, saved=original)
        self.assertEqual(commands, ["flash-id", "write-flash"])
        self.assertEqual(files, {"factory-aadial.bin": original})

    def test_nothing_is_written_without_a_yes_the_right_board_and_a_full_copy(self):
        for options in ({"answer": False}, {"answer": True, "board": "Detected flash size: 8MB"},
                        {"answer": True, "size": 100}, {"answer": True, "saved": b"short"}):
            result, commands, _ = self.pair({"dial": [""]}, **options)
            self.assertNotIn("write-flash", commands)
            self.assertNotEqual(result, "AA:DIAL")

    def test_several_or_busy_boards_are_not_offered(self):
        for replies in ({"one": [""], "two": [""]}, {"one": [None]}, {}):
            self.assertEqual(self.pair(replies, answer=True)[:2], (None, []))
            self.ask.assert_not_called()

    def test_older_firmware_updates_without_a_copy(self):
        old = "DIAL1 0 touch=1\n"
        self.assertEqual(self.pair({"dial": [old, NEW]}, answer=True)[:2], ("AA:DIAL", ["flash-id", "write-flash"]))
        self.assertEqual(self.pair({"dial": [old]})[:2], ("AA:DIAL", []))
        self.assertEqual(self.pair({"dial": ["DIAL1 0 deck=7\n"]}, answer=True)[:2], ("AA:DIAL", []))


if __name__ == "__main__":
    unittest.main()
