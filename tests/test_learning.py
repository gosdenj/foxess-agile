"""Tests for the learning models: the house's habits and the sky's accuracy.

The four models in ``learning.py`` are simple by design - a coefficient and an
array each, updated by an explicit rule - so that what they have learned can
be read and argued with.  These tests pin the rules down: how fast the load
profile moves, how an outlier is treated, how the scale follows a change of
habit, how the forecast's accuracy is scored, and how a dump that lost money
is remembered.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

learning = load_module("learning")

TZ = ZoneInfo("Europe/London")

#: A slot in the middle of the day, and the moment it belongs to.
NOON_SLOT = 24
NOON = datetime(2026, 1, 5, 12, 0, tzinfo=TZ)


def slot(index, kwh):
    """One observation of one half hour."""
    return {"slot": index, "kwh": kwh}


class FreshModelTest(unittest.TestCase):
    """A model that has learned nothing."""

    def test_a_fresh_model_has_learned_nothing(self):
        """Every profile is empty and the confidence is zero.

        A fresh install must never dump on the strength of a forecast it
        knows nothing about, so the score starts at zero.
        """
        state = learning.new_state()
        self.assertEqual(state["load"], [0.0] * 48)
        self.assertEqual(state["load_seen"], [0] * 48)
        self.assertEqual(state["scale"], 1.0)
        self.assertEqual(state["realisation"], 1.0)
        self.assertEqual(state["dump_score"], 0.0)
        confidence = learning.confidence(state)
        self.assertEqual(confidence["score"], 0.0)
        self.assertEqual(confidence["samples"], 0)
        # No dumps at all is not evidence either way, so the bar is neutral.
        self.assertEqual(confidence["dump_factor"], 1.0)


class LoadProfileTest(unittest.TestCase):
    """The profile of what the house uses, half hour by half hour."""

    def test_repeated_observations_move_the_profile_towards_the_observation(self):
        """Feeding the same observation moves the profile towards it.

        The profile starts on 2.0 kWh and is fed 1.0 kWh twenty times.  Each
        observation moves it 15 % of the way, so the profile ends up just
        above 1.0 kWh - close to what it is told, but not there.
        """
        state = learning.new_state()
        learning.update_load(state, [slot(NOON_SLOT, 2.0)])
        for _ in range(20):
            learning.update_load(state, [slot(NOON_SLOT, 1.0)])
        learned = state["load"][NOON_SLOT]
        self.assertEqual(state["load_seen"][NOON_SLOT], 21)
        self.assertGreater(learned, 1.0)
        self.assertLess(learned, 1.5)
        # 1.0 + (2.0 - 1.0) x 0.85 ** 20
        self.assertAlmostEqual(learned, 1.0 + 0.85 ** 20, places=6)

    def test_an_outlier_moves_the_profile_less_than_a_normal_observation(self):
        """Someone ran the oven: the odd observation is folded in slowly.

        Both profiles are on 1.0 kWh.  The normal observation of 1.5 kWh
        moves the profile 15 % of the way (0.075 kWh); the outlier of
        3.5 kWh - more than three times the profile - moves it 2 % of the way
        (0.05 kWh).
        """
        normal = learning.new_state()
        learning.update_load(normal, [slot(NOON_SLOT, 1.0)])
        outlier = learning.new_state()
        learning.update_load(outlier, [slot(NOON_SLOT, 1.0)])

        learning.update_load(normal, [slot(NOON_SLOT, 1.5)])
        learning.update_load(outlier, [slot(NOON_SLOT, 3.5)])

        normal_move = normal["load"][NOON_SLOT] - 1.0
        outlier_move = outlier["load"][NOON_SLOT] - 1.0
        self.assertAlmostEqual(normal_move, 0.15 * 0.5, places=6)
        self.assertAlmostEqual(outlier_move, 0.02 * 2.5, places=6)
        self.assertLess(outlier_move, normal_move)


class ScaleTest(unittest.TestCase):
    """The daily total: a change of habit."""

    def test_update_scale_moves_the_scale_towards_the_ratio(self):
        """A day twice the profile's total puts the scale at two.

        The first day sets the scale outright, because there is nothing to
        compare it with; after that the scale moves a fifth of the way
        towards each new ratio.
        """
        state = learning.new_state()
        learning.update_scale(state, 20.0, 10.0)
        self.assertEqual(state["scale"], 2.0)
        self.assertEqual(state["scale_seen"], 1)
        self.assertEqual(state["days"], 1)

        learning.update_scale(state, 30.0, 10.0)
        # 2.0 + 0.2 x (3.0 - 2.0)
        self.assertAlmostEqual(state["scale"], 2.2, places=6)

    def test_load_forecast_scales_the_profile(self):
        """The forecast is the profile, multiplied by the scale."""
        state = learning.new_state()
        learning.update_load(state, [slot(NOON_SLOT, 0.8)])
        learning.update_scale(state, 20.0, 10.0)
        forecast = learning.load_forecast(state, [{"start": NOON}], TZ)
        self.assertEqual(forecast, [1.6])


class MonthlyScaleTest(unittest.TestCase):
    """The house's level in each calendar month."""

    def test_the_monthly_total_is_remembered(self):
        """What the history says a January day adds up to."""
        state = learning.new_state()
        learning.update_monthly(state, {"01": 21.0, "08": 14.0})
        self.assertAlmostEqual(state["monthly"]["01"], 21.0, places=3)
        self.assertAlmostEqual(state["monthly"]["08"], 14.0, places=3)

    def test_a_nonsense_total_is_ignored(self):
        state = learning.new_state()
        learning.update_monthly(state, {"01": "quite a lot", "02": -5.0,
                                        "03": 0.0})
        self.assertEqual(state["monthly"], {})

    def test_the_month_sets_the_level_and_the_profile_the_shape(self):
        """A January day adds up to the January total.

        The profile says when the house uses energy; the month says how
        much of it there is.  So the forecast for a half hour is the
        profile's share of the day times the day's total.
        """
        state = learning.new_state()
        learning.update_load(state, [slot(NOON_SLOT, 0.8)])
        learning.update_monthly(state, {"01": 21.0})
        # The profile's total is 0.8, so January's factor is 21 / 0.8.
        forecast = learning.load_forecast(state, [{"start": NOON}], TZ)
        self.assertAlmostEqual(forecast[0], 21.0, places=3)

    def test_a_month_with_no_total_falls_back_to_the_scale(self):
        """Without a history for that month, the old behaviour stands."""
        state = learning.new_state()
        learning.update_load(state, [slot(NOON_SLOT, 0.8)])
        learning.update_scale(state, 20.0, 10.0)
        learning.update_monthly(state, {"08": 14.0})
        forecast = learning.load_forecast(state, [{"start": NOON}], TZ)
        self.assertEqual(forecast, [1.6])

    def test_the_month_follows_the_slot(self):
        """A July slot gets July's total, not January's."""
        state = learning.new_state()
        learning.update_load(state, [slot(NOON_SLOT, 0.8)])
        learning.update_monthly(state, {"01": 21.0, "07": 14.0})
        january = learning.load_forecast(
            state, [{"start": datetime(2026, 1, 5, 12, 0, tzinfo=TZ)}], TZ)
        july = learning.load_forecast(
            state, [{"start": datetime(2026, 7, 5, 12, 0, tzinfo=TZ)}], TZ)
        self.assertAlmostEqual(january[0], 21.0, places=3)
        self.assertAlmostEqual(july[0], 14.0, places=3)


