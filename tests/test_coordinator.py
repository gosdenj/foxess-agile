"""Tests for the coordinator: the gates, the clock and the forecast.

The coordinator is where the safety lives: what may be written to the
inverter, when the dry run ends, and what the sun is doing.  None of it can
be tested without Home Assistant, so the stub in ``tests/ha_stub`` stands in
for it - and the stub has to be faithful, because a stub that invents an
API Home Assistant does not have will hide a broken integration.

These tests are about behaviour that would hurt if it were wrong:

* the kill switch has to stop the writing, and the mode has to be kept;
* the dry run has to last a week, and to survive a restart;
* nothing may be written while the dry run is on;
* the sun has to be in the half hour it belongs to.
"""

import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

sys.path.insert(0, os.path.join(HERE, "ha_stub"))
sys.path.insert(0, ROOT)

from tests._support import load_module  # noqa: E402

coordinator_module = load_module("coordinator")
writer_module = load_module("writer")

WriteError = writer_module.WriteError

TZ = ZoneInfo("Europe/London")

MODE_AUTO = "auto"
MODE_DRY_RUN = "dry_run"

#: A window that would pass the writer's checks.
GROUP = {
    "startHour": 2,
    "startMinute": 0,
    "endHour": 4,
    "endMinute": 59,
    "workMode": "ForceCharge",
    "enable": 1,
    "extraParam": {
        "fdPwr": 5000,
        "fdSoc": 100,
        "maxSoc": 95,
        "minSocOnGrid": 30,
        "importLimit": 5000,
        "exportLimit": 5000,
        "pvLimit": 5530,
        "reactivePower": 0,
        "secondWorkMode": "SelfUse",
    },
}


class FakeConfigEntries:
    """The part of Home Assistant's config entry manager the coordinator uses.

    Home Assistant's own method is a callback: it is called, not awaited.
    """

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
        self.entry_id = "entry1"
        self.title = "FoxESS Agile"
        self.data = dict(data or {})
        self.options = {}


class FakeOctopus:
    """An Octopus client that is never used."""

    def __init__(self):
        self.tz = TZ


class FakeDevice:
    """An inverter that remembers what it was told."""

    def __init__(self, groups=None):
        self.groups = list(groups or [])
        self.written = []

    def scheduler_get(self):
        """What is on the inverter now."""
        return {"groups": self.groups, "properties": {}, "maxGroupCount": 96}

    def scheduler_set(self, groups):
        """Take the schedule."""
        self.written.append(groups)
        self.groups = groups


def _coordinator(entry=None, mode=MODE_DRY_RUN, device=None):
    """A coordinator wired to the fakes above."""
    if entry is None:
        entry = FakeEntry({"foxess_api_key": "key", "device_sn": "sn",
                           "mode": mode, "dry_run_started": None})
    coordinator = coordinator_module.FoxESSAgileCoordinator(FakeHass(), entry)
    coordinator.octopus = FakeOctopus()
    coordinator.device = device if device is not None else FakeDevice()
    coordinator.foxess = coordinator.device
    return coordinator


class ModeTest(unittest.TestCase):
    """The switch that decides whether anything is written."""

    def test_the_mode_can_be_changed(self):
        """Turning automatic mode on is remembered."""
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        asyncio.run(coordinator.async_set_mode(MODE_AUTO))
        self.assertEqual(coordinator.mode, MODE_AUTO)
        self.assertEqual(coordinator.entry.data["mode"], MODE_AUTO)

    def test_the_kill_switch_stops_the_writing(self):
        """Turning automatic mode off is remembered as well.

        This is the switch the whole safety story leans on: it is the way to
        stop the inverter being changed.
        """
        coordinator = _coordinator(mode=MODE_AUTO)
        asyncio.run(coordinator.async_set_mode(MODE_DRY_RUN))
        self.assertEqual(coordinator.mode, MODE_DRY_RUN)
        self.assertEqual(coordinator.entry.data["mode"], MODE_DRY_RUN)

    def test_the_mode_survives_a_restart(self):
        """The mode is kept in the config entry, so it outlives a restart."""
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        asyncio.run(coordinator.async_set_mode(MODE_AUTO))
        # A new coordinator, as Home Assistant would make after a restart.
        again = _coordinator(entry=coordinator.entry)
        self.assertEqual(again.mode, MODE_AUTO)

    def test_a_pause_starts_the_week_again(self):
        """A pause has to hold.

        If the clock kept running, the integration would promote itself back
        to automatic within a minute of being paused, and the kill switch
        would be nothing but a pause.
        """
        coordinator = _coordinator(mode=MODE_AUTO)
        # The dry run finished a long time ago.
        coordinator.entry.data["dry_run_started"] = (
            datetime.now(TZ) - timedelta(days=30)).isoformat()
        asyncio.run(coordinator.async_set_mode(MODE_DRY_RUN))
        began = datetime.fromisoformat(coordinator.entry.data["dry_run_started"])
        self.assertLess(datetime.now(TZ) - began, timedelta(minutes=1))

    def test_a_pause_is_not_undone_by_the_promotion(self):
        """And the promotion does not undo it."""
        coordinator = _coordinator(mode=MODE_AUTO)
        asyncio.run(coordinator.async_set_mode(MODE_DRY_RUN))
        data = {"mode": MODE_DRY_RUN,
                "dry_run_started": coordinator.entry.data["dry_run_started"],
                "dry_run_days": 7, "confidence": {"samples": 3}}
        asyncio.run(coordinator._async_promote_if_ready(data))
        self.assertEqual(data["mode"], MODE_DRY_RUN)


