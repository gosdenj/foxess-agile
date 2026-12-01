"""Tests for the entity layer: the sensors, the switch, the buttons.

The rest of the tests avoid Home Assistant entirely and load the integration's
modules straight from their files.  This one cannot: the entities are defined
in terms of Home Assistant's own classes, so a small stub of Home Assistant
stands in for it.  The stub is in ``tests/ha_stub`` and is deliberately tiny -
it is enough to build an entity and read its state, and nothing more.

Two things are worth testing here that the other tests cannot reach.  The
first is that a reading which is not there shows as unknown rather than as
zero, because Home Assistant draws the difference and a tariff that has not
been published is not a tariff of nought.  The second is the contract
between the sensors and the Lovelace card: the card draws the day from the
plan's slots, and it reads them out of the attributes of the plan state
sensor, so the two have to agree on the names.
"""

import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

#: The stub stands in for Home Assistant, and the repository root is where
#: ``custom_components`` lives.
sys.path.insert(0, os.path.join(HERE, "ha_stub"))
sys.path.insert(0, ROOT)

from custom_components.foxess_agile import (  # noqa: E402
    button, diagnostics, sensor, switch)
from custom_components.foxess_agile.const import DOMAIN  # noqa: E402
from custom_components.foxess_agile.writer import WriteError  # noqa: E402

from homeassistant.config_entries import ConfigEntry  # noqa: E402
from homeassistant.components.sensor import SensorStateClass  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402

STRINGS = os.path.join(ROOT, "custom_components", "foxess_agile", "strings.json")

#: The keys the Lovelace card reads out of a slot.  If the sensor renames one
#: of them the card stops drawing the day, so they are pinned here.
CARD_SLOT_KEYS = ("mode", "start", "end", "import_p", "export_p", "kw",
                   "soc_start", "soc_end", "to_grid_kwh")


class FakeCoordinator:
    """A coordinator that answers from a dict."""

    def __init__(self, data, mode="dry_run"):
        self.data = data
        self._mode = mode
        self.model = {"realisation": 1.02, "realisation_seen": 4, "days": 3}
        self.calls = []
        self.last_update_success = True

    @property
    def mode(self):
        return self._mode

    async def async_plan_now(self):
        self.calls.append("plan_now")
        return {"slots": []}

    async def async_apply(self):
        self.calls.append("apply")
        if self.data.get("fail_apply"):
            raise WriteError("the inverter refused the schedule")
        return {"written": 3}

    async def async_restore(self):
        self.calls.append("restore")
        return bool(self.data.get("has_backup"))

    async def async_set_mode(self, mode):
        self.calls.append(f"set_mode:{mode}")
        self._mode = mode
        self.data = {**self.data, "mode": mode}


def _slot():
    """One slot of a plan, as the planner hands it over."""
    return {
        "index": 0,
        "start": datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc),
        "end": datetime(2026, 11, 27, 18, 30, tzinfo=timezone.utc),
        "mode": "charge", "kw": 2.5, "import_p": 12.3, "export_p": 0.0,
        "soc_start": 30.0, "soc_end": 45.0, "import_kwh": 1.25,
        "export_kwh": 0.0, "to_grid_kwh": 0.0, "charged_kwh": 1.25,
        "import_limit_w": 2500, "export_limit_w": 0, "fd_soc": 45,
        "gain_p": 0.0,
    }


