"""What a saving is, and what it is measured against.

There are two numbers here and they are easy to confuse.

**The baseline** is the house with no battery: the roof still makes what it
makes, the house serves its own use from the sun, buys the shortfall at the
import rate and sells what is left over at the export rate.  The house that
had no roof at all is a different baseline, and comparing against it would
make every battery look better than it is.

**The saving** is the difference between that house and the house as it
really is.  It can be negative, and when it is, the battery lost money that
day.
"""

import json
import unittest
from datetime import date

from _support import load_module

savings = load_module("savings")


class BaselineTest(unittest.TestCase):
    """The house with no battery."""

    def test_the_house_buys_the_shortfall_at_the_import_rate(self):
        """A kWh the roof did not make is a kWh from the grid."""
        # The house used 2 kWh, the sun made none, the import rate is 30p.
        cost = savings.baseline_cost([30.0], [5.0], [2.0], [0.0])
        self.assertAlmostEqual(cost, 60.0)

    def test_the_house_sells_what_the_roof_made_beyond_its_use(self):
        """A kWh the roof made and the house did not use is a kWh sold."""
        # The house used 1 kWh, the sun made 3, the export rate is 5p.
        cost = savings.baseline_cost([30.0], [5.0], [1.0], [3.0])
        self.assertAlmostEqual(cost, -10.0)

    def test_the_roof_covers_what_the_house_used_first(self):
        """The sun serves the house before anything is sold.

        This is the case that used to be counted twice: the house used
        0.5 kWh, the sun made 1 kWh, so the house bought nothing and sold
        0.5 kWh.  Counting the house's use as an import as well would say
        the house paid for energy it never bought.
        """
        cost = savings.baseline_cost([30.0], [5.0], [0.5], [1.0])
        self.assertAlmostEqual(cost, -2.5)

    def test_the_sun_and_the_house_never_cost_nothing(self):
        """A kWh the roof made and the house used costs nothing at all."""
        cost = savings.baseline_cost([30.0], [5.0], [2.0], [2.0])
        self.assertAlmostEqual(cost, 0.0)


class ActualCostTest(unittest.TestCase):
    """The house as it really is."""

    def test_what_came_off_the_grid_is_paid_for(self):
        """The meter's own reading."""
        cost = savings.actual_cost([30.0], [5.0], [2.0], [0.0])
        self.assertAlmostEqual(cost, 60.0)

    def test_what_went_back_to_the_grid_is_paid_for(self):
        """The export is revenue."""
        cost = savings.actual_cost([30.0], [5.0], [0.0], [2.0])
        self.assertAlmostEqual(cost, -10.0)


class SettledSavingTest(unittest.TestCase):
    """The difference between the two."""

    def hours(self):
        """One day: the house used 2 kWh, the sun made none, the grid gave
        it 1 kWh at 30p.  The battery covered the other kWh."""
        return [
            {"import_p": 30.0, "export_p": 5.0, "load": 2.0, "pv": 0.0,
             "imported": 1.0, "exported": 0.0},
        ]

    def test_the_battery_that_covered_the_house_was_worth_the_difference(self):
        """The house would have paid 60p and paid 30p."""
        self.assertAlmostEqual(savings.settled_saving(self.hours()), 30.0)

    def test_a_battery_that_bought_at_the_wrong_price_lost_money(self):
        """The same day, with the battery charging at the peak."""
        hours = [{"import_p": 30.0, "export_p": 5.0, "load": 2.0, "pv": 0.0,
                  "imported": 3.0, "exported": 0.0}]
        # The house alone would pay 60p; it paid 90p, so the battery cost
        # 30p more than it was worth.
        self.assertAlmostEqual(savings.settled_saving(hours), -30.0)

    def test_the_losses_are_already_in_the_meters_readings(self):
        """Nothing is taken off again for the round trip.

        The house bought 1.1 kWh to have 1 kWh, and the meter says so.  The
        saving is the difference between two bills, and the bill already
        includes the extra kilowatt hours.
        """
        hours = [{"import_p": 10.0, "export_p": 5.0, "load": 1.0, "pv": 0.0,
                  "imported": 1.1, "exported": 0.0}]
        # Alone: 10p. With the battery: 11p. The battery cost 1p to save 10p.
        self.assertAlmostEqual(savings.settled_saving(hours), -1.0)


