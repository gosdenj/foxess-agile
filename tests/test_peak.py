"""Tests for the peak: the hours the grid must not be used in.

The house must not take anything from the grid during the most expensive
period of the day.  The planner is given that period as a constraint, and the
tests here are about what the constraint does - and about what happens when
the battery cannot possibly cover it.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

tariffs = load_module("tariffs")
planner = load_module("planner")

TZ = ZoneInfo("Europe/London")

#: A day of Flux's prices: cheap in the small hours, dear in the evening.
FLUX = {
    "night": 26.65,
    "cheap": 16.09,     # 02:00 to 05:00
    "peak": 37.20,      # 16:00 to 19:00
}

SETTINGS = {
    "reserve_soc": 30,
    "max_soc": 95,
    "inverter_kw": 5.0,
    "degradation_p": 1.0,
}

CAPACITY = 11.52


def flux_day(start=None, peak_price=FLUX["peak"], night_price=FLUX["night"],
             cheap_price=FLUX["cheap"]):
    """A day of half hours priced the way Flux prices them."""
    start = start or datetime(2026, 7, 1, 0, 0, tzinfo=TZ)
    slots = []
    for index in range(48):
        begins = start + timedelta(minutes=30 * index)
        hour = begins.hour
        if 2 <= hour < 5:
            price = cheap_price
        elif 16 <= hour < 19:
            price = peak_price
        else:
            price = night_price
        slots.append({
            "index": index,
            "start": begins,
            "end": begins + timedelta(minutes=30),
            "import_p": price,
            "export_p": 11.06 if hour < 16 else 30.16,
        })
    return slots


def peak_slots(slots):
    """The half hours of the peak, by index."""
    return [index for index, slot in enumerate(slots)
            if slot["import_p"] == FLUX["peak"]]


class PeakBandTest(unittest.TestCase):
    """Finding the most expensive period of the day."""

    def test_the_band_is_the_evening_peak(self):
        """On Flux the band is 16:00 to 19:00."""
        slots = flux_day()
        band = tariffs.peak_band(slots)
        self.assertEqual([slot["start"].hour for slot in
                          (slots[index] for index in band)], [16, 16, 17, 17, 18, 18])

    def test_the_band_is_found_from_the_prices(self):
        """Move the peak and the band moves with it."""
        slots = flux_day()
        for slot in slots:
            if 16 <= slot["start"].hour < 19:
                slot["import_p"] = 20.0
            elif 7 <= slot["start"].hour < 10:
                slot["import_p"] = 40.0
        band = tariffs.peak_band(slots)
        self.assertEqual(sorted({slots[index]["start"].hour for index in band}),
                         [7, 8, 9])

    def test_a_flat_day_has_no_peak(self):
        """Prices that are all the same are not a peak."""
        slots = flux_day(night_price=26.65, cheap_price=26.65, peak_price=26.65)
        self.assertEqual(tariffs.peak_band(slots), [])

    def test_a_window_that_starts_inside_the_peak_still_protects_it(self):
        """A plan made at 17:00 must still cover the peak it is in the middle of.

        The band is worked out on the clock, so the half hours of the peak
        that are left today and the ones coming tomorrow are both protected.
        """
        slots = flux_day(start=datetime(2026, 7, 1, 17, 0, tzinfo=TZ),
                         peak_price=FLUX["peak"])
        band = tariffs.peak_band(slots)
        hours = sorted(slots[index]["start"].hour for index in band)
        self.assertIn(17, hours)
        self.assertIn(18, hours)
        self.assertIn(16, hours)

    def test_no_band_without_prices(self):
        """No prices, no band."""
        self.assertEqual(tariffs.peak_band([]), [])
        self.assertEqual(tariffs.peak_band([{"start": None, "import_p": None}]), [])


class ProtectedPlanTest(unittest.TestCase):
    """The planner keeping the grid out of the peak."""

    def _run(self, slots, load, pv, soc, protected=None):
        return planner.plan(slots, load, pv, soc, CAPACITY, SETTINGS, protected)

    def test_the_plan_does_not_import_in_the_peak(self):
        """With the peak protected, nothing comes from the grid in it."""
        slots = flux_day()
        band = set(peak_slots(slots))
        load = [0.3] * 48
        pv = [0.0] * 16 + [2.0] * 16 + [0.0] * 16
        result = self._run(slots, load, pv, CAPACITY * 0.3, band)
        imported = sum(result["slots"][index]["import_kwh"] for index in band)
        self.assertEqual(imported, 0.0)
        self.assertTrue(result["peak_protected"])

    def test_the_plan_buys_ahead_of_the_peak_when_the_battery_is_low(self):
        """A flat battery is topped up in the small hours, not at the peak."""
        slots = flux_day()
        band = set(peak_slots(slots))
        load = [0.3] * 48
        pv = [0.0] * 16 + [2.0] * 16 + [0.0] * 16
        result = self._run(slots, load, pv, CAPACITY * 0.3, band)
        cheap = [index for index, slot in enumerate(slots)
                 if 2 <= slot["start"].hour < 5]
        bought = sum(result["slots"][index]["charged_kwh"] for index in cheap)
        self.assertGreater(bought, 0.0)
        peak_bought = sum(result["slots"][index]["charged_kwh"] for index in band)
        self.assertEqual(peak_bought, 0.0)

    def test_the_house_comes_first_when_the_battery_cannot_cover_the_peak(self):
        """A house that needs more than the battery has is served anyway.

        The constraint is dropped rather than the house left without power,
        and the plan says the peak was not kept.
        """
        slots = flux_day()
        band = set(peak_slots(slots))
        # An evening load of 1.5 kWh a half hour is 9 kWh across the peak:
        # more than the battery can give above its reserve.
        load = [0.2] * 32 + [1.5] * 6 + [0.2] * 10
        pv = [0.0] * 48
        result = self._run(slots, load, pv, CAPACITY * 0.3, band)
        self.assertFalse(result["peak_protected"])
        imported = sum(result["slots"][index]["import_kwh"] for index in band)
        self.assertGreater(imported, 0.0)
        # Every half hour of the house is served: no slot is left short, and
        # the reserve is never crossed to get there.
        for slot in result["slots"]:
            self.assertGreaterEqual(slot["soc_end"], 30.0)

    def test_the_plan_is_unchanged_when_nothing_is_protected(self):
        """Without the constraint the plan is what it always was."""
        slots = flux_day()
        load = [0.3] * 48
        pv = [0.0] * 16 + [2.0] * 16 + [0.0] * 16
        plain = self._run(slots, load, pv, CAPACITY * 0.3, None)
        self.assertFalse(plain["peak_protected"])
        self.assertEqual(plain["peak_slots"], [])

    def test_a_peak_that_is_marginal_is_either_kept_or_declared(self):
        """There is no third answer.

        A protected plan either keeps the grid out of the peak entirely, or
        says it could not - because the battery cannot cover the period
        without spending the reserve.  What it must never do is import a
        little and call the peak covered.
        """
        slots = flux_day()
        band = set(peak_slots(slots))
        # Evening loads either side of what the battery can give above the
        # reserve: 7.49 kWh across six half hours is 1.25 kWh a half hour.
        for peak_load in (0.9, 1.1, 1.2, 1.24, 1.25, 1.26, 1.3, 1.5):
            load = [0.2] * 32 + [peak_load] * 6 + [0.2] * 10
            pv = [0.0] * 48
            result = self._run(slots, load, pv, CAPACITY * 0.3, band)
            imported = sum(result["slots"][index]["import_kwh"]
                           for index in band)
            if result["peak_protected"]:
                self.assertEqual(
                    imported, 0.0,
                    f"the peak was said to be covered but {imported} kWh came "
                    f"from the grid at {peak_load} kWh a half hour")
            else:
                # It said it could not do it, so the grid has to make up the
                # difference - but the house is still served.
                self.assertGreater(
                    imported, 0.0,
                    f"the peak was said not to be covered, but nothing came "
                    f"from the grid at {peak_load} kWh a half hour")
                for slot in result["slots"]:
                    self.assertGreaterEqual(slot["soc_end"], 30.0)

    def test_the_plan_arrives_at_the_peak_with_something_to_spare(self):
        """A protected slot needs the load covered and a margin in hand.

        The state of charge is worked out in steps, so a plan that arrives
        with the load covered and nothing to spare can still come up short
        when it is played out.  The margin is 0.05 kWh, and it is asked for on
        *arrival* at every slot of the peak.

        It is not asked for on departure.  The last slot of the peak may
        discharge what is left above the reserve, because the house has
        already been served by then and the reserve is not crossed.
        """
        slots = flux_day()
        band = set(peak_slots(slots))
        load = [0.2] * 32 + [1.2] * 6 + [0.2] * 10
        pv = [0.0] * 48
        result = self._run(slots, load, pv, CAPACITY * 0.3, band)
        self.assertTrue(result["peak_protected"])
        floor = CAPACITY * SETTINGS["reserve_soc"] / 100.0
        for index in band:
            slot = result["slots"][index]
            self.assertEqual(slot["import_kwh"], 0.0)
            self.assertGreaterEqual(
                slot["soc_end"] * CAPACITY / 100.0 - floor
                + slot["import_kwh"],
                -1e-6)
            # The state of charge is reported to a tenth of a percent, which
            # is 0.012 kWh of this battery, so the check allows for that
            # rounding as well as for the margin itself.
            arrived = slot["soc_start"] * CAPACITY / 100.0
            self.assertGreaterEqual(arrived - floor - load[index],
                                    0.05 - 0.012)


if __name__ == "__main__":
    unittest.main()