DATA = {
    "state": "dry-run",
    "last_error": "",
    "mode": "dry_run",
    "dry_run_days": 7,
    "dry_run_started": "2026-11-20T09:00:00+00:00",
    "dry_run_note": "would write 3 windows; the inverter has 4 now",
    "plan": {
        "slots": [_slot()],
        "cost_p": -12.34, "import_kwh": 3.456, "export_kwh": 1.234,
        "charged_kwh": 2.0, "to_grid_kwh": 0.0, "import_cost_p": 42.51,
        "export_revenue_p": 13.21, "end_soc": 45.0,
    },
    "dump": {"decision": "dump", "dump_kwh": 1.5, "surplus_kwh": 2.5,
             "confidence": 0.8, "reason": "the forecast is trusted", "veto": False},
    "groups": [], "would_write": [],
    "rates": {"import": {"rows": 48, "kind": "half-hourly", "min": 1.0,
                         "max": 30.0, "mean": 12.0},
              "export": {"rows": 48, "kind": "banded", "min": 0.0,
                         "max": 15.0, "mean": 5.0}},
    "tariffs": {"import": "E-1R-AGILE-24-10-01-H",
                "export": "E-1R-AGILE-OUTGOING-19-05-13-H",
                "import_product": "AGILE-24-10-01",
                "export_product": "AGILE-OUTGOING-19-05-13", "region": "H"},
    "soc": 62.5, "battery_kwh": 7.2,
    "pv_power": 1.2, "load_power": 0.4, "feedin_power": 0.8, "grid_power": 0.0,
    "charge_power": 0.0, "discharge_power": 0.0,
    "inverter_time": "2026-11-27T18:00:00",
    "pv_today_kwh": 6.75, "pv_tomorrow_kwh": 7.1, "pv_note": "",
    "pv_calibrated": True,
    "pv_calibration": {"factor": 2.98, "kwp": 3.51, "days": 18, "note": ""},
    "confidence": {"score": 0.82, "dump_factor": 0.5, "realisation": 1.02,
                   "spread": 0.05, "dump_score": 0.0, "samples": 4,
                   "dump_samples": 0, "days": 3, "load_samples": 96},
    "estimated_saving_p": 12.34, "next_action": "charge at 2.5 kW",
    "next_action_at": "2026-11-27T18:00:00+00:00",
    "import_price": 12.3, "export_price": 0.0,
    "peak": {"protected": True, "kept_clear": True,
             "band": [32, 33, 34, 35, 36, 37],
             "start": "2026-11-27T16:00:00+00:00",
             "end": "2026-11-27T19:00:00+00:00",
             "price_p": 37.2, "import_kwh": 0.0,
             "reason": "the grid is not used in the peak"},
    "total_saving_p": 664.7, "saving_day_p": -13.5,
    "saving_week_p": 91.2, "saving_month_p": 664.7,
    "saving_year_p": 664.7, "saving_days": 29,
    "saving_last_day": "2026-11-27",
    "properties": {"enable": True},
    "max_group_count": 10, "last_write": "2026-11-27T17:00:00+00:00",
    "last_write_ok": True,
    "foxess_api_key": "foxess-secret", "octopus_api_key": "octopus-secret",
    "account_number": "A-1234ABCD", "mpan": "1234567890123",
    "export_mpan": "1234567890124", "meter_serial": "SERIAL1",
    "export_meter_serial": "SERIAL2",
}

ENTRY_DATA = {
    "foxess_api_key": "foxess-secret", "octopus_api_key": "octopus-secret",
    "account_number": "A-1234ABCD", "mpan": "1234567890123",
    "export_mpan": "1234567890124", "meter_serial": "SERIAL1",
    "export_meter_serial": "SERIAL2", "device_sn": "SN123", "region": "H",
    "device_type": "H1", "mode": "dry_run",
}


def _entry():
    """A config entry to hang the entities off."""
    return ConfigEntry(entry_id="entry1", title="FoxESS Agile", data=ENTRY_DATA)


def _sensors(coordinator):
    """Every sensor, built against the coordinator."""
    return [sensor.FoxESSAgileSensor(coordinator, _entry(), description)
            for description in sensor.SENSORS]


def _values(entities):
    """The values, by key."""
    return {e.entity_description.key: e.native_value for e in entities}


def _attributes(entities):
    """The attributes, by key."""
    return {e.entity_description.key: e.extra_state_attributes for e in entities}


