"""Tests for the reader of the house's own history.

The history is the optional input: a Supabase table holding two years of the
house's own production and consumption.  The tests here are about the
things that could go wrong quietly - a table with different column names, a
timestamp in a different timezone, a row that will not parse - because each of
those would otherwise show up as a load profile that was simply wrong.

The reader is also read-only: it asks a PostgREST endpoint for rows and never
writes.  One of the tests checks that nothing but a GET is ever done.
"""

import io
import json
import unittest
import warnings
from datetime import date, datetime, timezone
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from _support import load_module

history = load_module("history")
learning = load_module("learning")

TZ = ZoneInfo("Europe/London")


class StubResponse:
    """What ``urlopen`` gives back."""

    def __init__(self, payload):
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class StubHistory(history.History):
    """A history that answers with rows instead of asking a server."""

    def __init__(self, rows=None, **kwargs):
        super().__init__(**kwargs)
        self.rows = rows if rows is not None else []
        self.requests = []

    def _open(self, request, timeout):
        self.requests.append(request)
        return StubResponse(self.rows)


def reader(rows=None, **kwargs):
    """A stub history with everything it needs to be configured."""
    options = {
        "url": "https://example.supabase.co",
        "key": "a-key",
        "table": "readings",
    }
    options.update(kwargs)
    return StubHistory(rows, **options)


class ConfigurationTest(unittest.TestCase):
    """What the reader needs before it can ask anything."""

    def test_it_is_configured_when_it_has_a_url_a_key_and_a_table(self):
        self.assertTrue(reader().configured)

    def test_it_is_not_configured_without_the_table(self):
        self.assertFalse(reader(table="").configured)

    def test_it_is_not_configured_without_the_key(self):
        self.assertFalse(reader(key="").configured)

    def test_an_unconfigured_reader_asks_for_nothing(self):
        """No URL, no key, no table: nothing is fetched and nothing breaks."""
        empty = history.History()
        self.assertEqual(empty.fetch(date(2026, 1, 1), date(2026, 2, 1)), [])
        self.assertFalse(empty.configured)


class FetchTest(unittest.TestCase):
    """Asking the server for rows."""

    def test_the_rows_come_back(self):
        rows = [{"recorded_at": "2026-11-26T12:00:00Z", "production_kwh": 1.5,
                 "consumption_kwh": 0.5}]
        stub = reader(rows)
        self.assertEqual(stub.fetch(date(2026, 11, 1), date(2026, 12, 1)), rows)

    def test_it_asks_for_the_columns_it_was_given(self):
        """The table's own names are used, not the ones this code prefers."""
        stub = reader([], production_column="solar_kwh",
                      consumption_column="house_kwh")
        stub.fetch(date(2026, 11, 1), date(2026, 12, 1))
        url = stub.requests[0].full_url
        self.assertIn("solar_kwh", url)
        self.assertIn("house_kwh", url)

    def test_it_only_ever_asks(self):
        """The history is read, never written."""
        stub = reader([{"recorded_at": "2026-11-26T12:00:00Z"}])
        stub.fetch(date(2026, 11, 1), date(2026, 12, 1))
        for request in stub.requests:
            self.assertEqual(request.get_method(), "GET")

    def test_the_window_is_in_the_query(self):
        stub = reader([])
        stub.fetch(date(2026, 11, 1), date(2026, 12, 1))
        url = stub.requests[0].full_url
        self.assertIn("2026-11-01", url)
        self.assertIn("2026-12-01", url)

    def test_a_server_that_refuses_is_an_error(self):
        """A refusal is not an empty table, and the two mean different things."""
        class Refusing(history.History):
            def _open(self, request, timeout):
                raise HTTPError(request.full_url, 401, "no", {},
                                io.BytesIO(b"no"))

        with warnings.catch_warnings():
            # The refusal carries a file, and the file complains when it is
            # cleaned up. That is the standard library's business.
            warnings.simplefilter("ignore", ResourceWarning)
            with self.assertRaises(history.HistoryError):
                Refusing(url="https://example.supabase.co", key="k",
                         table="t").fetch(date(2026, 1, 1), date(2026, 2, 1))

    def test_a_server_that_is_not_there_is_an_error(self):
        class Unreachable(history.History):
            def _open(self, request, timeout):
                raise OSError("no route to host")

        with self.assertRaises(history.HistoryError):
            Unreachable(url="https://example.supabase.co", key="k",
                        table="t").fetch(date(2026, 1, 1), date(2026, 2, 1))

    def test_two_years_come_back_in_slices(self):
        """The whole history is read, in pieces, and every piece is kept."""
        class Counting(history.History):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.calls = []

            def fetch(self, since, until):
                self.calls.append((since, until))
                return [{"recorded_at": f"{since.isoformat()}T00:00:00Z"}]

        stub = Counting(url="https://example.supabase.co", key="k", table="t")
        rows = stub.fetch_all(date(2024, 1, 1), date(2026, 11, 1))
        self.assertGreater(len(stub.calls), 1)
        self.assertEqual(len(rows), len(stub.calls))
        self.assertEqual(stub.calls[0][0], date(2024, 1, 1))
        self.assertEqual(stub.calls[-1][1], date(2026, 11, 1))


