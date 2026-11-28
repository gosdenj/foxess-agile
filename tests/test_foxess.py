"""Tests for the FoxESS client: the production report and the read-back.

The production report is what the solar forecast is calibrated against, so
its shape matters: one value per day of the month, positionally, with the
first value being the first of the month.  These tests use a stubbed
transport - no test in this repository touches the network.
"""

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

foxess = load_module("foxess_api")


class StubFoxESS(foxess.FoxESS):
    """A client whose transport is a dict of answers."""

    def __init__(self, answers: dict) -> None:
        super().__init__(api_key="key", device_sn="SN123")
        self.answers = answers
        self.calls: list[dict] = []

    def request(self, path: str, body: dict | None = None,
                params: dict | None = None) -> dict:
        """Answer from the stub, and remember what was asked."""
        self.calls.append({"path": path, "body": body})
        if path not in self.answers:
            raise foxess.FoxESSError(40257, "no answer for that path", "")
        return {"errno": 0, "msg": "success", "result": self.answers[path]}


def report(values: list) -> list:
    """A production report carrying one variable."""
    return [{"variable": foxess.PV_TOTAL_VARIABLE, "values": values}]


class ReportValuesTest(unittest.TestCase):
    """Finding one variable's values in a report."""

    def test_the_values_of_the_asked_for_variable_are_found(self):
        """The entries come back in order, each with a name."""
        values = foxess._report_values(report([1.0, 2.0]),
                                      foxess.PV_TOTAL_VARIABLE)
        self.assertEqual(values, [1.0, 2.0])

    def test_a_variable_that_is_not_there_is_an_empty_list(self):
        """Asking for something the report does not carry."""
        self.assertEqual(foxess._report_values(report([1.0]), "something"),
                         [])

    def test_a_report_that_is_not_a_report_is_an_empty_list(self):
        """A null result is a valid answer, not a crash."""
        self.assertEqual(foxess._report_values(None, "anything"), [])
        self.assertEqual(foxess._report_values([{"nothing": 1}], "anything"), [])


class DailyPvTest(unittest.TestCase):
    """The array's production, day by day."""

    def test_the_values_are_the_days_of_the_month(self):
        """One value per day, positionally, from the first of the month."""
        device = StubFoxESS({
            "/op/v0/device/report/query": report([2.5, 3.5, 0.0, 1.0, 0.0]),
        })
        days = device.daily_pv(2026, 11)
        self.assertEqual(days, {"2026-11-01": 2.5, "2026-11-02": 3.5,
                                "2026-11-04": 1.0})

    def test_a_day_with_nothing_in_it_is_left_out(self):
        """Zero means "nothing was made", not "the day was not read".

        Either way a zero is not a measurement, so it is not fitted against.
        """
        device = StubFoxESS({
            "/op/v0/device/report/query": report([0.0, 0.0]),
        })
        self.assertEqual(device.daily_pv(2026, 11), {})

    def test_more_values_than_days_in_the_month_are_ignored(self):
        """A short February is not padded out with invented days."""
        device = StubFoxESS({
            "/op/v0/device/report/query": report([1.0] * 30),
        })
        days = device.daily_pv(2026, 2)
        self.assertEqual(len(days), 28)
        self.assertNotIn("2026-02-29", days)

    def test_the_history_covers_the_months_asked_for(self):
        """Two months back, and the months before that."""
        device = StubFoxESS({
            "/op/v0/device/report/query": report([1.0, 2.0]),
        })
        history = device.pv_history(months=2, today=date(2026, 11, 15))
        self.assertEqual(history, {"2026-11-01": 1.0, "2026-11-02": 2.0,
                                   "2026-10-01": 1.0, "2026-10-02": 2.0})
        self.assertEqual(len(device.calls), 2)

    def test_a_month_the_device_will_not_report_does_not_stop_the_others(self):
        """One bad month is not a reason to give up on the rest."""
        class OneBadMonth(StubFoxESS):
            def request(self, path, body=None, params=None):
                if body and body.get("month") == 10:
                    raise foxess.FoxESSError(40257, "no report", "")
                return super().request(path, body, params)

        device = OneBadMonth({
            "/op/v0/device/report/query": report([1.0, 2.0]),
        })
        history = device.pv_history(months=2, today=date(2026, 11, 15))
        self.assertEqual(history, {"2026-11-01": 1.0, "2026-11-02": 2.0})


