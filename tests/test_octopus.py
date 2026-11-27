"""Tests for the Octopus client: the meter readings.

The sign of a reading depends on the meter.  A meter with one register
reports the export as a negative consumption; a meter with two registers has
a register of its own, and its export readings come back positive on that
register.  Getting this wrong means the export is either invisible or
doubled, and both are silent.

These tests use stubbed rows - no test in this repository touches the
network.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

octopus = load_module("octopus_api")


def row(start, end, kwh):
    """One meter's reading."""
    return {"interval_start": start, "interval_end": end, "consumption": kwh}


#: A day of half hours.
def day_rows(values, start="2026-11-26T00:00:00Z"):
    """A day's readings, one per half hour, from a list of values."""
    from datetime import datetime, timedelta
    first = datetime.fromisoformat(start.replace("Z", "+00:00"))
    out = []
    for index, value in enumerate(values):
        out.append(row(
            first + timedelta(minutes=30 * index),
            first + timedelta(minutes=30 * (index + 1)),
            value,
        ))
    return out


class ReadingsTest(unittest.TestCase):
    """Which readings are the import, and which are the export."""

    def test_the_import_is_the_positive_readings(self):
        """On a meter with two registers the import is positive."""
        rows = day_rows([1.0, 0.5, 0.25])
        readings = octopus.Octopus._readings(rows)
        self.assertEqual([r["kwh"] for r in readings], [1.0, 0.5, 0.25])

    def test_the_export_register_is_positive(self):
        """A meter with two registers has a register of its own."""
        rows = day_rows([0.0, 0.0, 0.4])
        readings = octopus.Octopus._readings(rows, "export")
        self.assertEqual([r["kwh"] for r in readings], [0.4])

    def test_a_single_register_meter_reports_the_export_as_negative(self):
        """One register, and the export comes back the other way up."""
        rows = day_rows([1.0, -0.4, 0.0])
        readings = octopus.Octopus._readings(rows, "export")
        self.assertEqual([r["kwh"] for r in readings], [0.4])

    def test_the_import_never_includes_a_negative_reading(self):
        """A negative reading is export, not import."""
        rows = day_rows([1.0, -0.4, 0.0])
        readings = octopus.Octopus._readings(rows)
        self.assertEqual([r["kwh"] for r in readings], [1.0])

    def test_the_same_period_twice_is_counted_once(self):
        """The API repeats a page at the boundary.

        Counting a period twice would double the energy, and the house would
        look twice as big as it is.
        """
        rows = day_rows([1.0, 0.5])
        readings = octopus.Octopus._readings(rows + rows)
        self.assertEqual(len(readings), 2)
        self.assertEqual(sum(r["kwh"] for r in readings), 1.5)

    def test_the_readings_are_in_order(self):
        """Out of order in, out of order out, would break the day."""
        rows = day_rows([1.0, 0.5, 0.25])
        readings = octopus.Octopus._readings(list(reversed(rows)))
        self.assertEqual([r["kwh"] for r in readings], [1.0, 0.5, 0.25])

    def test_a_row_that_cannot_be_read_is_left_out(self):
        """A broken row is skipped, not a crash."""
        rows = day_rows([1.0, 0.5])
        rows.append({"interval_start": "not a time", "interval_end": None,
                     "consumption": 9.0})
        rows.append({"consumption": 1.0})
        readings = octopus.Octopus._readings(rows)
        self.assertEqual(len(readings), 2)


if __name__ == "__main__":
    unittest.main()
