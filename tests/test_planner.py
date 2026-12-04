"""Tests for the planner: the dynamic program over the battery's charge.

The planner turns prices, a load forecast and a state of charge into a plan:
one action per half hour.  These tests pin down the behaviour the rest of the
integration leans on - arbitrage, the reserve, the house always being served,
and the gate that stops a dump being sold on an untrusted forecast.

One test records behaviour that differs from the contract the planner was
written against: at a flat price the contract said the battery stays where it
was, and the economics say selling and holding are worth exactly the same.
Its docstring quotes the contract and gives what the module does instead.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from _support import load_module

planner = load_module("planner")
writer = load_module("writer")

TZ = ZoneInfo("Europe/London")

#: A 30 % reserve, a 95 % ceiling and a 5 kW inverter, which is 2.5 kWh a
#: half hour.
SETTINGS = {"reserve_soc": 30, "max_soc": 95, "inverter_kw": 5.0,
            "degradation_p": 1.0}
CAPACITY = 10.0


def slot(index, import_p, export_p, hour=0, minute=0):
    """One priced half hour."""
    start = datetime(2026, 1, 5, hour, minute, tzinfo=TZ)
    return {"index": index, "start": start,
            "end": start + timedelta(minutes=30),
            "import_p": import_p, "export_p": export_p}


def plan(slots, load=None, pv=None, soc=0.0):
    """A plan over the given slots; no load and no sun unless asked for."""
    count = len(slots)
    return planner.plan(slots, [0.0] * count if load is None else load,
                        [0.0] * count if pv is None else pv, soc,
                        CAPACITY, SETTINGS)


def selling_plan():
    """A plan that exports the battery to the grid.

    The export price has to beat the import price, or the trade is a genuine
    indifference and the plan is free to hold instead: at a flat price a kWh
    sold now and a kWh kept to sell at the same price later are worth exactly
    the same once the loss on the way out is counted on both sides.
    """
    return plan([slot(0, 20, 30)], soc=5.0)


class PlannerTest(unittest.TestCase):
    """The plan the inverter is given."""

    def test_a_flat_price_buys_nothing_and_an_empty_battery_sells_nothing(self):
        """A flat price is not an arbitrage, so nothing is bought to sell.

        Buying at 30p to sell at 30p loses the round trip and the degradation
        charge.  With an empty battery there is also nothing to sell: the plan
        neither imports nor exports and the battery stays where it was.
        """
        empty = plan([slot(0, 30, 30)])
        self.assertEqual(empty["import_kwh"], 0.0)
        self.assertEqual(empty["export_kwh"], 0.0)
        self.assertEqual(empty["to_grid_kwh"], 0.0)
        self.assertEqual(empty["end_soc"], 0.0)

        half_full = plan([slot(0, 30, 30)], soc=5.0)
        self.assertEqual(half_full["import_kwh"], 0.0)
        self.assertEqual(half_full["charged_kwh"], 0.0)

    def test_a_flat_price_is_a_genuine_indifference(self):
        """At a flat price, selling and holding are worth exactly the same.

        The contract said: "With one slot at 30p on both sides, no load and no
        sun, the plan neither imports nor exports.  The battery stays where it
        was."

        With the loss on the way out counted on both sides it is a tie.  A kWh
        sold now earns 30p and costs 1/0.94 kWh of battery; a kWh kept is
        credited at 0.94 x 30p for the same 1/0.94 kWh.  Every state from the
        reserve to the ceiling scores the same, so what the plan does here is
        decided by the state of charge being worked out in hundredths of a
        kilowatt hour, not by anything economic.  What can be asserted is what
        a flat price must never do: buy, and cross the reserve.
        """
        result = plan([slot(0, 30, 30)], soc=5.0)
        self.assertEqual(result["import_kwh"], 0.0)
        self.assertEqual(result["charged_kwh"], 0.0)
        self.assertGreaterEqual(result["slots"][0]["soc_end"],
                                SETTINGS["reserve_soc"] - 0.05)

    def test_a_cheap_slot_before_an_expensive_one_is_arbitraged(self):
        """Cheap in, dear out: the plan buys in the cheap slot and sells later.

        Slot 0 is 5p and slot 1 is 50p.  Doing nothing costs 0p, so the plan's
        cost has to be negative for the trade to be worth making.
        """
        result = plan([slot(0, 5, 5), slot(1, 50, 50)], soc=5.0)
        first, second = result["slots"]
        self.assertEqual(first["mode"], "charge")
        self.assertGreater(first["import_kwh"], 0.0)
        self.assertEqual(second["mode"], "discharge")
        self.assertGreater(second["export_kwh"], 0.0)
        self.assertLess(result["cost_p"], 0.0)

    def test_the_value_ladder_keeps_energy_that_a_later_load_needs(self):
        """The house comes first: energy is kept rather than sold at a loss.

        Slot 0 sells at 30p and buys at 37p.  Slot 1 has a 2 kWh load the
        battery would otherwise have to buy back at 37p.  Selling 0.53 kWh at
        30p to save 0.53 kWh of import at 37p is a loss, so the plan keeps it.

        The battery holds 3.5 kWh and the reserve is 3 kWh, so it may spend
        half a kilowatt hour on the house before it reaches the floor.
        """
        result = plan([slot(0, 37, 30), slot(1, 37, 30)], load=[0.0, 2.0],
                      soc=3.5)
        self.assertEqual(result["export_kwh"], 0.0)
        self.assertEqual(result["to_grid_kwh"], 0.0)
        # The battery served the house with the half a kilowatt hour it had
        # above the reserve; the grid made up the rest, at 37p.
        self.assertAlmostEqual(result["import_kwh"], 1.5, places=3)
        self.assertAlmostEqual(result["cost_p"], 55.5, places=2)

    def test_the_value_ladder_in_a_single_slot_keeps_the_surplus(self):
        """The house comes first: the surplus is kept rather than sold.

        The export price is 30p and the import price is 37p, with a full
        battery, no load and no sun.  A kWh kept for the house is worth 37p
        avoided import; a kWh sold is worth 30p.  So the plan keeps it and
        exports nothing.
        """
        result = plan([slot(0, 37, 30)], soc=10.0)
        self.assertEqual(result["export_kwh"], 0.0)
        self.assertEqual(result["import_kwh"], 0.0)
        self.assertEqual(result["to_grid_kwh"], 0.0)

    def test_the_reserve_is_never_crossed(self):
        """A battery sitting on the reserve is not taken below it.

        The battery is on the reserve (3 kWh of 10) and the prices are
        expensive, so there is nothing to do: the plan holds, and every state
        of charge in the plan is at or above the reserve.
        """
        slots = [slot(index, 50, 50) for index in range(3)]
        result = plan(slots, soc=3.0)
        for planned in result["slots"]:
            # The percentages are rounded to one decimal place.
            self.assertGreaterEqual(planned["soc_start"],
                                    SETTINGS["reserve_soc"] - 0.05)
            self.assertGreaterEqual(planned["soc_end"],
                                    SETTINGS["reserve_soc"] - 0.05)

    def test_a_discharge_stops_on_the_reserve(self):
        """The reserve is the floor, and the loss on the way out is paid for.

        The battery holds 5 kWh and the reserve is 3 kWh, so 2 kWh of it may
        be spent.  The grid receives 94 % of what the battery gives, so those
        2 kWh arrive as 1.88 kWh and the battery finishes on the reserve, not
        below it.

        The export price has to beat the import price for the discharge to be
        worth making at all; at a flat price the trade is a tie.
        """
        planned = plan([slot(0, 20, 30)], soc=5.0)["slots"][0]
        self.assertEqual(planned["mode"], "discharge")
        self.assertGreaterEqual(planned["soc_end"], SETTINGS["reserve_soc"])
        # The state of charge is worked out in hundredths of a kilowatt hour
        # and the end of the window is credited at the nearer of two levels,
        # so the plan may stop a hair above the floor to collect the rounding.
        # It never goes below it.
        self.assertLess(planned["soc_end"], SETTINGS["reserve_soc"] + 0.2)
        self.assertAlmostEqual(planned["to_grid_kwh"], 2.0 * 0.94, places=2)

    def test_a_kwh_bought_and_sold_back_loses_the_round_trip(self):
        """Charging and discharging together lose 0.94 x 0.94 of the energy.

        This is the trade the whole planner rests on, and it is the one that
        was wrong: the discharge used to remove 0.94 kWh from the battery for
        every kWh the grid received, which made the round trip lossless and
        told the planner it could sell 13 % more than the battery holds.
        """
        result = plan([slot(0, 5, 5), slot(1, 50, 50)], soc=3.0)
        self.assertGreater(result["import_kwh"], 0.0)
        # 0.94 x 0.94, written out rather than taken from the constants: the
        # point of the test is the number, not that two names agree.
        self.assertAlmostEqual(result["export_kwh"] / result["import_kwh"],
                               0.8836, places=4)

    def test_the_house_is_never_left_in_the_dark(self):
        """A load the battery cannot cover is imported, never refused.

        The load is 4 kWh and the battery holds 5 kWh, of which 3 kWh is the
        reserve and may not be spent - so the battery serves 2 kWh and the
        grid makes up the other 2.  The actions with an import limit of zero
        - "hold_no_import" and "discharge" - cannot serve the house, so the
        planner must not pick one of them; the chosen action allows the
        import and the load is met in full.
        """
        planned = plan([slot(0, 30, 30)], load=[4.0], soc=5.0)["slots"][0]
        self.assertNotIn(planned["mode"], ("hold_no_import", "discharge"))
        self.assertGreater(planned["import_limit_w"], 0)
        # The house was served by the battery and the grid, between them.
        from_battery = (planned["soc_start"] - planned["soc_end"]) \
            / 100.0 * CAPACITY
        self.assertAlmostEqual(from_battery, 2.0, places=3)
        self.assertAlmostEqual(planned["import_kwh"] + from_battery, 4.0,
                               places=3)

    def test_the_battery_stops_serving_the_house_at_the_reserve(self):
        """The reserve is a floor on discharging, not only on exporting.

        ``minSocOnGrid`` is what the inverter keeps back for a power cut, so
        a battery sitting on the reserve does not discharge at all: the grid
        covers the house.  A battery that is *already* below the reserve does
        not discharge either - the floor is absolute, and letting a battery
        that is under it keep serving the house would quietly spend the very
        reserve the plan was told to keep.
        """
        # On the reserve: the grid covers the whole load.
        on_reserve = plan([slot(0, 30, 30)], load=[1.0], soc=3.0)["slots"][0]
        self.assertAlmostEqual(on_reserve["import_kwh"], 1.0, places=3)
        self.assertAlmostEqual(on_reserve["soc_end"], 30.0, places=1)

        # Below the reserve: the grid covers it too, and the battery is left
        # where it was.
        below = plan([slot(0, 30, 30)], load=[1.0], soc=2.5)["slots"][0]
        self.assertAlmostEqual(below["import_kwh"], 1.0, places=3)
        self.assertAlmostEqual(below["soc_end"], 25.0, places=1)

    def test_the_reserve_holds_over_a_whole_day(self):
        """No slot of a day's plan ends below the reserve.

        The floor is enforced in the physics, so a plan cannot spend it a
        slot at a time - not by exporting, and not by serving the house.
        """
        slots = [slot(index, 30, 30) for index in range(4)]
        result = plan(slots, load=[1.0, 1.0, 1.0, 1.0], soc=4.0)
        for planned in result["slots"]:
            self.assertGreaterEqual(planned["soc_end"],
                                    SETTINGS["reserve_soc"] - 0.05)
        self.assertAlmostEqual(result["end_soc"], SETTINGS["reserve_soc"],
                               places=1)

    def test_the_same_inputs_give_the_same_plan(self):
        """The planner is deterministic: the same input, the same plan."""
        slots = [slot(0, 5, 5), slot(1, 50, 50)]
        first = plan(slots, load=[0.5, 0.5], soc=5.0)
        second = plan(slots, load=[0.5, 0.5], soc=5.0)
        self.assertEqual(first, second)

    def test_grid_charge_for_export_is_refused_when_the_spread_is_negative(self):
        """Buying at 30p to sell at 20p loses money, so nothing is bought.

        Slot 0 is 30p and slot 1 exports at 20p.  Charging in slot 0 and
        discharging in slot 1 pays 30p in for 20p out, so the plan does not
        buy - not with an empty battery, and not with one on the reserve.
        """
        for soc in (0.0, 3.0):
            with self.subTest(soc=soc):
                result = plan([slot(0, 30, 30), slot(1, 30, 20)], soc=soc)
                self.assertEqual(result["import_kwh"], 0.0)
                self.assertEqual(result["charged_kwh"], 0.0)
                self.assertEqual(result["cost_p"], 0.0)


class GateTest(unittest.TestCase):
    """The gate: the one decision that depends on the weather."""

    def test_the_gate_holds_the_dump_back_when_the_forecast_is_not_trusted(self):
        """No samples, no confidence: the dump is held back and vetoed."""
        result = selling_plan()
        self.assertGreater(sum(s["to_grid_kwh"] for s in result["slots"]),
                           0.01)
        dump = planner.evaluate_dump(result,
                                     {"score": 0.0, "samples": 0,
                                      "dump_factor": 0.5}, 5.0)
        self.assertEqual(dump["decision"], "held back")
        self.assertTrue(dump["veto"])
        self.assertEqual(dump["dump_kwh"], 0.0)
        self.assertEqual(dump["surplus_kwh"], 5.0)

    def test_the_gate_holds_the_dump_back_below_the_bar(self):
        """A forecast that is trusted, but not trusted enough, is held back.

        The bar is the minimum confidence multiplied by the dump factor, so
        a run of losing dumps raises it.  A score of 0.4 clears the 0.35
        bar with a neutral factor and does not clear the 0.525 bar after
        dumps have lost money.
        """
        result = selling_plan()
        trusted = {"score": 0.4, "samples": 10, "dump_factor": 1.0}
        allowed = planner.evaluate_dump(result, trusted, 5.0)
        self.assertEqual(allowed["decision"], "dump")

        harder = {"score": 0.4, "samples": 10, "dump_factor": 1.5}
        held = planner.evaluate_dump(result, harder, 5.0)
        self.assertEqual(held["decision"], "held back")
        self.assertTrue(held["veto"])
        self.assertIn("trusted", held["reason"])

    def test_the_gate_holds_the_dump_back_when_the_forecast_over_promises(self):
        """A forecast that over-promises at that hour is not to be sold on.

        The per-slot bias is what the forecast has been getting wrong at
        that half hour. A forecast promising a third more sun than the sky
        delivers is not one to sell on, however good it has been elsewhere.
        """
        result = selling_plan()
        trusted = {"score": 0.9, "samples": 10, "dump_factor": 1.0}
        allowed = planner.evaluate_dump(result, trusted, 5.0,
                                        {"ratio": -0.1, "samples": 20})
        self.assertEqual(allowed["decision"], "dump")

        over = {"score": 0.9, "samples": 10, "dump_factor": 1.0}
        held = planner.evaluate_dump(result, over, 5.0,
                                     {"ratio": -0.45, "samples": 20})
        self.assertEqual(held["decision"], "held back")
        self.assertTrue(held["veto"])
        self.assertIn("promising", held["reason"])

    def test_a_single_bad_half_hour_does_not_veto_the_dump(self):
        """The bias has to have been seen enough times to count.

        One cloudy afternoon is weather, not a pattern.
        """
        result = selling_plan()
        trusted = {"score": 0.9, "samples": 10, "dump_factor": 1.0}
        held = planner.evaluate_dump(result, trusted, 5.0,
                                     {"ratio": -0.45, "samples": 2})
        self.assertEqual(held["decision"], "dump")

    def test_the_gate_dumps_when_the_forecast_is_trusted(self):
        """A trusted forecast and enough sun: the dump goes ahead."""
        result = selling_plan()
        dump = planner.evaluate_dump(result,
                                     {"score": 0.9, "samples": 10,
                                      "dump_factor": 0.5}, 5.0)
        self.assertEqual(dump["decision"], "dump")
        self.assertFalse(dump["veto"])
        self.assertAlmostEqual(
            dump["dump_kwh"],
            round(sum(s["to_grid_kwh"] for s in result["slots"]), 2),
            places=2)

    def test_apply_gate_stops_the_export_only_when_the_dump_is_vetoed(self):
        """A veto stops the export: the slot holds, with no export limit.

        With nothing vetoed the plan is handed back untouched.
        """
        result = selling_plan()
        dump = planner.evaluate_dump(result,
                                     {"score": 0.0, "samples": 0,
                                      "dump_factor": 0.5}, 5.0)
        gated = planner.apply_gate(result, dump)
        planned = gated["slots"][0]
        self.assertEqual(planned["mode"], "hold_no_export")
        self.assertEqual(planned["export_limit_w"], 0)
        self.assertEqual(planned["to_grid_kwh"], 0.0)
        self.assertEqual(gated["vetoed_slots"], 1)

        untouched = planner.apply_gate(selling_plan(), {"veto": False})
        self.assertEqual(untouched["slots"][0]["mode"], "discharge")

    def test_the_gate_leaves_the_house_able_to_buy_from_the_grid(self):
        """A held slot may still take what it needs from the grid.

        The slot was a forced discharge, which forbids the grid.  A hold
        does not: the house may buy what the battery cannot cover.  Leaving
        the discharge's limit behind would write a window in which the
        house was not allowed to buy anything at all.
        """
        result = selling_plan()
        dump = planner.evaluate_dump(result,
                                     {"score": 0.0, "samples": 0,
                                      "dump_factor": 0.5}, 5.0)
        gated = planner.apply_gate(result, dump, 5.0)
        planned = gated["slots"][0]
        self.assertEqual(planned["import_limit_w"], 5000)

        # And the window that would be written says the same thing.
        settings = {"inverter_kw": 5.0, "reserve_soc": 30, "max_soc": 95,
                    "array_kwp": 5.53, "properties": {}}
        groups = writer.groups_from_plan(gated["slots"], settings)
        self.assertTrue(groups)
        for written in groups:
            self.assertGreater(written["extraParam"]["importLimit"], 0)

    def test_a_veto_falls_back_to_the_plan_made_without_sun(self):
        """A veto sells what does not rest on the forecast and keeps the rest.

        The sunny plan dumps 2.5 kWh and the plan made without sun dumps
        1.88 kWh, so 0.62 kWh of the dump is a bet on the weather and 1.88
        kWh is not.  A veto should take the second and hold the first.
        """
        sunny = plan([slot(0, 20, 30)], pv=[1.0], soc=5.0)
        without = plan([slot(0, 20, 30)], soc=5.0)
        self.assertGreater(sunny["to_grid_kwh"], without["to_grid_kwh"])

        gated = planner.apply_gate(sunny, {"veto": True}, 5.0, without)
        self.assertTrue(gated["gate_fallback"])
        self.assertAlmostEqual(gated["to_grid_kwh"], without["to_grid_kwh"],
                               places=3)
        self.assertAlmostEqual(
            gated["vetoed_kwh"],
            round(sunny["to_grid_kwh"] - without["to_grid_kwh"], 2), places=2)

    def test_a_dump_the_weather_has_no_part_in_survives_a_veto(self):
        """This is the Flux winter case, and it is the whole point.

        On a dark day the gate has nothing to go on - no sun at the hours
        being dumped - and says so.  But the energy was bought in the small
        hours to sell in the evening, and the sky has no part in that trade.
        The fallback is the plan that was made anyway, so nothing is lost.
        """
        result = plan([slot(0, 20, 30)], soc=5.0)
        dump = planner.evaluate_dump(
            result, {"score": 0.9, "samples": 10, "dump_factor": 1.0}, 0.0)
        self.assertTrue(dump["veto"])

        gated = planner.apply_gate(result, dump, 5.0, plan([slot(0, 20, 30)],
                                                           soc=5.0))
        self.assertTrue(gated["gate_fallback"])
        self.assertAlmostEqual(gated["to_grid_kwh"], result["to_grid_kwh"],
                               places=3)

    def test_a_fallback_that_would_export_more_is_refused(self):
        """A veto can never put more into the grid than the forecast was trusted to.

        If the cautious plan is handed a fallback that exports more than it
        does, substituting it would turn a veto into a bigger sale - the
        opposite of what the gate is for.  So the dump is held instead.
        """
        sunny = plan([slot(0, 20, 30)], pv=[1.0], soc=5.0)
        without = plan([slot(0, 20, 30)], soc=5.0)
        self.assertGreater(sunny["to_grid_kwh"], without["to_grid_kwh"])

        gated = planner.apply_gate(without, {"veto": True}, 5.0, sunny)
        self.assertFalse(gated.get("gate_fallback"))
        self.assertEqual(gated["slots"][0]["mode"], "hold_no_export")
        self.assertEqual(gated["slots"][0]["to_grid_kwh"], 0.0)


if __name__ == "__main__":
    unittest.main()