class ForecastAccuracyTest(unittest.TestCase):
    """How much the sunlight forecast can be trusted."""

    def test_a_forecast_that_overestimates_halves_the_realisation(self):
        """Ten forecast, five delivered: the realisation moves to a half.

        The forecast was twice what the sky delivered, so the model believes
        half of what it is told, and the confidence collapses.
        """
        state = learning.new_state()
        learning.update_pv(state, {0: 10.0}, {0: 5.0})
        self.assertEqual(state["realisation"], 0.5)
        self.assertEqual(state["realisation_seen"], 1)
        confidence = learning.confidence(state)
        self.assertLess(confidence["score"], 0.5)
        self.assertEqual(confidence["realisation"], 0.5)

    def test_a_perfect_forecast_is_only_trusted_once_there_are_samples(self):
        """Ten forecast, ten delivered: right so far, but not yet believed.

        The score is scaled by the number of samples, so one good day is not
        enough - seven are.
        """
        state = learning.new_state()
        learning.update_pv(state, {0: 10.0}, {0: 10.0})
        confidence = learning.confidence(state)
        self.assertEqual(state["realisation"], 1.0)
        self.assertEqual(confidence["samples"], 1)
        self.assertLess(confidence["score"], 0.5)

        for _ in range(6):
            learning.update_pv(state, {0: 10.0}, {0: 10.0})
        confidence = learning.confidence(state)
        self.assertEqual(confidence["samples"], 7)
        self.assertGreater(confidence["score"], 0.9)

    def test_pv_forecast_applies_the_learned_bias(self):
        """The per-slot bias corrects the forecast for that half hour.

        Ten forecast and six delivered is four kWh of bias against the slot,
        and the next forecast for it is four kWh lower.
        """
        state = learning.new_state()
        learning.update_pv(state, {NOON_SLOT: 10.0}, {NOON_SLOT: 6.0})
        forecast = learning.pv_forecast(state, [10.0], [{"start": NOON}], TZ)
        self.assertEqual(forecast, [6.0])

    def test_a_forecast_that_has_been_stored_still_teaches_the_bias(self):
        """A forecast that has been through storage has string keys.

        The forecast is remembered in the model and read back from Home
        Assistant's storage, and JSON has no other kind of key.  A forecast
        looked up by number against string keys finds nothing, and the bias
        would never be learned.
        """
        state = learning.new_state()
        learning.update_pv(state, {"24": 10.0}, {NOON_SLOT: 6.0})
        self.assertLess(state["pv_bias"][NOON_SLOT], 0.0)
        self.assertEqual(state["pv_bias_seen"][NOON_SLOT], 1)


