"""Tests for the learning loop: what the model is taught, and from what.

The planner needs the house's own consumption.  The inverter's hourly
register says how much the house used in each hour of the day; the meter's
import readings say what came off the grid, and when the battery is
charging from the grid that is mostly the battery and not the house.  These
tests pin down which of the two the model is taught from, because getting it
wrong is not a small mistake - it puts the house's power in the wrong
hours, and the plan that follows cannot serve the house at all.

The coordinator needs Home Assistant, so the stub in ``tests/ha_stub`` stands
in for it.
"""

import asyncio
import os
import sys
import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

sys.path.insert(0, os.path.join(HERE, "ha_stub"))
sys.path.insert(0, ROOT)

from tests._support import load_module  # noqa: E402

coordinator_module = load_module("coordinator")
learning = load_module("learning")

TZ = ZoneInfo("Europe/London")
LOADS_VARIABLE = "loads"
PV_TOTAL_VARIABLE = "PVEnergyTotal"

#: The hour the test's house uses most of its power in.
BUSY_HOUR = 19


class FakeConfigEntries:
    """The part of Home Assistant's config entry manager the coordinator uses."""

    def __init__(self):
        self.updates = []

    def async_update_entry(self, entry, *, data=None, **kwargs):
        """Change the entry, as Home Assistant does."""
        if data is not None:
            entry.data = dict(data)
        self.updates.append(dict(data or {}))
        return True


class FakeHass:
    """Just enough Home Assistant for the coordinator."""

    def __init__(self):
        self.data = {}
        self.config_entries = FakeConfigEntries()

    async def async_add_executor_job(self, target, *args):
        """Run the blocking work, as the real thing does."""
        return target(*args)


class FakeEntry:
    """A config entry with no secrets in it."""

    def __init__(self, data=None):
        self.data = dict(data or {})


class FakeOctopus:
    """An Octopus client that refuses to be used.

    The meter's import readings are not the house's consumption, so the
    learning loop must not ask for them.
    """

    def __init__(self):
        self.tz = TZ
        self.calls = []

    def consumption(self, *args, **kwargs):
        """Refuse: the meter is not the house."""
        self.calls.append((args, kwargs))
        raise AssertionError(
            "the learning loop asked the meter for the house's consumption")


class FakeFoxess:
    """An inverter that has an hourly register and a daily one."""

    def __init__(self, hours=None, daily=None):
        self.hours = hours if hours is not None else {}
        #: The daily register, a value for each day of the month.  A day with
        #: nothing in it is zero, which is what the device reports for a
        #: day it has no figures for.
        self.daily = list(daily or [])
        self.calls = []

    def hourly_report(self, day, variables):
        """The day's hourly report."""
        self.calls.append(("hourly_report", day, tuple(variables)))
        return {LOADS_VARIABLE: dict(self.hours),
                PV_TOTAL_VARIABLE: {hour: 0.1 for hour in range(24)}}

    def daily_report(self, when, variables):
        """The month's daily report."""
        self.calls.append(("daily_report", when, tuple(variables)))
        days = {}
        for day in range(1, when.day + 1):
            if day <= len(self.daily):
                days[day] = self.daily[day - 1]
        return {LOADS_VARIABLE: days}


def _hours():
    """A day of the test house's own use, by hour."""
    return {hour: (1.4 if hour == BUSY_HOUR else 0.4) for hour in range(24)}


def _register(values):
    """The daily register, one value for each day of the month."""
    return list(values) + [0.0] * 31


def _yesterday():
    """The day the coordinator teaches the model about."""
    return datetime.now(TZ).date() - timedelta(days=1)


def _month_key():
    """The calendar month that day falls in.

    The fake inverter answers with the register for whatever month it is
    asked about, and the coordinator keys the level by that month.  A month
    written into a test is therefore right only until the calendar moves
    on, which is how three of these came to fail on 1 December.
    """
    return _yesterday().strftime("%m")


def _month_start():
    """Midnight on the first of the month the model has a level for.

    A whole day from here stays inside that month, so the forecast is
    measured against the level the model actually has.
    """
    yesterday = _yesterday()
    return datetime(yesterday.year, yesterday.month, 1, 0, 0, tzinfo=TZ)


def _coordinator(hours=None, daily=None):
    """A coordinator wired to the fakes above."""
    entry = FakeEntry({"foxess_api_key": "key", "device_sn": "sn"})
    coordinator = coordinator_module.FoxESSAgileCoordinator(FakeHass(), entry)
    coordinator.octopus = FakeOctopus()
    coordinator.foxess = FakeFoxess(hours, daily)
    return coordinator