class DryRunTest(unittest.TestCase):
    """The week in which nothing is written."""

    def test_the_start_of_the_dry_run_is_kept(self):
        """The day the dry run began is written down.

        A clock that lived only in the coordinator's memory would start
        again every time Home Assistant restarted, and the dry run would
        never be a week long.
        """
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        data = {"mode": MODE_DRY_RUN, "dry_run_started": None,
                "confidence": {"samples": 3}}
        asyncio.run(coordinator._async_promote_if_ready(data))
        started = coordinator.entry.data.get("dry_run_started")
        self.assertTrue(started)
        self.assertEqual(data["dry_run_started"], started)

    def test_the_dry_run_promotes_itself_after_a_week(self):
        """A week of a clean dry run and a checked forecast: go automatic."""
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        began = (datetime.now(TZ) - timedelta(days=8)).isoformat()
        data = {"mode": MODE_DRY_RUN, "dry_run_started": began,
                "dry_run_days": 7, "confidence": {"samples": 3}}
        asyncio.run(coordinator._async_promote_if_ready(data))
        self.assertEqual(data["mode"], MODE_AUTO)
        self.assertEqual(coordinator.entry.data["mode"], MODE_AUTO)

    def test_the_dry_run_does_not_promote_itself_early(self):
        """Three days is not a week."""
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        began = (datetime.now(TZ) - timedelta(days=3)).isoformat()
        data = {"mode": MODE_DRY_RUN, "dry_run_started": began,
                "dry_run_days": 7, "confidence": {"samples": 3}}
        asyncio.run(coordinator._async_promote_if_ready(data))
        self.assertEqual(data["mode"], MODE_DRY_RUN)
        self.assertEqual(coordinator.entry.data["mode"], MODE_DRY_RUN)

    def test_the_dry_run_waits_for_the_forecast_to_be_checked(self):
        """A week is not enough on its own: the forecast has to be trusted."""
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        began = (datetime.now(TZ) - timedelta(days=8)).isoformat()
        data = {"mode": MODE_DRY_RUN, "dry_run_started": began,
                "dry_run_days": 7, "confidence": {"samples": 1}}
        asyncio.run(coordinator._async_promote_if_ready(data))
        self.assertEqual(data["mode"], MODE_DRY_RUN)


class WriteGateTest(unittest.TestCase):
    """What may be written, and when."""

    def test_nothing_is_written_in_a_dry_run(self):
        """The dry run writes nothing, ever."""
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        data = {"mode": MODE_DRY_RUN, "groups": [GROUP]}
        asyncio.run(coordinator._async_maybe_write(data))
        self.assertEqual(coordinator.device.written, [])

    def test_apply_refuses_during_the_dry_run(self):
        """The Apply button does not break the promise either.

        The card says that nothing is written during the dry run, and puts
        the Apply button next to the sentence that says so.
        """
        coordinator = _coordinator(mode=MODE_DRY_RUN)
        coordinator.data = {"mode": MODE_DRY_RUN, "groups": [GROUP]}
        with self.assertRaises(WriteError):
            asyncio.run(coordinator.async_apply())
        self.assertEqual(coordinator.device.written, [])

    def test_the_plan_is_written_in_automatic_mode(self):
        """In automatic mode the plan goes to the inverter."""
        coordinator = _coordinator(mode=MODE_AUTO)
        data = {"mode": MODE_AUTO, "groups": [GROUP]}
        asyncio.run(coordinator._async_maybe_write(data))
        self.assertEqual(len(coordinator.device.written), 1)
        self.assertEqual(data["state"], MODE_AUTO)

    def test_apply_writes_in_automatic_mode(self):
        """And the button does what it says."""
        coordinator = _coordinator(mode=MODE_AUTO)
        coordinator.data = {"mode": MODE_AUTO, "groups": [GROUP]}
        report = asyncio.run(coordinator.async_apply())
        self.assertEqual(report["written"], 1)

    def test_the_state_stays_automatic_between_writes(self):
        """A cycle that decides not to write is still an automatic cycle.

        The plan is written at most every ten minutes, and the state must
        not read "ok" in between.
        """
        coordinator = _coordinator(mode=MODE_AUTO)
        first = {"mode": MODE_AUTO, "groups": [GROUP]}
        asyncio.run(coordinator._async_maybe_write(first))
        second = {"mode": MODE_AUTO, "groups": [GROUP]}
        asyncio.run(coordinator._async_maybe_write(second))
        self.assertEqual(second["state"], MODE_AUTO)