class DumpOutcomeTest(unittest.TestCase):
    """Did the last dump pay?"""

    def test_a_dump_that_lost_money_makes_the_next_one_harder(self):
        """A dump that lost money is remembered, and makes the next one harder.

        Paying -100p for 10 kWh is -10p a kWh.  The score starts at zero and
        goes below it, and the dump factor - how much confidence the next
        dump has to beat - rises with it.
        """
        state = learning.new_state()
        learning.update_dump(state, -100.0, 10.0)
        self.assertLess(state["dump_score"], 0.0)
        self.assertEqual(state["dump_score"], -10.0)
        confidence = learning.confidence(state)
        self.assertGreater(confidence["dump_factor"], 1.0)

        # A later dump that paid brings the score back towards zero, and the
        # bar with it, but does not clear it in one step.
        learning.update_dump(state, 5.0, 10.0)
        self.assertLess(state["dump_score"], 0.0)
        self.assertGreater(state["dump_score"], -10.0)
        self.assertLess(learning.confidence(state)["dump_factor"],
                        confidence["dump_factor"])

    def test_a_dump_that_paid_makes_the_next_one_easier(self):
        """A dump that paid lowers the bar, down to a floor."""
        state = learning.new_state()
        learning.update_dump(state, 100.0, 10.0)
        self.assertGreater(state["dump_score"], 0.0)
        self.assertLess(learning.confidence(state)["dump_factor"], 1.0)

        # A run of paying dumps cannot remove the check altogether.
        learning.update_dump(state, 1000.0, 10.0)
        self.assertGreaterEqual(learning.confidence(state)["dump_factor"], 0.5)