class ProjectedSavingTest(unittest.TestCase):
    """What the plan is worth."""

    def test_the_plan_is_worth_what_it_beats_doing_nothing_by(self):
        """The forecast's house, less the plan's own cost."""
        worth = savings.projected_saving([30.0], [5.0], [2.0], [0.0], 40.0)
        # Doing nothing would cost 60p; the plan costs 40p.
        self.assertAlmostEqual(worth, 20.0)

    def test_a_plan_that_costs_more_than_doing_nothing_is_worth_nothing(self):
        """And it may be worth less than nothing."""
        worth = savings.projected_saving([30.0], [5.0], [2.0], [0.0], 80.0)
        self.assertAlmostEqual(worth, -20.0)


class PeriodTotalsTest(unittest.TestCase):
    """The running totals."""

    def setUp(self):
        self.days = {
            "2026-11-23": -30.3,
            "2026-11-24": 20.3,
            "2026-11-25": 24.5,
            "2026-11-26": -8.5,
            "2026-11-27": -13.5,
            "2026-10-15": 40.0,
            "2025-12-31": 99.0,
        }
        self.today = date(2026, 11, 27)

    def test_the_week_is_the_calendar_week(self):
        """Monday to Sunday, which is how the money is reckoned."""
        totals = savings.period_totals(self.days, self.today)
        # The 23rd to the 27th: -30.3 + 20.3 + 24.5 - 8.5 - 13.5
        self.assertAlmostEqual(totals["week"], -7.5)

    def test_the_month_is_the_calendar_month(self):
        """The same as the week here, plus the rest of the month."""
        totals = savings.period_totals(self.days, self.today)
        self.assertAlmostEqual(totals["month"], -7.5)

    def test_the_year_keeps_the_older_days(self):
        """This year keeps October; last year does not."""
        totals = savings.period_totals(self.days, self.today)
        # -7.5 for the week, plus 40.0 from October.
        self.assertAlmostEqual(totals["year"], 32.5)
        # The total keeps everything, including last year.
        self.assertAlmostEqual(totals["total"], 131.5)

    def test_a_day_is_counted_once(self):
        """Settling the same day twice would count it twice."""
        days = savings.accumulate({}, "2026-11-27", -13.5)
        days = savings.accumulate(days, "2026-11-27", -13.5)
        self.assertEqual(days, {"2026-11-27": -13.5})


class ModelRoundTripTest(unittest.TestCase):
    """The savings have to survive being stored and read back.

    The learned model is kept in Home Assistant's storage and read back at
    the start of every cycle.  A record that was dropped on the way would be
    a running total of nothing, and nothing would look like a working
    counter right up until the day was checked.
    """

    def setUp(self):
        self.learning = load_module("learning")

    def test_the_savings_survive_a_round_trip(self):
        """The days, and the record of the attempts, both survive."""
        state = self.learning.new_state()
        state["savings"]["days"]["2026-11-27"] = -13.5
        state["savings"]["attempted"]["2026-11-28"] = \
            "2026-11-29T10:00:00+00:00"
        again = self.learning.load_state(json.loads(json.dumps(state)))
        self.assertEqual(again["savings"]["days"], {"2026-11-27": -13.5})
        self.assertIn("2026-11-28", again["savings"]["attempted"])

    def test_a_broken_record_is_repaired(self):
        """Something else in the store does not break the savings."""
        again = self.learning.load_state({"savings": "nonsense"})
        self.assertEqual(again["savings"]["days"], {})
        self.assertEqual(again["savings"]["attempted"], {})


if __name__ == "__main__":
    unittest.main()
