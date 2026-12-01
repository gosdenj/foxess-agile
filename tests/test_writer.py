"""Tests for the writer: a plan in, a schedule on the inverter.

The FoxESS Mode Scheduler takes a list of time windows and replaces the whole
schedule with them, so what goes out has to be right the first time.  These
tests cover the two halves of that: turning a plan into the fewest windows
that express it, and catching the windows the device would refuse.
"""

import json
import os
import signal
import sys
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

writer = load_module("writer")
foxess_api = load_module("foxess_api")

TZ = ZoneInfo("Europe/London")

#: The settings the schedule is written with: a 30 % reserve, a 95 % ceiling
#: and a 5 kW inverter.
SETTINGS = {"reserve_soc": 30, "max_soc": 95, "inverter_kw": 5.0,
            "array_kwp": 5.53}


def plan_slot(index, hour, minute, mode, kw=0.0, fd_soc=95, gain_p=0.0):
    """One slot of a plan, as the planner would hand it over."""
    start = datetime(2026, 1, 5, hour, minute, tzinfo=TZ)
    return {"index": index, "start": start,
            "end": start + timedelta(minutes=30),
            "mode": mode, "kw": kw,
            "import_limit_w": 5000, "export_limit_w": 5000,
            "fd_soc": fd_soc, "gain_p": gain_p}


def group(start_hour, start_minute, end_hour, end_minute, fd_soc=95,
          reserve=30, fd_pwr=2500):
    """One window of a schedule, in the shape the device is given."""
    return {
        "startHour": start_hour, "startMinute": start_minute,
        "endHour": end_hour, "endMinute": end_minute,
        "workMode": "ForceCharge", "enable": 1,
        "extraParam": {"fdPwr": fd_pwr, "fdSoc": fd_soc, "maxSoc": 95,
                       "minSocOnGrid": reserve, "importLimit": 5000,
                       "exportLimit": 5000, "pvLimit": 5530,
                       "reactivePower": 0, "secondWorkMode": "SelfUse"},
    }


class GroupsFromPlanTest(unittest.TestCase):
    """Turning a plan into windows."""

    def test_two_adjacent_slots_with_the_same_mode_become_one_window(self):
        """Two half hours that do the same thing are one window.

        The window runs from 10:00 to 10:59: the device's end is the last
        minute of the last half hour, not the first minute of the next.
        """
        groups = writer.groups_from_plan(
            [plan_slot(0, 10, 0, "charge", 2.5),
             plan_slot(1, 10, 30, "charge", 2.5)], SETTINGS, 8)
        self.assertEqual(len(groups), 1)
        window = groups[0]
        self.assertEqual(window["startHour"], 10)
        self.assertEqual(window["startMinute"], 0)
        self.assertEqual(window["endHour"], 10)
        self.assertEqual(window["endMinute"], 59)
        self.assertEqual(window["workMode"], "ForceCharge")
        self.assertEqual(window["enable"], 1)

    def test_a_budget_of_one_folds_the_plan_down_to_one_window(self):
        """More windows than the inverter will take: the least valuable goes.

        The charge window gains 1p and the discharge window gains 5p, so the
        charge window is folded into a plain hold first.  The two windows then
        merge into one, because they are the same thing and they touch.

        Both slots are inside one hour on purpose: the writer joins two
        windows only when the first ends a minute before the second starts,
        and the end of an hour (10:59) is not a minute before 11:00.
        """
        groups = writer.groups_from_plan(
            [plan_slot(0, 10, 0, "charge", 2.5, gain_p=1.0),
             plan_slot(1, 10, 30, "discharge", 5.0, gain_p=5.0)], SETTINGS, 1)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["workMode"], "SelfUse")
        self.assertEqual(groups[0]["startHour"], 10)
        self.assertEqual(groups[0]["endMinute"], 59)

    def test_no_budget_folds_nothing_away(self):
        """As many windows as it will take: nothing is given up.

        The device says how many windows it will take - 96 on this one - so
        a plan is never short of room, and folding a window away would throw
        away money the inverter had space for.
        """
        slots = [plan_slot(index, 10 + index, 0, "charge", 2.5)
                 for index in range(6)]
        groups = writer.groups_from_plan(slots, SETTINGS, 0)
        self.assertEqual(len(groups), 6)
        self.assertTrue(all(group["workMode"] == "ForceCharge"
                            for group in groups))

    def test_the_groups_reserve_is_the_configured_reserve(self):
        """``minSocOnGrid`` is the reserve, in every window.

        This is how the outage floor is enforced on the inverter, so it has
        to be the configured reserve and not a default.
        """
        for reserve in (30, 25):
            with self.subTest(reserve=reserve):
                settings = dict(SETTINGS, reserve_soc=reserve)
                groups = writer.groups_from_plan(
                    [plan_slot(0, 10, 0, "charge", 2.5)], settings, 8)
                self.assertEqual(groups[0]["extraParam"]["minSocOnGrid"],
                                 reserve)
                self.assertEqual(groups[0]["extraParam"]["maxSoc"],
                                 SETTINGS["max_soc"])

    def test_the_writer_folds_a_plan_whose_windows_straddle_an_hour(self):
        """Windows in different hours still fold down.

        The writer joins two windows when the first ends a minute before the
        second starts, and a window that ends at 10:29 *is* a minute before
        11:00 - the comparison has to be made in minutes, not in the hour and
        minute fields.  When the comparison was made field by field, a plan
        whose windows sat in different hours could never be folded down and
        the writer looped for ever instead of giving up.

        The alarm below stops the loop so the test cannot hang.
        """
        if not hasattr(signal, "SIGALRM"):
            self.skipTest("SIGALRM is not available on this platform")

        def stop(signum, frame):
            raise TimeoutError("the writer did not stop folding")

        signal.signal(signal.SIGALRM, stop)
        signal.alarm(2)
        try:
            groups = writer.groups_from_plan(
                [plan_slot(0, 10, 0, "charge", 2.5, gain_p=1.0),
                 plan_slot(1, 11, 0, "discharge", 5.0, gain_p=5.0)],
                SETTINGS, 1)
        finally:
            signal.alarm(0)
        self.assertEqual(len(groups), 1)

    def test_windows_are_joined_across_an_hour_boundary(self):
        """Two windows that touch are one window, even over the hour.

        A window ending at 09:29 is followed by one starting at 09:30, and
        one ending at 10:29 by one starting at 10:30.  The minute field goes
        from 59 to 0 at the hour, which is where a field-by-field comparison
        would go wrong.
        """
        groups = writer.groups_from_plan(
            [plan_slot(0, 9, 30, "charge", 2.5),
             plan_slot(1, 10, 0, "charge", 2.5)], SETTINGS, 8)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["startHour"], 9)
        self.assertEqual(groups[0]["startMinute"], 30)
        self.assertEqual(groups[0]["endHour"], 10)
        self.assertEqual(groups[0]["endMinute"], 29)


