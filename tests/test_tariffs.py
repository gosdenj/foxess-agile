"""Tests for the tariffs: which prices apply, and when.

Octopus publishes two shapes of price series.  Agile is half-hourly - 48 rows
a day, each with its own price.  Flux is banded - a few rows a day, each
covering many hours, one of which straddles midnight.  The tariffs module
turns either of them into one price per half hour, in local time.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

tariffs = load_module("tariffs")

TZ = ZoneInfo("Europe/London")

#: A fixed morning to price against: 10:00 on 5 January 2026.
MORNING = datetime(2026, 1, 5, 10, 0, tzinfo=TZ)


def row(start, end, price):
    """One row of a price series."""
    return {"from": start, "to": end, "p_kwh": price}


def half_hourly(start, count, first_price):
    """A series of half-hourly rows, one pence apart."""
    return [row(start + timedelta(minutes=30 * index),
                start + timedelta(minutes=30 * (index + 1)),
                first_price + index)
            for index in range(count)]


class BandedTest(unittest.TestCase):
    """Telling the two shapes of series apart."""

    def test_half_hourly_rows_are_not_banded(self):
        """A row that covers half an hour is not a band."""
        series = half_hourly(MORNING, 4, 10.0)
        self.assertFalse(tariffs.is_banded(series))

    def test_a_five_hour_band_is_banded(self):
        """A row that covers five hours is a band."""
        series = [row(MORNING, MORNING + timedelta(hours=5), 12.0)]
        self.assertTrue(tariffs.is_banded(series))


class BuildSlotsTest(unittest.TestCase):
    """Turning a series into half hours with a price on each side."""

    def test_build_slots_makes_half_hourly_slots_with_a_price_on_each_side(self):
        """The next half hours, each with the import and export price of it.

        The window starts on a half-hour boundary, so the first slot is the
        half hour beginning at that boundary.
        """
        imports = half_hourly(MORNING, 4, 10.0)
        exports = half_hourly(MORNING, 4, 5.0)
        slots = tariffs.build_slots(imports, exports, MORNING, 3, TZ)

        self.assertEqual(len(slots), 3)
        self.assertEqual(slots[0]["index"], 0)
        self.assertEqual(slots[0]["start"], MORNING)
        self.assertEqual(slots[0]["end"], MORNING + timedelta(minutes=30))
        self.assertEqual(slots[1]["start"], MORNING + timedelta(minutes=30))
        self.assertEqual(slots[2]["start"], MORNING + timedelta(hours=1))
        # The import and the export sides are priced separately.
        self.assertEqual([slot["import_p"] for slot in slots], [10.0, 11.0, 12.0])
        self.assertEqual([slot["export_p"] for slot in slots], [5.0, 6.0, 7.0])

    def test_build_slots_leaves_unpublished_prices_as_none(self):
        """A half hour with no published price comes back with nothing.

        The planner leaves those slots alone rather than guessing at a price.
        """
        imports = half_hourly(MORNING, 2, 10.0)
        exports = half_hourly(MORNING, 2, 5.0)
        slots = tariffs.build_slots(imports, exports, MORNING, 4, TZ)
        self.assertIsNone(slots[2]["import_p"])
        self.assertIsNone(slots[2]["export_p"])
        self.assertEqual(len(tariffs.priced(slots)), 2)

    def test_build_slots_starts_at_the_half_hour_containing_the_start(self):
        """CONTRACT NOTE: "the next half hour" is the half hour *containing*
        the start.

        From 10:15 the first slot is the 10:00 one, which is already running;
        the contract's wording ("the next half hour") would suggest 10:30.
        """
        imports = half_hourly(MORNING, 4, 10.0)
        exports = half_hourly(MORNING, 4, 5.0)
        slots = tariffs.build_slots(imports, exports,
                                    MORNING + timedelta(minutes=15), 2, TZ)
        self.assertEqual(slots[0]["start"], MORNING)
        self.assertEqual(slots[1]["start"], MORNING + timedelta(minutes=30))

    def test_a_band_that_started_the_evening_before_prices_the_small_hours(self):
        """A band running from 22:00 yesterday still covers 03:00 today.

        The series is asked about each moment rather than being walked in
        step, so the row that began before the window is found.
        """
        yesterday = datetime(2026, 1, 4, 22, 0, tzinfo=TZ)
        morning = datetime(2026, 1, 5, 6, 0, tzinfo=TZ)
        banded = [row(yesterday, morning, 15.0)]
        slots = tariffs.build_slots(banded, banded,
                                    datetime(2026, 1, 5, 3, 0, tzinfo=TZ),
                                    3, TZ)
        self.assertEqual([slot["import_p"] for slot in slots],
                         [15.0, 15.0, 15.0])
        self.assertEqual([slot["export_p"] for slot in slots],
                         [15.0, 15.0, 15.0])

    def test_the_slots_are_half_an_hour_apart_in_real_time(self):
        """The plan is laid out along real time, not along the wall clock.

        On the night the clocks go back the hour from one to two happens
        twice, and a slot laid out on the wall clock would run an hour and
        a half from one to the next.  On the night the clocks go forward the
        hour from one to two does not happen at all, and the plan would run
        backwards.
        """
        for label, day in (("clocks forward", datetime(2026, 3, 29)),
                           ("clocks back", datetime(2026, 10, 25))):
            with self.subTest(label):
                start = datetime(day.year, day.month, day.day, tzinfo=TZ)
                series = [row(start - timedelta(days=2),
                              start + timedelta(days=3), 10.0)]
                slots = tariffs.build_slots(series, series, start, 48, TZ)
                moments = [slot["start"].astimezone(timezone.utc)
                           for slot in slots]
                self.assertEqual(len(set(moments)), len(moments))
                for index in range(len(moments) - 1):
                    gap = moments[index + 1] - moments[index]
                    self.assertEqual(gap, timedelta(minutes=30))


class TariffCodeTest(unittest.TestCase):
    """The codes the prices are fetched under."""

    def test_tariff_codes(self):
        """Each product has its own code, with the region at the end."""
        self.assertEqual(tariffs.tariff_code("flux_import", "H"),
                         "E-1R-FLUX-IMPORT-23-02-14-H")
        self.assertEqual(tariffs.tariff_code("agile_import", "H"),
                         "E-1R-AGILE-24-10-01-H")
        self.assertEqual(tariffs.tariff_code("flux_export", "H"),
                         "E-1R-FLUX-EXPORT-23-02-14-H")


class SummariseTest(unittest.TestCase):
    """What a tariff looks like, for the card."""

    def test_summarise_reports_the_kind_the_min_the_max_and_the_mean(self):
        """A half-hourly series is summarised by its shape and its range."""
        series = half_hourly(MORNING, 4, 10.0)
        summary = tariffs.summarise(series)
        self.assertEqual(summary["kind"], "half-hourly")
        self.assertEqual(summary["rows"], 4)
        self.assertEqual(summary["min"], 10.0)
        self.assertEqual(summary["max"], 13.0)
        self.assertEqual(summary["mean"], 11.5)

    def test_summarise_calls_a_band_a_band(self):
        """One row covering five hours is a band, and says so."""
        series = [row(MORNING, MORNING + timedelta(hours=5), 12.0)]
        summary = tariffs.summarise(series)
        self.assertEqual(summary["kind"], "banded")
        self.assertEqual(summary["min"], 12.0)
        self.assertEqual(summary["max"], 12.0)
        self.assertEqual(summary["mean"], 12.0)


if __name__ == "__main__":
    unittest.main()