class MakingSenseOfItTest(unittest.TestCase):
    """Turning rows into numbers."""

    def test_the_day_is_the_local_day(self):
        """A row at midnight UTC is the day before in this timezone."""
        stub = reader()
        rows = [{"recorded_at": "2026-11-26T00:30:00Z"}]
        days = stub.daily(rows, "consumption_kwh")
        self.assertIn("2026-11-26", days)

    def test_the_totals_are_added_up_by_day(self):
        stub = reader()
        rows = [
            {"recorded_at": "2026-11-26T00:00:00Z", "consumption_kwh": 1.0},
            {"recorded_at": "2026-11-26T12:00:00Z", "consumption_kwh": 2.5},
            {"recorded_at": "2026-11-27T12:00:00Z", "consumption_kwh": 1.0},
        ]
        days = stub.daily(rows, "consumption_kwh")
        self.assertAlmostEqual(days["2026-11-26"], 3.5, places=3)
        self.assertAlmostEqual(days["2026-11-27"], 1.0, places=3)

    def test_a_row_that_will_not_parse_is_left_out(self):
        """One unreadable row is not a reason to throw the rest away."""
        stub = reader()
        rows = [
            {"recorded_at": "not a timestamp", "consumption_kwh": 1.0},
            {"recorded_at": "2026-11-26T12:00:00Z", "consumption_kwh": 2.0},
        ]
        days = stub.daily(rows, "consumption_kwh")
        self.assertAlmostEqual(days.get("2026-11-26", 0.0), 2.0, places=3)

    def test_a_value_that_is_not_a_number_counts_as_nothing(self):
        stub = reader()
        rows = [{"recorded_at": "2026-11-26T12:00:00Z",
                 "consumption_kwh": "quite a lot"}]
        days = stub.daily(rows, "consumption_kwh")
        self.assertAlmostEqual(days.get("2026-11-26", 0.0), 0.0, places=3)

    def test_the_half_hours_are_bucketed_by_the_clock(self):
        """Two rows in the same half hour are one half hour."""
        stub = reader()
        rows = [
            {"recorded_at": "2026-11-26T12:00:00Z", "consumption_kwh": 1.0},
            {"recorded_at": "2026-11-26T12:20:00Z", "consumption_kwh": 0.5},
        ]
        buckets = stub.half_hourly(rows, "consumption_kwh", TZ)
        self.assertEqual(len(buckets), 1)
        self.assertAlmostEqual(list(buckets.values())[0], 1.5, places=3)

    def test_the_observations_are_what_the_model_wants(self):
        stub = reader()
        rows = [{"recorded_at": "2026-11-26T12:00:00Z",
                 "consumption_kwh": 1.0}]
        observations = stub.observations(rows, "consumption_kwh", TZ)
        self.assertEqual(len(observations), 1)
        self.assertIn("slot", observations[0])
        self.assertIn("kwh", observations[0])
        self.assertIn("day", observations[0])


class SeedingTest(unittest.TestCase):
    """Folding the history into the learned model."""

    def test_the_history_seeds_the_model(self):
        """Two years of readings become a load profile."""
        stub = reader()
        rows = []
        for day in range(1, 29):
            for hour in range(8):
                rows.append({
                    "recorded_at": f"2026-11-{day:02d}T{hour:02d}:00:00Z",
                    "consumption_kwh": 1.0,
                })
        state = learning.new_state()
        stub.seed(state, rows, TZ)
        self.assertEqual(state.get("days"), 28)
        self.assertGreater(learning.profile_total(state), 0.0)

    def test_a_daily_history_becomes_the_monthly_totals(self):
        """A table of daily totals gives the level, not the shape.

        The house uses 21 kWh a day in January and 14 in August, and no
        number of recent readings can tell you that - a meter's recent
        readings are recent.  A table of daily totals can, and the load
        forecast then divides the profile by the month's typical day.
        """
        stub = reader()
        rows = []
        for month in range(1, 13):
            for day in range(1, 29):
                rows.append({
                    "recorded_at": f"2026-{month:02d}-{day:02d}T00:00:00Z",
                    "consumption_kwh": 20.0 if month == 1 else 10.0,
                })
        state = learning.new_state()
        stub.seed(state, rows, TZ)
        self.assertAlmostEqual(state["monthly"]["01"], 20.0, places=3)
        self.assertAlmostEqual(state["monthly"]["06"], 10.0, places=3)
        self.assertEqual(len(state["monthly"]), 12)

    def test_a_daily_history_does_not_touch_the_shape(self):
        """The shape of a day is the meter's business, not the history's."""
        stub = reader()
        rows = [{"recorded_at": "2026-11-26T00:00:00Z",
                 "consumption_kwh": 10.0}]
        state = learning.new_state()
        stub.seed(state, rows, TZ)
        self.assertEqual(state["load_seen"], [0] * 48)
        self.assertAlmostEqual(learning.profile_total(state), 0.0, places=3)

    def test_the_granularity_is_told_from_the_rows(self):
        """A day each, or a half hour each - the rows say which."""
        stub = reader()
        daily = [{"recorded_at": "2026-11-26T00:00:00Z"}]
        half = [{"recorded_at": f"2026-11-26T{hour:02d}:00:00Z"}
                for hour in range(12)]
        self.assertEqual(stub.granularity(daily, TZ), "day")
        self.assertEqual(stub.granularity(half, TZ), "half_hour")

    def test_an_empty_history_leaves_the_model_alone(self):
        stub = reader()
        state = learning.new_state()
        stub.seed(state, [], TZ)
        self.assertEqual(state.get("days"), 0)

    def test_the_days_are_counted(self):
        stub = reader()
        state = learning.new_state()
        stub.seed(state, [{"recorded_at": "2026-11-26T12:00:00Z",
                           "consumption_kwh": 1.0}], TZ)
        self.assertEqual(state.get("days"), 1)