class ValidateTest(unittest.TestCase):
    """The problems that would make the inverter refuse the schedule."""

    def test_validate_reports_nothing_for_a_well_formed_schedule(self):
        """A schedule the device will accept has no problems."""
        groups = writer.groups_from_plan(
            [plan_slot(0, 10, 0, "charge", 2.5),
             plan_slot(1, 10, 30, "hold")], SETTINGS, 8)
        self.assertEqual(writer.validate(groups), [])

    def test_validate_reports_a_target_below_the_inverters_floor(self):
        """A charge target under 10 % is refused by the device."""
        problems = writer.validate([group(10, 0, 11, 0, fd_soc=5)])
        self.assertTrue(problems)
        self.assertTrue(any("5%" in problem and "10%" in problem
                            for problem in problems), problems)

    def test_validate_reports_a_reserve_above_the_target(self):
        """The reserve cannot be above the state of charge being aimed at."""
        problems = writer.validate([group(10, 0, 11, 0, fd_soc=40,
                                           reserve=50)])
        self.assertTrue(problems)
        self.assertTrue(any("reserve 50%" in problem
                            and "target 40%" in problem
                            for problem in problems), problems)

    def test_validate_reports_two_windows_that_overlap(self):
        """Two windows on top of each other are refused."""
        problems = writer.validate([group(10, 0, 11, 0),
                                    group(10, 30, 11, 30)])
        self.assertTrue(problems)
        self.assertTrue(any("overlaps" in problem for problem in problems),
                        problems)

    def test_validate_reports_a_window_that_ends_before_it_starts(self):
        """A window that runs backwards is refused."""
        problems = writer.validate([group(11, 0, 10, 0)])
        self.assertTrue(problems)
        self.assertTrue(any("ends before it starts" in problem
                            for problem in problems), problems)