class LearningSourceTest(unittest.TestCase):
    """Where the model is taught from."""

    def test_the_model_is_taught_the_house_and_not_the_grid(self):
        """The inverter's hourly register is the source.

        The meter's import readings are a picture of the inverter's own
        charging schedule, not of the house, so they are not asked for.
        """
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        asyncio.run(coordinator._async_learn_from_readings())

        self.assertEqual(coordinator.octopus.calls, [])
        # The busiest half hour of the test house.
        busy = learning.clock_slot(
            datetime(2026, 11, 27, BUSY_HOUR, 0, tzinfo=TZ), TZ)
        self.assertAlmostEqual(coordinator.model["load"][busy], 0.7, places=3)
        # And an ordinary one.
        quiet = learning.clock_slot(
            datetime(2026, 11, 27, 12, 0, tzinfo=TZ), TZ)
        self.assertAlmostEqual(coordinator.model["load"][quiet], 0.2, places=3)

    def test_the_day_is_asked_for_once(self):
        """The device does not like being asked twice.

        Yesterday's own report is asked for once, and it carries both the
        house's use and the sun, because the device will only give them
        in one report.
        """
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        asyncio.run(coordinator._async_learn_from_readings())
        asked = [call for call in coordinator.foxess.calls
                 if call[0] == "hourly_report"
                 and PV_TOTAL_VARIABLE in call[2]]
        self.assertEqual(len(asked), 1)
        self.assertIn(LOADS_VARIABLE, asked[0][2])

    def test_the_shape_is_learned_again_from_the_days_the_inverter_keeps(self):
        """A fortnight of the inverter's own detail, folded in at once.

        There is no reason to spend a fortnight learning what the device
        still has, and the dry run is only a week long.
        """
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        coordinator.model["profile_source"] = ""
        asyncio.run(coordinator._async_learn_from_readings())
        asked = [call for call in coordinator.foxess.calls
                 if call[0] == "hourly_report"
                 and PV_TOTAL_VARIABLE not in call[2]]
        self.assertEqual(len(asked), coordinator_module.PROFILE_BACKFILL_DAYS)
        # Every half hour has been seen: the fortnight that was folded in,
        # and yesterday, which is learned the usual way.
        self.assertEqual(set(coordinator.model["load_seen"]),
                         {coordinator_module.PROFILE_BACKFILL_DAYS + 1})

    def test_the_day_is_only_taught_once(self):
        """The readings settle overnight, so yesterday is taught once."""
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        asyncio.run(coordinator._async_learn_from_readings())
        first = list(coordinator.model["load"])
        asyncio.run(coordinator._async_learn_from_readings())
        self.assertEqual(coordinator.model["load"], first)


class LearningLevelTest(unittest.TestCase):
    """How much the house uses, and how the model measures itself."""

    def test_the_day_is_measured_against_the_month(self):
        """The scale is a day against the month's typical day.

        The day comes from the inverter's daily register, which is the
        house's own use, and the reference is the month's level.  Both are
        in the same units; a meter's import reading is not.
        """
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        asyncio.run(coordinator._async_learn_from_readings())
        # The register's average for the month is the level.
        self.assertAlmostEqual(coordinator.model["monthly"][_month_key()],
                               18.4, places=3)
        # The day was 18.4 against a level of 18.4.
        self.assertAlmostEqual(coordinator.model["scale"], 1.0, places=3)

    def test_a_month_the_history_does_not_know_is_filled_in(self):
        """The inverter's register knows the month the history has not told."""
        values = [18.4, 20.0, 16.0]
        coordinator = _coordinator(_hours(), _register(values))
        asyncio.run(coordinator._async_learn_from_readings())
        # The register reports the month to date, so the level is the mean of
        # the days that have happened - however many that is today.
        days = values[:_yesterday().day]
        self.assertAlmostEqual(coordinator.model["monthly"][_month_key()],
                               sum(days) / len(days), places=2)

    def test_a_level_the_history_knows_is_left_alone(self):
        """The history's two years beat the register's one month."""
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        coordinator.model["monthly"] = {_month_key(): 20.8}
        asyncio.run(coordinator._async_learn_from_readings())
        self.assertAlmostEqual(coordinator.model["monthly"][_month_key()],
                               20.8, places=3)

    def test_the_forecast_adds_up_to_the_month(self):
        """The day's forecast is the month's typical day.

        This is the whole point of the units: the profile says when the
        house uses energy and the month says how much, and the two are in
        the same units - kilowatt hours of the house's own use.
        """
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        asyncio.run(coordinator._async_learn_from_readings())
        state = coordinator.model

        slots = []
        start = _month_start()
        for index in range(48):
            moment = start + timedelta(minutes=30 * index)
            slots.append({"start": moment, "end": moment + timedelta(minutes=30)})
        forecast = learning.load_forecast(state, slots, TZ)
        self.assertAlmostEqual(sum(forecast), 18.4, places=3)

    def test_the_forecast_follows_the_evening(self):
        """The house's power is in the evening, and so is the forecast."""
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        asyncio.run(coordinator._async_learn_from_readings())
        start = _month_start()
        slots = [{"start": start + timedelta(minutes=30 * index)}
                 for index in range(48)]
        forecast = learning.load_forecast(coordinator.model, slots, TZ)
        evening = forecast[2 * BUSY_HOUR]
        midday = forecast[2 * 12]
        self.assertGreater(evening, midday * 2)


if __name__ == "__main__":
    unittest.main()


class ProfileSourceTest(unittest.TestCase):
    """What happens to a model that learned its shape the old way."""

    def test_a_profile_from_the_meter_starts_again(self):
        """The old shape is not the house's, so it is thrown away.

        A model that learned its shape from the meter's import readings
        carries a picture of the inverter's charging schedule.  Allowed to
        decay it would take a fortnight to become right, and the plan
        would be wrong for every one of those days.
        """
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        # A model from before the fix: the shape is the meter's import.
        coordinator.model["load"] = [2.0] * 48
        coordinator.model["load_seen"] = [5] * 48
        coordinator.model["profile_source"] = ""

        asyncio.run(coordinator._async_learn_from_readings())

        self.assertEqual(coordinator.model["profile_source"], "inverter")
        # The meter's shape is gone.
        self.assertLess(max(coordinator.model["load"]), 1.0)

    def test_a_profile_already_from_the_inverter_is_kept(self):
        """The shape is only learned again once."""
        coordinator = _coordinator(_hours(), _register([18.4] * 31))
        coordinator.model["profile_source"] = "inverter"
        before = list(coordinator.model["load"])

        asyncio.run(coordinator._async_learn_from_readings())

        self.assertEqual(coordinator.model["profile_source"], "inverter")
        # The old shape is still there, with yesterday folded in.
        self.assertEqual(coordinator.model["load_seen"][24], 1)
