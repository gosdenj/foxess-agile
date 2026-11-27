"""The planner: prices, a forecast and a battery in to a plan.

The plan is a list of half hours, each with an action. It is worked out by a
dynamic program over the state of charge, because the questions it has to
answer - should this kWh be sold now, or kept for the house - are exactly the
ones a greedy rule gets wrong.

The rule it obeys is not written down anywhere: it is in the objective. A kWh
sold to the grid is worth the export rate. A kWh kept for the house is worth
the import rate it avoids. The program picks whichever is larger, slot by
slot, with the battery's state carried forward.

That is why the same planner is right on both tariffs without knowing which
one it is on. On Flux the export peak pays 30.16p, so holding midday sun for
it is worth 19.10p a kWh and the program does it. On Agile the export rate is
below the import rate at every hour, so buying to sell loses money and the
program mostly declines to buy. Nobody wrote that down; it falls out of the
prices.

The gate at the end is the opposite kind of rule. The program trusts the
forecast, and the forecast is sometimes wrong. So the dump - the one decision
that depends on the weather - is checked separately, and vetoed when the
forecast is not to be trusted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .const import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_HOLD,
    ACTION_HOLD_NO_EXPORT,
    ACTION_HOLD_NO_IMPORT,
    CHARGE_EFFICIENCY,
    DISCHARGE_EFFICIENCY,
    MAX_SLOT_OVERPROMISE,
    MIN_BIAS_SAMPLES,
    MIN_DUMP_CONFIDENCE,
    POWER_LEVELS,
)

#: Half an hour, in hours. The unit prices are per kWh, so a kWh is a kW times
#: this.
HALF_HOUR = 0.5

#: The state of charge is worked out in steps of this many kWh.
SOC_STEP = 0.01


def actions(inverter_kw: float) -> list[dict[str, Any]]:
    """Everything a slot may be asked to do.

    These are the only things the inverter can be told, so the plan is built
    out of them rather than out of an idealisation that cannot be written.
    """
    out: list[dict[str, Any]] = [
        {"mode": ACTION_HOLD, "kw": 0.0},
        {"mode": ACTION_HOLD_NO_EXPORT, "kw": 0.0},
        {"mode": ACTION_HOLD_NO_IMPORT, "kw": 0.0},
    ]
    for fraction in POWER_LEVELS:
        kw = inverter_kw * fraction
        out.append({"mode": ACTION_CHARGE, "kw": kw})
        out.append({"mode": ACTION_DISCHARGE, "kw": kw})
    return out


def _limits(action: dict[str, Any], inverter_kw: float) -> tuple[float, float]:
    """What the action allows in from, and out to, the grid, in kW."""
    mode = action["mode"]
    if mode in (ACTION_DISCHARGE, ACTION_HOLD_NO_IMPORT):
        import_kw = 0.0
    else:
        import_kw = inverter_kw
    if mode == ACTION_HOLD_NO_EXPORT:
        export_kw = 0.0
    else:
        export_kw = inverter_kw
    return import_kw, export_kw


def step(b_in: float, load: float, pv: float, action: dict[str, Any],
         params: dict[str, Any]) -> dict[str, float] | None:
    """One half hour of one action.

    Returns the flows, or None when the action cannot be carried out - a house
    left without power is not a plan, so an action that cannot cover the load
    is refused rather than quietly importing.

    The order of events is the inverter's: the sun charges the battery, the
    grid charges it if it is told to, the battery serves the house, and what
    is left over goes to the grid.
    """
    eta_c = CHARGE_EFFICIENCY
    eta_d = DISCHARGE_EFFICIENCY
    capacity = params["capacity"]
    floor = capacity * params["reserve_soc"] / 100.0
    ceiling = capacity * params["max_soc"] / 100.0
    inverter_kw = params["inverter_kw"]
    mode = action["mode"]
    kw = action.get("kw", 0.0)
    import_kw, export_kw = _limits(action, inverter_kw)

    battery = b_in

    # The sun charges the battery first.
    headroom = max(0.0, ceiling - battery)
    pv_to_battery = min(max(0.0, pv), headroom / eta_c)
    battery += eta_c * pv_to_battery
    pv_left = max(0.0, pv) - pv_to_battery

    # Then the grid, if this is a charging half hour.
    grid_charge = 0.0
    if mode == ACTION_CHARGE:
        room = max(0.0, (ceiling - battery) / eta_c)
        grid_charge = min(kw * HALF_HOUR, room)
        battery += eta_c * grid_charge

    # The battery serves the house, and it serves it down to the floor.
    # Below the floor the inverter stops discharging - that is what
    # ``minSocOnGrid`` means - and the grid takes over the house instead.
    #
    # This has to be modelled here as well as in the program over the states
    # of charge, because the two have to agree: when the program thought the
    # battery stopped at the floor and the plan let it serve the house all
    # the way down, the program was working from a state of charge the
    # battery was never going to be in, and it sold energy it should have
    # kept.
    #
    # A battery that is *already* below the floor - because it was left
    # there, or because the inverter's own floor is lower - serves what it
    # has, because it cannot un-cross the floor and a battery that stops
    # with the house in the dark helps nobody.
    if battery >= floor:
        usable = battery - floor
    else:
        usable = battery
    to_load = min(usable, max(0.0, load))
    battery -= to_load
    load_left = max(0.0, load) - to_load

    # What the battery could not serve comes from the grid, within the cap.
    spare_import = max(0.0, import_kw * HALF_HOUR - grid_charge)
    grid_cover = min(load_left, spare_import)
    load_left -= grid_cover
    if load_left > 1e-6:
        return None

    # Surplus sun goes to the grid, and so does what the battery is told to
    # discharge.
    export = 0.0
    to_grid = 0.0
    if export_kw > 0:
        export = min(pv_left, export_kw * HALF_HOUR)
        pv_left -= export
    if mode == ACTION_DISCHARGE:
        room = max(0.0, battery - floor) / eta_d
        to_grid = min(kw * HALF_HOUR, room)
        # The battery loses what it exported and the loss on the way out.
        battery -= to_grid * eta_d
        export += to_grid
    export = min(export, export_kw * HALF_HOUR) if export_kw > 0 else 0.0

    return {
        "battery": battery,
        "import": grid_charge + grid_cover,
        "export": export,
        "to_grid": to_grid,
        "charged": grid_charge + pv_to_battery,
    }


def _soc_levels(params: dict[str, Any]) -> tuple[list[float], float]:
    """The state of charge levels the program works on, in kWh.

    The levels run from empty to the ceiling, **not** from the reserve to
    the ceiling.  The battery serves the house whatever the reserve says, so
    a plan that spends the energy on the house leaves the battery below the
    reserve - and if the program had no states down there it would clamp
    them away, quietly inventing energy that is not there.  With the levels
    clamped, the program believed it had more energy than it did and sold
    some of it.

    The reserve is still a floor on **discharging**: the program never asks
    for energy to be pushed into the grid from below the reserve.  That is
    enforced in :func:`step`.
    """
    capacity = params["capacity"]
    low = 0.0
    high = capacity * params["max_soc"] / 100.0
    if high <= low:
        return [0.0], 1.0
    count = max(1, int(round((high - low) / SOC_STEP)))
    stride = (high - low) / count
    return [low + index * stride for index in range(count + 1)], stride


def _nearest(levels: list[float], value: float, stride: float) -> int:
    """The index of the level closest to a value."""
    if not levels:
        return 0
    low = levels[0]
    index = int(round((value - low) / stride)) if stride > 0 else 0
    return max(0, min(len(levels) - 1, index))


def plan(slots: list[dict], load_kwh: list[float], pv_kwh: list[float],
         soc_kwh: float, capacity_kwh: float,
         settings: dict[str, Any]) -> dict[str, Any]:
    """The plan for the given half hours.

    ``slots`` are the priced half hours, ``load_kwh`` and ``pv_kwh`` the
    predicted load and sunlight for each, ``soc_kwh`` the state of charge now
    and ``capacity_kwh`` the usable capacity.

    Everything returned is in the units the card and the writer want: kWh for
    energy, pence for money.
    """
    params = {
        "capacity": max(0.1, float(capacity_kwh)),
        "reserve_soc": float(settings.get("reserve_soc", 30)),
        "max_soc": float(settings.get("max_soc", 95)),
        "inverter_kw": float(settings.get("inverter_kw", 5.0)),
        "degradation_p": float(settings.get("degradation_p", 1.0)),
    }
    levels, stride = _soc_levels(params)
    choices = actions(params["inverter_kw"])

    infinity = float("inf")
    count = len(levels)
    costs = [infinity] * count
    came_from: list[list[tuple[int, int] | None]] = [
        [None] * count for _ in slots]
    start_index = _nearest(levels, soc_kwh, stride)
    costs[start_index] = 0.0

    for position, slot in enumerate(slots):
        load = load_kwh[position] if position < len(load_kwh) else 0.0
        pv = pv_kwh[position] if position < len(pv_kwh) else 0.0
        import_price = float(slot.get("import_p") or 0.0)
        export_price = float(slot.get("export_p") or 0.0)
        following = [infinity] * count
        for index, current in enumerate(costs):
            if current == infinity:
                continue
            battery = levels[index]
            for choice_index, action in enumerate(choices):
                flows = step(battery, load, pv, action, params)
                if flows is None:
                    continue
                cost = (current
                        + import_price * flows["import"]
                        - export_price * flows["export"]
                        + params["degradation_p"] * flows["charged"])
                where = _nearest(levels, flows["battery"], stride)
                if cost < following[where]:
                    following[where] = cost
                    came_from[position][where] = (index, choice_index)
        costs = following

    # The energy left in the battery at the end of the window is worth
    # something: it will serve the house tomorrow, and the best it can be
    # worth is the cheapest price in this window. Without this, the planner
    # has no reason to hold anything back and will sell the lot in the last
    # dear half hour it can reach.
    prices = [float(slot.get("import_p") or 0.0) for slot in slots]
    floor_price = max(0.0, min(prices)) if prices else 0.0
    reserve_kwh = params["capacity"] * params["reserve_soc"] / 100.0

    def _total(index: int) -> float:
        """The cost of ending the window in this state."""
        leftover = max(0.0, levels[index] - reserve_kwh)
        return costs[index] - leftover * DISCHARGE_EFFICIENCY * floor_price

    # The cheapest way to be at the end of the window.
    final = min(range(count), key=_total) \
        if any(cost != infinity for cost in costs) else start_index
    if costs[final] == infinity:
        final = start_index

    # Walk it back.
    chosen: list[dict[str, Any]] = [None] * len(slots)  # type: ignore[list-item]
    index = final
    for position in range(len(slots) - 1, -1, -1):
        step_back = came_from[position][index]
        if step_back is None:
            chosen[position] = {"action": choices[0], "battery": levels[index]}
            continue
        previous, choice_index = step_back
        chosen[position] = {"action": choices[choice_index],
                            "battery": levels[previous]}
        index = previous

    # And play it forward again to collect the flows.
    out_slots: list[dict[str, Any]] = []
    battery = soc_kwh
    total_import = 0.0
    total_export = 0.0
    total_charged = 0.0
    total_to_grid = 0.0
    cost_p = 0.0
    for position, slot in enumerate(slots):
        action = chosen[position]["action"]
        load = load_kwh[position] if position < len(load_kwh) else 0.0
        pv = pv_kwh[position] if position < len(pv_kwh) else 0.0
        flows = step(battery, load, pv, action, params)
        if flows is None:
            flows = {"battery": battery, "import": 0.0, "export": 0.0,
                     "to_grid": 0.0, "charged": 0.0}
        import_price = float(slot.get("import_p") or 0.0)
        export_price = float(slot.get("export_p") or 0.0)
        cost_p += (import_price * flows["import"]
                   - export_price * flows["export"]
                   + params["degradation_p"] * flows["charged"])

        # What this slot gains over simply following the house. The writer
        # needs this: when there are more windows than the inverter will take,
        # the ones that gain least are the ones folded away.
        hold = step(battery, load, pv, {"mode": ACTION_HOLD, "kw": 0.0}, params)
        if hold is None:
            hold = {"import": load, "export": 0.0, "charged": 0.0}
        hold_cost = (import_price * hold["import"]
                     - export_price * hold["export"]
                     + params["degradation_p"] * hold["charged"])
        gain = hold_cost - (import_price * flows["import"]
                            - export_price * flows["export"]
                            + params["degradation_p"] * flows["charged"])
        total_import += flows["import"]
        total_export += flows["export"]
        total_charged += flows["charged"]
        total_to_grid += flows["to_grid"]
        import_kw, export_kw = _limits(action, params["inverter_kw"])
        out_slots.append({
            "index": slot.get("index", position),
            "start": slot.get("start"),
            "end": slot.get("end"),
            "mode": action["mode"],
            "kw": round(action.get("kw", 0.0), 3),
            "import_p": import_price,
            "export_p": export_price,
            "soc_start": round(battery / params["capacity"] * 100.0, 1),
            "soc_end": round(flows["battery"] / params["capacity"] * 100.0, 1),
            "import_kwh": round(flows["import"], 4),
            "export_kwh": round(flows["export"], 4),
            "to_grid_kwh": round(flows["to_grid"], 4),
            "charged_kwh": round(flows["charged"], 4),
            "import_limit_w": int(import_kw * 1000),
            "export_limit_w": int(export_kw * 1000),
            "fd_soc": int(round(flows["battery"] / params["capacity"] * 100.0)),
            "gain_p": round(gain, 4),
        })
        battery = flows["battery"]

    return {
        "slots": out_slots,
        "cost_p": round(cost_p, 2),
        "import_kwh": round(total_import, 3),
        "export_kwh": round(total_export, 3),
        "charged_kwh": round(total_charged, 3),
        "to_grid_kwh": round(total_to_grid, 3),
        "import_cost_p": round(sum(
            slot["import_p"] * slot["import_kwh"] for slot in out_slots), 2),
        "export_revenue_p": round(sum(
            slot["export_p"] * slot["export_kwh"] for slot in out_slots), 2),
        "end_soc": round(battery / params["capacity"] * 100.0, 1),
    }


# --- the gate ----------------------------------------------------------------


def evaluate_dump(result: dict[str, Any], confidence: dict[str, Any],
                  surplus_kwh: float,
                  trust: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the plan wants to dump, and whether it should.

    ``surplus_kwh`` is the sunlight the forecast says will be left over after
    the house has had its share - the energy there would be to sell.  It is
    the surplus at the hours the dump would happen, not over the whole day:
    a sunny morning does not make a cloudy export window safe.

    ``trust`` is what the forecast has been doing at those hours.  A forecast
    that has been promising more sun than the sky delivers at that half hour
    is not one to sell on, however good it has been elsewhere.
    """
    dumped = sum(slot.get("to_grid_kwh", 0.0) for slot in result.get("slots", []))
    score = float(confidence.get("score", 0.0))
    samples = int(confidence.get("samples", 0))
    dump_factor = float(confidence.get("dump_factor", 1.0))
    trust = trust or {}
    ratio = float(trust.get("ratio", 0.0))
    trust_samples = int(trust.get("samples", 0))

    if dumped <= 0.01:
        return {
            "decision": "no dump",
            "dump_kwh": 0.0,
            "surplus_kwh": round(surplus_kwh, 2),
            "confidence": score,
            "reason": "the plan keeps the energy at home",
            "veto": False,
        }
    if samples == 0:
        return {
            "decision": "held back",
            "dump_kwh": 0.0,
            "surplus_kwh": round(surplus_kwh, 2),
            "confidence": score,
            "reason": "the forecast has not been checked against reality yet",
            "veto": True,
        }
    if score < MIN_DUMP_CONFIDENCE * dump_factor:
        return {
            "decision": "held back",
            "dump_kwh": 0.0,
            "surplus_kwh": round(surplus_kwh, 2),
            "confidence": score,
            "reason": (f"the forecast is {score:.0%} trusted, which is not "
                       f"enough to sell on its word"),
            "veto": True,
        }
    if trust_samples >= MIN_BIAS_SAMPLES and ratio < -MAX_SLOT_OVERPROMISE:
        return {
            "decision": "held back",
            "dump_kwh": 0.0,
            "surplus_kwh": round(surplus_kwh, 2),
            "confidence": score,
            "reason": (f"the forecast has been promising {-ratio:.0%} more "
                       f"sun than the sky delivers at that hour"),
            "veto": True,
        }
    if surplus_kwh <= 0.05:
        return {
            "decision": "held back",
            "dump_kwh": 0.0,
            "surplus_kwh": round(surplus_kwh, 2),
            "confidence": score,
            "reason": "the forecast does not promise enough sun to dump",
            "veto": True,
        }
    return {
        "decision": "dump",
        "dump_kwh": round(dumped, 2),
        "surplus_kwh": round(surplus_kwh, 2),
        "confidence": score,
        "reason": (f"{dumped:.1f} kWh into the grid, and the forecast is "
                   f"{score:.0%} trusted"),
        "veto": False,
    }