class WriteTest(unittest.TestCase):
    """Writing to the inverter, and proving it took."""

    def test_a_write_that_takes_is_verified(self):
        """The schedule that comes back is the one that was sent."""
        device = FakeDevice()
        report = writer.write(device, [group(10, 0, 11, 0)])
        self.assertTrue(report["verified"])
        self.assertEqual(report["written"], 1)
        self.assertEqual(len(device.groups), 1)

    def test_a_refused_write_is_an_error(self):
        """A schedule the inverter will not take is not a schedule."""
        device = FakeDevice(refuse=True)
        with self.assertRaises(writer.WriteError) as caught:
            writer.write(device, [group(10, 0, 11, 0)])
        self.assertIn("refused", str(caught.exception))

    def test_a_write_that_did_not_take_is_an_error(self):
        """A write that answers 'yes' but changes nothing is caught.

        The device accepts the schedule and then holds something else. The
        integration has to say so rather than believe the reply.
        """
        device = FakeDevice()
        device.answer_with = [group(10, 0, 11, 0, fd_soc=40)]
        with self.assertRaises(writer.WriteError) as caught:
            writer.write(device, [group(10, 0, 11, 0, fd_soc=95)])
        self.assertIn("not the one that was sent", str(caught.exception))

    def test_a_placeholder_group_does_not_count_as_a_failure(self):
        """The device drops its own placeholder groups, and that is fine.

        The placeholders are the groups the inverter pre-allocates. They are
        dropped on the way in, so comparing what was handed in with what came
        back would report a failure that had not happened.
        """
        device = FakeDevice()
        groups = [group(10, 0, 11, 0)]
        groups.append({"startHour": 0, "startMinute": 0, "endHour": 0,
                       "endMinute": 0, "workMode": "Invalid", "enable": 0,
                       "extraParam": {}})
        report = writer.write(device, groups)
        self.assertTrue(report["verified"])

    def test_overlapping_windows_are_refused_for_a_plan(self):
        """A plan says what the inverter does at every moment.

        Two windows that overlap and say different things are a
        contradiction, so the plan is refused rather than written.
        """
        device = FakeDevice()
        overlapping = [group(0, 0, 23, 59), group(10, 0, 11, 0)]
        with self.assertRaises(writer.WriteError) as caught:
            writer.write(device, overlapping)
        self.assertIn("overlaps", str(caught.exception))

    def test_overlapping_windows_are_allowed_for_a_restore(self):
        """A restore puts back what was there, overlapping or not.

        FoxESS's own app writes a full-day SelfUse group over the narrower
        ones, and that is what the inverter is running. A restore that
        refused them would not be a restore.
        """
        device = FakeDevice()
        overlapping = [group(0, 0, 23, 59), group(10, 0, 11, 0)]
        report = writer.write(device, overlapping, allow_overlaps=True)
        self.assertTrue(report["verified"])
        self.assertEqual(len(device.groups), 2)


class FakeDevice:
    """An inverter that remembers what it was told."""

    def __init__(self, refuse: bool = False) -> None:
        self.refuse = refuse
        self.groups: list[dict] = []
        self.answer_with: list[dict] | None = None
        self.written: list[dict] | None = None

    def scheduler_set(self, groups: list[dict]) -> None:
        """Take the schedule, or refuse it."""
        if self.refuse:
            raise foxess_api.FoxESSError(40257, "the schedule was refused", "")
        self.written = groups
        self.groups = foxess_api.normalise_groups(groups)

    def scheduler_get(self) -> dict:
        """What is on the inverter now."""
        return {"groups": self.answer_with if self.answer_with is not None
                else self.groups,
                "properties": {}, "maxGroupCount": 96}


class ReadBackTest(unittest.TestCase):
    """Proving that the write took.

    The device may answer with its parameters nested under ``extraParam``,
    with them as a JSON string, or with them inlined at the top of the
    group.  All three are the same schedule, and all three have to be
    recognised as what was sent - otherwise a write that took is reported
    as a write that did not.
    """

    def test_a_json_string_of_parameters_is_read_back_correctly(self):
        """Some firmware answers with the parameters as a string."""
        device = FakeDevice()
        written = [group(2, 0, 4, 59)]
        device.written = written
        device.groups = []
        device.answer_with = [
            {"startHour": 2, "startMinute": 0, "endHour": 4, "endMinute": 59,
             "workMode": "ForceCharge", "enable": 1,
             "extraParam": json.dumps(written[0]["extraParam"])},
        ]
        report = writer.write(device, written)
        self.assertTrue(report["verified"])

    def test_parameters_inlined_at_the_top_are_read_back_correctly(self):
        """Some firmware inlines them instead of nesting them."""
        device = FakeDevice()
        written = [group(2, 0, 4, 59)]
        device.written = written
        device.groups = []
        inlined = {"startHour": 2, "startMinute": 0, "endHour": 4,
                   "endMinute": 59, "workMode": "ForceCharge", "enable": 1}
        inlined.update(written[0]["extraParam"])
        device.answer_with = [inlined]
        report = writer.write(device, written)
        self.assertTrue(report["verified"])

    def test_the_devices_own_placeholder_windows_are_not_a_mistake(self):
        """The inverter keeps placeholder windows of its own.

        They are not part of the schedule that was sent, and they are not
        part of the schedule that is there.
        """
        device = FakeDevice()
        written = [group(2, 0, 4, 59)]
        device.written = written
        device.groups = []
        device.answer_with = [
            {"startHour": 0, "startMinute": 0, "endHour": 0, "endMinute": 0,
             "workMode": "Invalid", "enable": 0},
            written[0],
        ]
        report = writer.write(device, written)
        self.assertTrue(report["verified"])


class ReserveTest(unittest.TestCase):
    """The reserve is not negotiable."""

    def test_the_reserve_is_never_written_below_the_setting(self):
        """The device's declared range may raise the reserve, not lower it."""
        settings = {"reserve_soc": 30, "max_soc": 95, "inverter_kw": 5.0,
                    "array_kwp": 5.53,
                    "properties": {"minsocongrid": {"range": {"min": 10,
                                                               "max": 20}}}}
        slots = [plan_slot(0, 2, 0, "charge", kw=5.0, fd_soc=95)]
        groups = writer.groups_from_plan(slots, settings)
        self.assertEqual(groups[0]["extraParam"]["minSocOnGrid"], 30)


if __name__ == "__main__":
    unittest.main()