class SensorTest(unittest.TestCase):
    """The readings the card and the automations use."""

    def setUp(self):
        self.entities = _sensors(FakeCoordinator(dict(DATA)))
        self.values = _values(self.entities)
        self.attributes = _attributes(self.entities)

    def test_there_are_nineteen_sensors_with_no_colliding_ids(self):
        """Every reading has its own name."""
        self.assertEqual(len(self.entities), 19)
        ids = [e.entity_id for e in self.entities]
        self.assertEqual(len(set(ids)), len(ids))
        for entity in self.entities:
            self.assertTrue(entity.entity_id.startswith("sensor.foxess_agile_"))
            self.assertEqual(entity.unique_id,
                             f"entry1_{entity.entity_description.key}")
            self.assertEqual(entity.device_info["identifiers"],
                             {(DOMAIN, "entry1")})

    def test_the_prices_are_shown_with_the_kind_of_series_behind_them(self):
        """A half-hourly tariff and a banded one say which they are."""
        self.assertEqual(self.values["current_import_rate"], 12.3)
        self.assertEqual(self.attributes["current_import_rate"],
                         {"rate_kind": "half-hourly"})
        self.assertEqual(self.values["current_export_rate"], 0.0)
        self.assertEqual(self.attributes["current_export_rate"],
                         {"rate_kind": "banded"})

    def test_the_next_action_says_when_it_starts(self):
        """The action on its own is not enough; the time is needed too."""
        self.assertEqual(self.values["next_action"], "charge at 2.5 kW")
        self.assertEqual(self.attributes["next_action"],
                         {"at": "2026-11-27T18:00:00+00:00"})

    def test_the_dump_decision_says_why(self):
        """A decision without its reason cannot be trusted."""
        self.assertEqual(self.values["dump_decision"], "dump")
        self.assertEqual(self.attributes["dump_decision"]["dump_kwh"], 1.5)
        self.assertEqual(self.attributes["dump_decision"]["surplus_kwh"], 2.5)
        self.assertEqual(self.attributes["dump_decision"]["reason"],
                         "the forecast is trusted")

    def test_the_confidence_is_a_percentage(self):
        """The score is a fraction; the reading is a percentage.

        A sensor that carries the percentage unit has to carry a percentage:
        a reading of "0.82 %" would say the forecast is barely trusted at
        all, when it is trusted 82 % of the time.
        """
        self.assertEqual(self.values["dump_confidence"], 82.0)
        self.assertEqual(self.attributes["dump_confidence"],
                         {"realisation": 1.02, "samples": 4})

    def test_the_battery_is_shown_as_a_percentage_and_in_kwh(self):
        """Both readings of the same thing."""
        self.assertEqual(self.values["battery_soc"], 62.5)
        self.assertEqual(self.attributes["battery_soc"], {"battery_kwh": 7.2})

    def test_the_forecast_and_the_plan_are_shown(self):
        """The numbers the plan rests on."""
        self.assertEqual(self.values["pv_forecast_today"], 6.75)
        self.assertEqual(self.values["pv_forecast_tomorrow"], 7.1)
        self.assertEqual(self.attributes["pv_forecast_today"], {
            "calibrated": True,
            "measured_kwp": 3.51,
            "factor": 2.98,
            "calibration_days": 18,
            "calibration_note": "",
        })
        self.assertEqual(self.values["planned_import_cost"], 42.51)
        self.assertEqual(self.attributes["planned_import_cost"],
                         {"import_kwh": 3.456})
        self.assertEqual(self.values["planned_export_revenue"], 13.21)
        self.assertEqual(self.attributes["planned_export_revenue"],
                         {"export_kwh": 1.234})
        self.assertEqual(self.values["estimated_saving"], 12.34)

    def test_the_savings_are_shown_as_pence(self):
        """The projected saving, and the realised ones."""
        self.assertEqual(self.values["estimated_saving"], 12.34)
        self.assertEqual(self.values["total_saving"], 664.7)
        self.assertEqual(self.values["daily_saving"], -13.5)
        self.assertEqual(self.values["saving_this_week"], 91.2)
        self.assertEqual(self.values["saving_this_month"], 664.7)
        self.assertEqual(self.values["saving_this_year"], 664.7)
        self.assertEqual(self.attributes["total_saving"],
                         {"days": 29, "last_day": "2026-11-27"})

    def test_the_running_total_is_a_counter_that_may_go_down(self):
        """A saving that can be negative needs a total, not a total_increasing.

        A day the battery filled at the wrong price and emptied at a worse one
        was a loss.  A counter that only goes up would either refuse to show
        the loss or treat it as a reset, and either way the running total
        would stop being the truth.
        """
        description = [d for d in sensor.SENSORS
                       if d.key == "total_saving"][0]
        self.assertEqual(description.state_class, SensorStateClass.TOTAL)
        for key in ("estimated_saving", "daily_saving", "saving_this_week",
                    "saving_this_month", "saving_this_year"):
            measurement = [d for d in sensor.SENSORS if d.key == key][0]
            self.assertEqual(measurement.state_class,
                             SensorStateClass.MEASUREMENT)

    def test_the_tariff_is_shown_with_the_export_tariff_and_the_region(self):
        """Which tariff the house is on, and where it is."""
        self.assertEqual(self.values["active_tariff"], "E-1R-AGILE-24-10-01-H")
        self.assertEqual(self.attributes["active_tariff"], {
            "export_tariff": "E-1R-AGILE-OUTGOING-19-05-13-H",
            "region": "H",
            "import_product": "AGILE-24-10-01",
            "export_product": "AGILE-OUTGOING-19-05-13",
        })

    def test_the_peak_says_when_it_is_and_whether_the_grid_was_kept_out(self):
        """The most expensive period of the day, and whether it was covered."""
        self.assertEqual(self.values["peak"], "2026-11-27T16:00:00+00:00")
        attributes = self.attributes["peak"]
        self.assertEqual(attributes["end"], "2026-11-27T19:00:00+00:00")
        self.assertEqual(attributes["price_p"], 37.2)
        self.assertTrue(attributes["kept_clear"])
        self.assertTrue(attributes["protected"])
        self.assertEqual(attributes["import_kwh"], 0.0)

    def test_the_plan_state_carries_the_plan_itself(self):
        """The card draws the day from the plan state sensor's slots.

        The slots are in the attributes because the card reads them from
        there, so the names of the fields are a contract between the two.
        """
        self.assertEqual(self.values["plan_state"], "dry-run")
        attributes = self.attributes["plan_state"]
        self.assertEqual(attributes["mode"], "dry_run")
        self.assertEqual(attributes["dry_run_started"],
                         "2026-11-20T09:00:00+00:00")
        self.assertEqual(attributes["dry_run_note"],
                         "would write 3 windows; the inverter has 4 now")
        self.assertEqual(attributes["last_write"], "2026-11-27T17:00:00+00:00")
        self.assertIs(attributes["last_write_ok"], True)

        slots = attributes["slots"]
        self.assertEqual(len(slots), 1)
        for key in CARD_SLOT_KEYS:
            self.assertIn(key, slots[0])
        self.assertEqual(slots[0]["mode"], "charge")
        self.assertEqual(slots[0]["import_p"], 12.3)
        self.assertEqual(slots[0]["soc_start"], 30.0)

    def test_the_slots_can_survive_being_json(self):
        """An attribute has to be serialisable, so the times are strings."""
        slots = self.attributes["plan_state"]["slots"]
        text = json.dumps({"slots": slots})
        self.assertIsInstance(text, str)
        start = datetime.fromisoformat(slots[0]["start"])
        self.assertEqual(start, datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc))
        self.assertEqual(datetime.fromisoformat(slots[0]["end"]).hour, 18)

    def test_the_plan_state_has_no_slots_when_there_is_no_plan(self):
        """No plan, no slots - and not an error either."""
        entities = _sensors(FakeCoordinator({"state": "ok"}))
        self.assertEqual(_attributes(entities)["plan_state"]["slots"], [])