class MonthlyFactorTest(unittest.TestCase):
    """The array's collection factor, month by month."""

    def test_a_month_gets_its_own_factor(self):
        """A June factor is not a December factor."""
        pv = {"2026-06-10": 20.0, "2026-06-11": 20.0,
              "2026-12-10": 4.0, "2026-12-11": 4.0}
        poa = {"2026-06-10": 5.0, "2026-06-11": 5.0,
               "2026-12-10": 5.0, "2026-12-11": 5.0}
        factors = history.monthly_factors(pv, poa)
        self.assertAlmostEqual(factors["2026-06"], 4.0, places=3)
        self.assertAlmostEqual(factors["2026-12"], 0.8, places=3)

    def test_a_grey_day_is_not_a_measurement(self):
        """Almost no sun says more about the cloud than about the panels."""
        pv = {"2026-12-10": 4.0}
        poa = {"2026-12-10": 0.2}
        self.assertEqual(history.monthly_factors(pv, poa), {})

    def test_the_months_factor_is_found(self):
        factors = {"2026-06": 4.0, "2026-12": 0.8}
        self.assertAlmostEqual(
            history.factor_for_month(factors, date(2026, 12, 20)), 0.8, places=3)

    def test_a_month_with_no_factor_falls_back(self):
        factors = {"2026-06": 4.0, "2026-12": 0.8}
        self.assertAlmostEqual(
            history.factor_for_month(factors, date(2027, 2, 1), 2.0), 2.0,
            places=3)

    def test_with_nothing_at_all_there_is_no_factor(self):
        self.assertIsNone(history.factor_for_month({}, date(2026, 12, 1)))


if __name__ == "__main__":
    unittest.main()


class MonthlyTotalsTest(unittest.TestCase):
    """The house's typical use in each calendar month."""

    def test_the_months_are_calendar_months(self):
        """The keys are "01" to "12", so the forecast can find them.

        The forecast looks the month up by its number, so a table keyed by
        year and month would never be found.
        """
        stub = reader()
        rows = [{"recorded_at": "2026-01-15T00:00:00Z",
                 "consumption_kwh": 20.0}]
        totals = stub.monthly_totals(rows, "consumption_kwh", TZ)
        self.assertEqual(list(totals), ["01"])
        self.assertAlmostEqual(totals["01"], 20.0, places=3)

    def test_two_years_are_averaged_together(self):
        """Two winters are better than one.

        The months are calendar months and not particular years, so the
        pattern repeats: a January in 2025 and a January in 2026 are both
        evidence about January.
        """
        stub = reader()
        rows = [{"recorded_at": "2025-01-10T00:00:00Z",
                 "consumption_kwh": 20.0},
                {"recorded_at": "2026-01-10T00:00:00Z",
                 "consumption_kwh": 24.0}]
        totals = stub.monthly_totals(rows, "consumption_kwh", TZ)
        self.assertAlmostEqual(totals["01"], 22.0, places=3)

    def test_a_part_month_does_not_outweigh_a_whole_one(self):
        """A month with one day in it is not the whole of that month.

        Each month is averaged over its own days first, and the calendar
        months are averaged over the years afterwards, so a part month in
        one year cannot pull the average about.
        """
        stub = reader()
        rows = [{"recorded_at": "2026-01-10T00:00:00Z",
                 "consumption_kwh": 40.0},
                {"recorded_at": "2025-01-10T00:00:00Z",
                 "consumption_kwh": 10.0},
                {"recorded_at": "2025-01-11T00:00:00Z",
                 "consumption_kwh": 10.0},
                {"recorded_at": "2025-01-12T00:00:00Z",
                 "consumption_kwh": 10.0}]
        totals = stub.monthly_totals(rows, "consumption_kwh", TZ)
        # 2025's January averages 10; 2026's averages 40; January is 25.
        self.assertAlmostEqual(totals["01"], 25.0, places=3)
