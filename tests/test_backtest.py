"""Tests for the backtester: the arithmetic the published figures come from.

The backtest is what the numbers in docs/BACKTEST.md are read off, so a
mistake here is a mistake in print.  These tests pin the part that would
change the answer: that when the gate does not believe the forecast, what is
measured is the plan the inverter would actually have been given - every
dump held, and the day played out as written - and not the plan the gate
replaced.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

backtest = load_module("backtest")

TZ = ZoneInfo("Europe/London")

#: A 30 % reserve, a 95 % ceiling and a 5 kW inverter.
SETTINGS = {"reserve_soc": 30, "max_soc": 95, "inverter_kw": 5.0,
            "degradation_p": 1.0}
CAPACITY = 10.0


def day(pv=None, offpeak_import=24.54, cheap_import=16.09, load_kwh=0.3):
    """A day priced the way Flux prices it, with an optional half hour of sun.

    ``pv`` is one value per half hour, from midnight.  Raise ``cheap_import``
    and ``offpeak_import`` above what the export peak pays and the plan will
    not buy from the grid to sell in the evening, so the sun becomes the only
    thing there is to sell.  ``load_kwh`` is the house's use in each half
    hour; keep it low enough that the battery is not empty by the peak.
    """
    slots = []
    for index in range(48):
        hour = (index * 30) // 60
        start = datetime(2026, 7, 1, 0, 0, tzinfo=TZ) \
            + timedelta(minutes=30 * index)
        slots.append({
            "index": index,
            "start": start,
            "end": start + timedelta(minutes=30),
            "import_p": cheap_import if 2 <= hour < 5
            else (37.20 if 16 <= hour < 19 else offpeak_import),
            "export_p": 30.16 if 16 <= hour < 19 else 7.35,
        })
    return {"day": "2026-07-01", "slots": slots,
            "load": [load_kwh] * 48,
            "pv": list(pv) if pv is not None else [0.0] * 48}


def sunny(**kwargs):
    """A day with three bright half hours in the morning."""
    pv = [0.0] * 48
    for index in (20, 21, 22):
        pv[index] = 1.0
    return day(pv, **kwargs)


class BacktestGateTest(unittest.TestCase):
    """The gate, as the backtester models it."""

    def test_a_believed_forecast_holds_nothing_back(self):
        """With the forecast believed, the backtest is the planner's own plan."""
        result = backtest.run_day(sunny(), 5.0, CAPACITY, SETTINGS)
        self.assertEqual(result["held_kwh"], 0.0)
        self.assertGreater(result["to_grid_kwh"], 0.0)

    def test_a_forecast_never_believed_holds_the_whole_dump(self):
        """What is measured is the plan the inverter would be given.

        This is the whole point of putting the gate in the backtester: a
        forecast that is not believed must not be measured as though it had
        been, or the published figures describe a planner that never runs.
        The gate holds every dump, so nothing goes to the grid from the
        battery and the day is played out as written.
        """
        believed = backtest.run_day(sunny(), 5.0, CAPACITY, SETTINGS)
        doubted = backtest.run_day(sunny(), 5.0, CAPACITY, SETTINGS,
                                   trusted=False)
        self.assertGreater(believed["to_grid_kwh"], 0.0)
        self.assertEqual(doubted["to_grid_kwh"], 0.0)
        self.assertAlmostEqual(doubted["held_kwh"],
                               round(believed["to_grid_kwh"], 2), places=2)
        # Holding the energy costs money: the export revenue is gone.
        self.assertGreater(doubted["planned_p"], believed["planned_p"])

    def test_a_held_dump_leaves_the_energy_in_the_battery(self):
        """The battery is where the plan that actually ran left it.

        Holding the dump means the energy is still there at the end of the
        day, which is what the next day starts from.
        """
        believed = backtest.run_day(sunny(), 5.0, CAPACITY, SETTINGS)
        doubted = backtest.run_day(sunny(), 5.0, CAPACITY, SETTINGS,
                                   trusted=False)
        self.assertGreater(doubted["end_soc"], believed["end_soc"])

    def test_the_run_carries_the_held_state_forward(self):
        """The battery is where the plan that actually ran left it."""
        first = backtest.run_day(sunny(), 5.0, CAPACITY, SETTINGS,
                                 trusted=False)
        again = backtest.run_day(sunny(), CAPACITY * first["end_soc"] / 100.0,
                                 CAPACITY, SETTINGS, trusted=False)
        # Starting from where the held plan left the battery is not starting
        # from scratch, so the second day is a different plan.
        self.assertNotEqual(again["planned_p"], first["planned_p"])


if __name__ == "__main__":
    unittest.main()