class MissingDataTest(unittest.TestCase):
    """What a sensor shows when there is nothing to show."""

    def test_a_missing_reading_is_unknown_and_not_zero(self):
        """A price that has not been published is not a price of zero.

        Home Assistant draws an unknown reading differently from a reading of
        zero, and the difference matters: zero would say the energy is free.
        """
        entities = _sensors(FakeCoordinator({"state": "ok"}))
        values = _values(entities)
        unknown = [key for key, value in values.items() if value is None]
        self.assertEqual(len(unknown), 18)
        self.assertEqual([key for key, value in values.items()
                          if value is not None], ["plan_state"])
        self.assertNotIn(0, values.values())


class SwitchTest(unittest.TestCase):
    """The switch that turns automatic writing on and off."""

    def test_the_switch_is_off_in_a_dry_run_and_on_in_automatic(self):
        """The switch shows the mode, and changes it."""
        coordinator = FakeCoordinator(dict(DATA))
        item = switch.FoxESSAgileAutoSwitch(coordinator, _entry())
        self.assertEqual(item.entity_id, "switch.foxess_agile_auto")
        self.assertEqual(item.unique_id, "entry1_auto")
        self.assertEqual(item.entity_category, "config")
        self.assertFalse(item.is_on)

        asyncio.run(item.async_turn_on())
        self.assertEqual(coordinator.calls[-1], "set_mode:auto")
        self.assertTrue(item.is_on)

        asyncio.run(item.async_turn_off())
        self.assertEqual(coordinator.calls[-1], "set_mode:dry_run")
        self.assertFalse(item.is_on)