class ForecastAlignmentTest(unittest.TestCase):
    """The sun has to be in the half hour it belongs to."""

    def test_the_sun_is_in_the_half_hour_it_belongs_to(self):
        """A slot is given the forecast for its own time.

        The plan starts at the half hour that is running now, so the
        positions in the plan are shifted by however many half hours have
        gone since midnight.  Matching on position rather than on the clock
        would put the afternoon's sun in the morning.
        """
        coordinator = _coordinator()
        half = [0.0] * 48
        half[28] = 1.5          # two in the afternoon
        coordinator._forecast = {"half_hourly_kwh": {"2026-06-01": half}}
        slots = [{"start": datetime(2026, 6, 1, 14, 0, tzinfo=TZ)}]
        self.assertEqual(coordinator._pv_series(slots), [1.5])

    def test_a_plan_that_starts_late_still_finds_the_sun(self):
        """The same sun, found by a plan that starts at noon."""
        coordinator = _coordinator()
        half = [0.0] * 48
        half[28] = 1.5
        coordinator._forecast = {"half_hourly_kwh": {"2026-06-01": half}}
        start = datetime(2026, 6, 1, 12, 0, tzinfo=TZ)
        slots = [{"start": start + timedelta(minutes=30 * index)}
                 for index in range(24)]
        series = coordinator._pv_series(slots)
        # Two in the afternoon is four slots into a plan that starts at noon.
        self.assertEqual(series[4], 1.5)
        self.assertAlmostEqual(sum(series), 1.5)

    def test_a_day_the_clocks_change_is_still_right(self):
        """The count is in real time, so a short day is right too.

        On the day the clocks go forward the hour from one to two does not
        happen, and the day has 46 half hours rather than 48.
        """
        coordinator = _coordinator()
        half = [0.0] * 46
        half[26] = 1.5          # two in the afternoon
        coordinator._forecast = {"half_hourly_kwh": {"2026-03-29": half}}
        start = datetime(2026, 3, 29, 0, 0, tzinfo=TZ)
        slots = [{"start": start + timedelta(minutes=30 * index)}
                 for index in range(46)]
        series = coordinator._pv_series(slots)
        self.assertAlmostEqual(sum(series), 1.5)


class ForecastRecordTest(unittest.TestCase):
    """The forecast that is kept, to be judged against the sky."""

    def test_the_history_does_not_overwrite_the_forecast(self):
        """Open-Meteo's answer for a day that has happened is not a forecast.

        It is a re-analysis of that day.  Keeping it would be comparing the
        sky with itself, and the model's idea of how accurate the forecast
        is would be worth nothing.
        """
        coordinator = _coordinator()
        yesterday = (datetime.now(TZ).date() - timedelta(days=1)).isoformat()
        coordinator.model["pv_forecast"] = {yesterday: {"0": 1.0}}
        coordinator._forecast = {"half_hourly_kwh": {yesterday: {"0": 9.9}}}
        asyncio.run(coordinator._async_record_forecast())
        self.assertEqual(coordinator.model["pv_forecast"][yesterday], {"0": 1.0})

    def test_a_new_day_is_recorded(self):
        """Today's forecast is kept, so tomorrow it can be judged."""
        coordinator = _coordinator()
        today = datetime.now(TZ).date().isoformat()
        coordinator._forecast = {"half_hourly_kwh": {today: [1.0] * 48}}
        asyncio.run(coordinator._async_record_forecast())
        self.assertIn(today, coordinator.model["pv_forecast"])

    def test_a_recorded_day_is_left_alone(self):
        """What was said this morning is what is judged this evening."""
        coordinator = _coordinator()
        today = datetime.now(TZ).date().isoformat()
        coordinator.model["pv_forecast"] = {today: {"0": 1.0}}
        coordinator._forecast = {"half_hourly_kwh": {today: [2.0] * 48}}
        asyncio.run(coordinator._async_record_forecast())
        self.assertEqual(coordinator.model["pv_forecast"][today], {"0": 1.0})