class SlotTrustTest(unittest.TestCase):
    """What the forecast has been doing at one half hour."""

    def test_an_hour_that_over_promises_is_not_trusted(self):
        """The bias is what the forecast gets wrong, over the forecast.

        Ten forecast, six delivered: the forecast has been promising 40 % more
        sun than the sky gives at that hour, and the ratio says so.
        """
        state = learning.new_state()
        for _ in range(5):
            learning.update_pv(state, {NOON_SLOT: 10.0}, {NOON_SLOT: 6.0})
        trust = learning.slot_trust(state, [0], [{"start": NOON}], [10.0], TZ)
        self.assertEqual(trust["slots"], 1)
        self.assertGreaterEqual(trust["samples"], 5)
        self.assertLess(trust["ratio"], -0.35)
        self.assertLess(trust["ratio"], 0.0)

    def test_an_hour_the_forecast_gets_right_is_trusted(self):
        """A forecast that delivers what it promised has a bias of nothing."""
        state = learning.new_state()
        for _ in range(5):
            learning.update_pv(state, {NOON_SLOT: 10.0}, {NOON_SLOT: 10.0})
        trust = learning.slot_trust(state, [0], [{"start": NOON}], [10.0], TZ)
        self.assertAlmostEqual(trust["ratio"], 0.0, places=6)

    def test_an_hour_that_has_never_been_checked_is_neutral(self):
        """No samples means no opinion, not a bad one."""
        state = learning.new_state()
        trust = learning.slot_trust(state, [0], [{"start": NOON}], [10.0], TZ)
        self.assertEqual(trust["slots"], 0)
        self.assertEqual(trust["samples"], 0)
        self.assertEqual(trust["ratio"], 0.0)

    def test_a_dark_hour_is_not_counted(self):
        """There is nothing to over-promise about in the dark."""
        state = learning.new_state()
        for _ in range(5):
            learning.update_pv(state, {NOON_SLOT: 10.0}, {NOON_SLOT: 6.0})
        trust = learning.slot_trust(state, [0], [{"start": NOON}], [0.0], TZ)
        self.assertEqual(trust["slots"], 0)


class ClockSlotTest(unittest.TestCase):
    """Which half hour of the day a moment falls in."""

    def test_clock_slot_numbers_the_half_hours_of_the_day(self):
        """Midnight is 0, half past midnight is 1, noon is 24, half past
        eleven at night is 47."""
        cases = [
            (datetime(2026, 1, 5, 0, 0, tzinfo=TZ), 0),
            (datetime(2026, 1, 5, 0, 30, tzinfo=TZ), 1),
            (datetime(2026, 1, 5, 12, 0, tzinfo=TZ), 24),
            (datetime(2026, 1, 5, 23, 30, tzinfo=TZ), 47),
        ]
        for moment, expected in cases:
            with self.subTest(moment=moment):
                self.assertEqual(learning.clock_slot(moment, TZ), expected)


if __name__ == "__main__":
    unittest.main()


class UnitsTest(unittest.TestCase):
    """The units of the load model.

    The profile says when the house uses energy; the month says how much.
    Both have to be in the same units - kilowatt hours of the house's own
    use - or the forecast is a fiction with a number attached to it.
    """

    def test_the_forecast_adds_up_to_the_month(self):
        """A January day adds up to January's typical day."""
        state = learning.new_state()
        for index in range(48):
            learning.update_load(state, [slot(index, 0.4)])
        learning.update_monthly(state, {"01": 21.0})
        slots = [{"start": datetime(2026, 1, 5, 0, 0, tzinfo=TZ)
                  + timedelta(minutes=30 * index)}
                 for index in range(48)]
        forecast = learning.load_forecast(state, slots, TZ)
        self.assertAlmostEqual(sum(forecast), 21.0, places=3)

    def test_the_profile_only_counts_the_half_hours_it_knows(self):
        """A half hour with no observation has no shape."""
        state = learning.new_state()
        learning.update_load(state, [slot(NOON_SLOT, 0.8)])
        shape = learning.profile_shape(state)
        self.assertIsNone(shape[3])
        self.assertEqual(shape[NOON_SLOT], 0.8)
        self.assertAlmostEqual(learning.profile_total(state), 0.8, places=3)

    def test_the_scale_is_a_day_against_the_month(self):
        """The scale is how much the house is using against its norm."""
        state = learning.new_state()
        learning.update_scale(state, 21.0, 20.0)
        self.assertAlmostEqual(state["scale"], 1.05, places=3)

    def test_a_scale_measured_against_the_wrong_thing_is_not_used(self):
        """The scale needs a reference to be measured against."""
        state = learning.new_state()
        learning.update_scale(state, 21.0, 0.0)
        self.assertEqual(state["scale"], 1.0)
        self.assertEqual(state["scale_seen"], 0)

    def test_the_scale_moves_towards_the_new_ratio(self):
        """A change of habit is noticed and carried forward."""
        state = learning.new_state()
        learning.update_scale(state, 20.0, 10.0)
        self.assertAlmostEqual(state["scale"], 2.0, places=3)
        learning.update_scale(state, 10.0, 10.0)
        self.assertAlmostEqual(state["scale"], 1.8, places=3)