def apply_gate(result: dict[str, Any], dump: dict[str, Any]) -> dict[str, Any]:
    """Apply the gate's decision to the plan.

    A veto turns every slot that was sending battery energy to the grid into
    a slot that keeps it. Holding the energy is never much worse than selling
    it on a forecast that may be wrong, and it avoids having to buy it back
    at the peak.
    """
    if not dump.get("veto"):
        return result
    changed = 0
    for slot in result.get("slots", []):
        if slot.get("to_grid_kwh", 0.0) > 0.01:
            slot["mode"] = ACTION_HOLD_NO_EXPORT
            slot["kw"] = 0.0
            slot["export_limit_w"] = 0
            slot["to_grid_kwh"] = 0.0
            changed += 1
    if changed:
        result = dict(result)
        result["vetoed_slots"] = changed
    return result


def describe(slot: dict[str, Any]) -> str:
    """A slot's action, in words, for the card."""
    mode = slot.get("mode")
    kw = slot.get("kw", 0.0)
    if mode == ACTION_CHARGE:
        return f"charging at {kw:.1f} kW"
    if mode == ACTION_DISCHARGE:
        return f"discharging at {kw:.1f} kW"
    if mode == ACTION_HOLD_NO_EXPORT:
        return "holding, not exporting"
    if mode == ACTION_HOLD_NO_IMPORT:
        return "not importing"
    return "following the house"


def next_action(slots: list[dict], now: datetime) -> dict[str, Any] | None:
    """The slot that is running now, or the next one."""
    for slot in slots or []:
        start = slot.get("start")
        if not start:
            continue
        if start <= now < (slot.get("end") or start):
            return slot
    for slot in slots or []:
        start = slot.get("start")
        if start and start > now:
            return slot
    return None