class ButtonTest(unittest.TestCase):
    """The three buttons."""

    def test_the_buttons_call_the_coordinator(self):
        """Each button does one thing."""
        coordinator = FakeCoordinator(dict(DATA))
        plan_now = button.FoxESSAgilePlanNowButton(coordinator, _entry())
        apply_button = button.FoxESSAgileApplyButton(coordinator, _entry())
        restore = button.FoxESSAgileRestoreBackupButton(coordinator, _entry())

        self.assertEqual(plan_now.entity_id, "button.foxess_agile_plan_now")
        self.assertEqual(apply_button.entity_id, "button.foxess_agile_apply")
        self.assertEqual(restore.entity_id, "button.foxess_agile_restore_backup")

        asyncio.run(plan_now.async_press())
        self.assertEqual(coordinator.calls[-1], "plan_now")
        asyncio.run(apply_button.async_press())
        self.assertEqual(coordinator.calls[-1], "apply")

        # Restoring needs something to restore.
        backed_up = FakeCoordinator({**DATA, "has_backup": True})
        asyncio.run(button.FoxESSAgileRestoreBackupButton(
            backed_up, _entry()).async_press())
        self.assertEqual(backed_up.calls[-1], "restore")

    def test_the_apply_button_is_only_offered_when_writing_is_allowed(self):
        """The dry run is a promise, and the button is part of it.

        The card puts the Apply button next to a sentence saying that
        nothing is written during the dry run, so the button has to mean
        the same thing.
        """
        dry = FakeCoordinator(dict(DATA), mode="dry_run")
        self.assertFalse(
            button.FoxESSAgileApplyButton(dry, _entry()).available)

        auto = FakeCoordinator(dict(DATA), mode="auto")
        self.assertTrue(
            button.FoxESSAgileApplyButton(auto, _entry()).available)

    def test_a_refused_write_becomes_an_error_the_user_can_read(self):
        """The inverter's refusal is passed on, not swallowed."""
        failing = FakeCoordinator({**DATA, "fail_apply": True})
        with self.assertRaises(HomeAssistantError) as caught:
            asyncio.run(button.FoxESSAgileApplyButton(failing, _entry()).async_press())
        self.assertIn("the inverter refused the schedule", str(caught.exception))

    def test_restoring_with_nothing_saved_says_so(self):
        """There is nothing to restore, and the user is told that."""
        with self.assertRaises(HomeAssistantError) as caught:
            asyncio.run(button.FoxESSAgileRestoreBackupButton(
                FakeCoordinator(dict(DATA)), _entry()).async_press())
        self.assertEqual(str(caught.exception),
                         "there is no saved schedule to restore")


class DiagnosticsTest(unittest.TestCase):
    """What the diagnostics show, and what they must not."""

    def test_the_secrets_are_removed_and_the_tariffs_are_kept(self):
        """A diagnostic file is read by people who should not have the keys."""
        coordinator = FakeCoordinator(dict(DATA))

        class FakeHass:
            data = {DOMAIN: {"entry1": coordinator}}

        result = asyncio.run(diagnostics.async_get_config_entry_diagnostics(
            FakeHass(), _entry()))
        text = json.dumps(result)
        for secret in ("foxess-secret", "octopus-secret", "A-1234ABCD",
                       "1234567890123", "1234567890124", "SERIAL1", "SERIAL2"):
            self.assertNotIn(secret, text)
        self.assertIn(diagnostics.REDACTED, text)
        self.assertEqual(result["coordinator"]["tariffs"]["import"],
                         "E-1R-AGILE-24-10-01-H")
        self.assertEqual(result["coordinator"]["plan"]["slots"][0]["start"],
                         "2026-11-27T18:00:00+00:00")


class TranslationsTest(unittest.TestCase):
    """Everything the user sees has a name."""

    def setUp(self):
        with open(STRINGS, encoding="utf-8") as handle:
            self.strings = json.load(handle)

    def test_every_entity_is_named(self):
        """A sensor without a name is shown as its entity id."""
        for description in sensor.SENSORS:
            key = description.translation_key
            self.assertIn(key, self.strings["entity"]["sensor"])
            self.assertEqual(self.strings["entity"]["sensor"][key]["name"],
                             description.name)
        self.assertIn("auto", self.strings["entity"]["switch"])
        for key in ("plan_now", "apply", "restore_backup"):
            self.assertIn(key, self.strings["entity"]["button"])

    def test_every_service_and_step_is_described(self):
        """The services and the setup steps the user reads."""
        for name in ("plan_now", "apply_plan", "restore_backup", "set_mode"):
            self.assertIn(name, self.strings["services"])
        for step in ("user", "octopus", "house"):
            self.assertIn(step, self.strings["config"]["step"])
        for error in ("cannot_connect", "no_inverters", "unknown"):
            self.assertIn(error, self.strings["config"]["error"])

    def test_the_translations_are_the_same_file_as_the_strings(self):
        """``translations/en.json`` is what Home Assistant reads."""
        with open(os.path.join(ROOT, "custom_components", "foxess_agile",
                               "translations", "en.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), self.strings)


if __name__ == "__main__":
    unittest.main()
