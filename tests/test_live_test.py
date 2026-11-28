"""Tests for the live-test script's window splitting.

The script writes to the inverter, so the one piece of arithmetic in it that
has to be exactly right is the split: a window divided into pieces has to
cover exactly the same minutes as the window it came from.  A piece that
overlapped its neighbour, or dropped the tail, would change what the
inverter does - which is the one thing the test must not do.

The script is not part of the integration, so it is loaded from its file
rather than as a module of the package.
"""

import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

_spec = importlib.util.spec_from_file_location(
    "live_test_tool", os.path.join(ROOT, "tools", "live_test.py"))
live_test = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(live_test)


def window(start_hour, start_minute, end_hour, end_minute, mode="SelfUse"):
    return {
        "startHour": start_hour,
        "startMinute": start_minute,
        "endHour": end_hour,
        "endMinute": end_minute,
        "workMode": mode,
        "enable": 1,
        "extraParam": {"fdPwr": 100, "fdSoc": 20},
    }


def minutes(group):
    return (group["startHour"] * 60 + group["startMinute"],
            group["endHour"] * 60 + group["endMinute"])


class SplitWindowTest(unittest.TestCase):
    """Splitting a window without changing what it covers."""

    def setUp(self):
        self.groups = [
            window(2, 0, 5, 0, "ForceCharge"),
            window(12, 0, 13, 0, "ForceCharge"),
            window(0, 0, 23, 59, "SelfUse"),
        ]

    def test_the_pieces_cover_the_whole_window(self):
        """Every minute of the original window is in exactly one piece."""
        for parts in (2, 3, 7, 16, 45):
            with self.subTest(parts=parts):
                out = live_test.split_window(self.groups, 2, parts)
                pieces = [minutes(group) for group in out[2:]]
                self.assertEqual(len(pieces), parts)
                covered = sum(end - start + 1 for start, end in pieces)
                self.assertEqual(covered, 1440)
                self.assertEqual(pieces[0][0], 0)
                self.assertEqual(pieces[-1][1], 1439)

    def test_the_pieces_do_not_gap(self):
        """One piece ends the minute before the next one starts."""
        for parts in (3, 7, 16):
            with self.subTest(parts=parts):
                out = live_test.split_window(self.groups, 2, parts)
                pieces = [minutes(group) for group in out[2:]]
                for index in range(len(pieces) - 1):
                    self.assertEqual(pieces[index][1] + 1, pieces[index + 1][0])

    def test_the_other_windows_are_left_alone(self):
        """Only the window being split changes."""
        out = live_test.split_window(self.groups, 2, 4)
        self.assertEqual(out[0], self.groups[0])
        self.assertEqual(out[1], self.groups[1])
        self.assertEqual(len(out), 2 + 4)

    def test_each_piece_keeps_the_window_its_own_mode(self):
        """A piece is the same thing as the window it came from."""
        out = live_test.split_window(self.groups, 2, 4)
        for group in out[2:]:
            self.assertEqual(group["workMode"], "SelfUse")
            self.assertEqual(group["extraParam"], self.groups[2]["extraParam"])


if __name__ == "__main__":
    unittest.main()