class HourlyReportTest(unittest.TestCase):
    """The day's hourly report, for any of the device's variables."""

    def test_several_variables_come_back_in_one_report(self):
        """The load and the yield are asked for together, not one at a time."""
        device = StubFoxESS({
            "/op/v0/device/report/query": [
                {"variable": foxess.PV_TOTAL_VARIABLE, "values": [1.0, 2.0]},
                {"variable": "loads", "values": [0.5, 0.6]},
            ],
        })
        report = device.hourly_report(date(2026, 11, 26),
                                      [foxess.PV_TOTAL_VARIABLE, "loads"])
        self.assertEqual(report[foxess.PV_TOTAL_VARIABLE], {0: 1.0, 1: 2.0})
        self.assertEqual(report["loads"], {0: 0.5, 1: 0.6})
        self.assertEqual(len(device.calls), 1)

    def test_a_variable_the_device_does_not_report_is_empty(self):
        """Asking for something it does not have is not a crash."""
        device = StubFoxESS({
            "/op/v0/device/report/query": [
                {"variable": foxess.PV_TOTAL_VARIABLE, "values": [1.0]},
            ],
        })
        report = device.hourly_report(date(2026, 11, 26),
                                      [foxess.PV_TOTAL_VARIABLE, "loads"])
        self.assertEqual(report["loads"], {})

    def test_the_hourly_pv_is_the_same_report(self):
        """The array's yield is one variable of the day's report."""
        device = StubFoxESS({
            "/op/v0/device/report/query": [
                {"variable": foxess.PV_TOTAL_VARIABLE, "values": [1.0, 2.0]},
            ],
        })
        hours = device.hourly_pv(2026, 11, 26)
        self.assertEqual(hours, {0: 1.0, 1: 2.0})


if __name__ == "__main__":
    unittest.main()


class DailyReportTest(unittest.TestCase):
    """The device's own daily registers, for the house and the sun."""

    def test_the_values_are_the_days_of_the_month(self):
        """One value per day, positionally, from the first of the month."""
        device = StubFoxESS({
            "/op/v0/device/report/query": [
                {"variable": foxess.LOADS_VARIABLE, "values": [18.4, 19.0]},
                {"variable": foxess.PV_TOTAL_VARIABLE, "values": [1.0, 2.0]},
            ],
        })
        report = device.daily_report(date(2026, 11, 1),
                                     [foxess.LOADS_VARIABLE,
                                      foxess.PV_TOTAL_VARIABLE])
        self.assertEqual(report[foxess.LOADS_VARIABLE], {1: 18.4, 2: 19.0})
        self.assertEqual(report[foxess.PV_TOTAL_VARIABLE], {1: 1.0, 2: 2.0})

    def test_a_day_with_nothing_in_it_is_still_a_day(self):
        """Zero is a measurement of nothing, and is kept as one.

        The daily register is a total, not a shape, so a zero is left where
        it is rather than being treated as a missing day.
        """
        device = StubFoxESS({
            "/op/v0/device/report/query": [
                {"variable": foxess.LOADS_VARIABLE, "values": [18.4, 0.0]},
            ],
        })
        report = device.daily_report(date(2026, 11, 1),
                                     [foxess.LOADS_VARIABLE])
        self.assertEqual(report[foxess.LOADS_VARIABLE], {1: 18.4, 2: 0.0})

    def test_the_report_asks_for_the_whole_month(self):
        """The day field does not cut the month short."""
        device = StubFoxESS({
            "/op/v0/device/report/query": [
                {"variable": foxess.LOADS_VARIABLE, "values": [1.0] * 30},
            ],
        })
        device.daily_report(date(2026, 11, 1), [foxess.LOADS_VARIABLE])
        body = device.calls[0]["body"]
        self.assertEqual(body["dimension"], "month")
        self.assertEqual(body["day"], 31)
