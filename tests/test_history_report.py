"""Tests for the history report's arithmetic.

The report is a tool, not part of the integration, so it is loaded from its
file rather than as a module of the package.

The thing worth testing here is the part that can be quietly wrong: a table of
daily totals and a table of half-hourly readings say different things, and the
report has to say the right one.  A report that treats a daily table as
half-hourly puts every day's whole total into the midnight slot and prints it
as if the house used 16 kWh between midnight and half past - which is how the
report came to be wrong in the first place.

The dates are local.  A row stamped at local midnight expressed in UTC - 23:00Z
in summer, 00:00Z in winter - belongs to the local day, and a month boundary
that is put in the wrong place moves a day's energy into the wrong month.
"""

import importlib.util
import os
import unittest
from zoneinfo import ZoneInfo

from _support import load_module

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

_spec = importlib.util.spec_from_file_location(
    "history_report_tool", os.path.join(ROOT, "tools", "history_report.py"))
report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report)

history = load_module("history")

TZ = ZoneInfo("Europe/London")

MONDAY = "2026-11-23"
TUESDAY = "2026-11-24"
WEDNESDAY = "2026-11-25"


def reader():
    """A reader that has everything it needs, and asks for nothing."""
    return history.History(url="https://example.supabase.co",
                           key="a-key", table="readings")


class MonthlyTotalsTest(unittest.TestCase):
    """Grouping a day's totals by the month they belong to."""

    def test_a_month_gets_its_total_and_its_days(self):
        totals = report.monthly_totals({
            "2026-11-01": 10.0,
            "2026-11-02": 20.0,
            "2026-12-01": 30.0,
        })
        self.assertAlmostEqual(totals["2026-11"][0], 30.0, places=3)
        self.assertEqual(totals["2026-11"][1], 2)
        self.assertAlmostEqual(totals["2026-12"][0], 30.0, places=3)
        self.assertEqual(totals["2026-12"][1], 1)

    def test_the_months_are_in_order(self):
        totals = report.monthly_totals({
            "2026-12-01": 1.0,
            "2026-01-01": 1.0,
            "2026-06-01": 1.0,
        })
        self.assertEqual(list(totals), ["2026-01", "2026-06", "2026-12"])

    def test_nothing_gives_nothing(self):
        self.assertEqual(report.monthly_totals({}), {})
        self.assertEqual(report.monthly_totals(None), {})


class WeekdayMeansTest(unittest.TestCase):
    """The use on each day of the week, on average."""

    def test_the_days_of_the_week_are_averaged(self):
        means = report.weekday_means({
            MONDAY: 10.0,
            "2026-11-30": 20.0,       # a second Monday
            TUESDAY: 15.0,
        })
        by_weekday = {weekday: mean for weekday, mean, _count in means}
        self.assertAlmostEqual(by_weekday[0], 15.0, places=3)
        self.assertAlmostEqual(by_weekday[1], 15.0, places=3)

    def test_monday_is_first(self):
        """Python's weekday() starts at Monday, and so does this."""
        means = report.weekday_means({MONDAY: 10.0, TUESDAY: 15.0,
                                      WEDNESDAY: 20.0})
        self.assertEqual([weekday for weekday, _mean, _count in means], [0, 1, 2])
        self.assertEqual(means[0][0], 0)

    def test_the_number_of_days_is_counted(self):
        means = report.weekday_means({
            MONDAY: 10.0,
            "2026-11-30": 20.0,
        })
        self.assertEqual(means[0][2], 2)

    def test_a_day_that_is_not_a_date_is_left_out(self):
        means = report.weekday_means({"not a date": 10.0})
        self.assertEqual(means, [])

    def test_nothing_gives_nothing(self):
        self.assertEqual(report.weekday_means({}), [])


class LocalDateTest(unittest.TestCase):
    """The day a row belongs to is the local day.

    This is what the report reads the rows by, and getting it wrong puts a
    summer day's energy into the previous day's month.
    """

    def test_a_summer_row_stamped_at_23_00_is_the_next_day(self):
        """23:00Z on 26 July is midnight on 27 July in Britain."""
        rows = [{"recorded_at": "2026-07-26T23:00:00Z",
                 "consumption_kwh": 10.0}]
        days = reader().daily(rows, "consumption_kwh", TZ)
        self.assertIn("2026-07-27", days)
        self.assertNotIn("2026-07-26", days)

    def test_a_winter_row_stamped_at_midnight_is_that_day(self):
        rows = [{"recorded_at": "2026-12-26T00:00:00Z",
                 "consumption_kwh": 10.0}]
        days = reader().daily(rows, "consumption_kwh", TZ)
        self.assertIn("2026-12-26", days)

    def test_without_a_timezone_the_utc_day_is_used(self):
        rows = [{"recorded_at": "2026-07-26T23:00:00Z",
                 "consumption_kwh": 10.0}]
        days = reader().daily(rows, "consumption_kwh")
        self.assertIn("2026-07-26", days)

    def test_the_days_are_grouped_into_the_right_month(self):
        """A row stamped at 23:00Z is local midnight, so it belongs to the
        local month - which is a month later than the UTC date says."""
        rows = [
            {"recorded_at": "2026-07-31T23:00:00Z", "consumption_kwh": 10.0},
            {"recorded_at": "2026-08-01T23:00:00Z", "consumption_kwh": 10.0},
        ]
        days = reader().daily(rows, "consumption_kwh", TZ)
        totals = report.monthly_totals(days)
        # 23:00Z on 31 July is midnight on 1 August in Britain, and 23:00Z on
        # 1 August is midnight on 2 August.  Both are August.
        self.assertAlmostEqual(totals["2026-08"][0], 20.0, places=3)
        self.assertEqual(totals["2026-08"][1], 2)
        self.assertNotIn("2026-07", totals)

    def test_a_stamped_row_stays_in_its_own_month(self):
        """The ordinary case: a row stamped at 23:00Z on the 30th is the
        31st, and the 31st is still the same month."""
        rows = [{"recorded_at": "2026-07-30T23:00:00Z",
                 "consumption_kwh": 10.0}]
        days = reader().daily(rows, "consumption_kwh", TZ)
        totals = report.monthly_totals(days)
        self.assertAlmostEqual(totals["2026-07"][0], 10.0, places=3)


class GranularityTest(unittest.TestCase):
    """A day each, or a half hour each - the rows say which.

    The report uses this to decide whether to talk about half hours at all.
    """

    def test_one_row_a_day_is_a_daily_table(self):
        rows = [{"recorded_at": "2026-11-26T00:00:00Z"}]
        self.assertEqual(reader().granularity(rows, TZ), "day")

    def test_many_rows_a_day_is_a_half_hourly_table(self):
        rows = [{"recorded_at": f"2026-11-26T{hour:02d}:00:00Z"}
                for hour in range(12)]
        self.assertEqual(reader().granularity(rows, TZ), "half_hour")

    def test_nothing_is_treated_as_daily(self):
        """With no rows there is nothing to be half hourly, and no crash."""
        self.assertEqual(reader().granularity([], TZ), "day")


if __name__ == "__main__":
    unittest.main()