def _flux_bands(import_side=True):
    """A few days of Flux's bands, as Octopus publishes them.

    Flux is banded rather than half-hourly, and the planner asks the series
    about each moment rather than walking it in step.
    """
    rows = []
    today = datetime.now(TZ).date()
    for offset in (-1, 0, 1, 2):
        day = today + timedelta(days=offset)
        midnight = datetime(day.year, day.month, day.day, 0, 0, tzinfo=TZ)
        for start_hour, end_hour, import_p, export_p in (
                (0, 2, 24.54, 7.35),
                (2, 5, 16.09, 7.35),
                (5, 16, 24.54, 7.35),
                (16, 19, 37.20, 30.16),
                (19, 24, 24.54, 7.35)):
            rows.append({
                "from": midnight + timedelta(hours=start_hour),
                "to": midnight + timedelta(hours=end_hour),
                "p_kwh": import_p if import_side else export_p,
            })
    return rows


def _sunny_forecast():
    """A day of sun, by half hour, for today and tomorrow."""
    half = [0.0] * 48
    for index in range(12, 40):
        half[index] = 0.8
    today = datetime.now(TZ).date()
    return {"half_hourly_kwh": {
        today.isoformat(): list(half),
        (today + timedelta(days=1)).isoformat(): list(half),
    }}


def _planning_coordinator(sun=False, trusted=False):
    """A coordinator that can be asked for a plan without being polled."""
    coordinator = _coordinator()
    coordinator.data = {"battery_capacity": 11.52}
    coordinator._series = {"import": _flux_bands(True),
                           "export": _flux_bands(False)}
    coordinator._forecast = _sunny_forecast() if sun \
        else {"half_hourly_kwh": {}}
    if trusted:
        # A forecast that has been checked against the sky and found honest.
        coordinator.model["realisation"] = 1.0
        coordinator.model["realisation_seen"] = 10
        coordinator.model["realisation_spread"] = 0.0
    return coordinator


class GateFallbackTest(unittest.TestCase):
    """The gate's fallback, wired the way the coordinator wires it."""

    def test_the_evening_peak_survives_a_gate_with_nothing_to_go_on(self):
        """A fresh install on a dark day still sells at the Flux peak.

        With nothing learned yet the gate holds every dump back, and it is
        right to: it has not seen the forecast checked against the sky.  But
        the energy the plan sells at the peak was bought in the small hours,
        so the fallback is the plan that was made anyway and nothing is lost.

        This is the case that used to switch the Flux evening export off for
        the whole of winter.
        """
        coordinator = _planning_coordinator()
        data = {"battery_kwh": 11.52 * 0.9}
        asyncio.run(coordinator._async_make_plan(data))

        self.assertTrue(data["dump"]["veto"])
        self.assertTrue(data["plan"]["gate_fallback"])
        self.assertGreater(data["plan"]["to_grid_kwh"], 0.0)
        # The card is told what actually goes to the grid, not what was
        # cancelled.
        self.assertAlmostEqual(data["dump"]["dump_kwh"],
                               data["plan"]["to_grid_kwh"], places=2)
        # And the peak is still kept clear.
        peak = [slot for slot in data["plan"]["slots"]
                if 16 <= slot["start"].hour < 19]
        self.assertTrue(peak)
        self.assertEqual(sum(slot["import_kwh"] for slot in peak), 0.0)

    def test_an_untrusted_forecast_holds_only_what_depends_on_it(self):
        """A sunny day with a forecast that is not believed sells less, not nothing."""
        trusted = _planning_coordinator(sun=True, trusted=True)
        believed = {"battery_kwh": 11.52 * 0.9}
        asyncio.run(trusted._async_make_plan(believed))

        doubted = _planning_coordinator(sun=True, trusted=False)
        held = {"battery_kwh": 11.52 * 0.9}
        asyncio.run(doubted._async_make_plan(held))

        self.assertFalse(believed["dump"]["veto"])
        self.assertTrue(held["dump"]["veto"])
        self.assertTrue(held["plan"]["gate_fallback"])
        self.assertGreater(held["plan"]["to_grid_kwh"], 0.0)
        self.assertLess(held["plan"]["to_grid_kwh"],
                        believed["plan"]["to_grid_kwh"])

    def test_the_projected_saving_follows_the_gate(self):
        """The card's figure is worked out after the gate, not before it.

        It used to be worked out first, so on a day the gate held the dump
        back the card still showed the saving of the plan that had just been
        replaced.
        """
        trusted = _planning_coordinator(sun=True, trusted=True)
        believed = {"battery_kwh": 11.52 * 0.9}
        asyncio.run(trusted._async_make_plan(believed))

        doubted = _planning_coordinator(sun=True, trusted=False)
        held = {"battery_kwh": 11.52 * 0.9}
        asyncio.run(doubted._async_make_plan(held))

        self.assertLess(held["estimated_saving_p"],
                        believed["estimated_saving_p"])


if __name__ == "__main__":
    unittest.main()
