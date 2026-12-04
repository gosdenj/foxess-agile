"""Run the planner over a year and see what it would have done.

This is the test that matters, and the only one that really settles the
questions: what the strategy is worth, and which tariff to be on. The
published rates are available for any past period, so a backtest is the
planner, the prices as they were, and the house's own record of what it
actually did.

It answers three questions:

* **What would the planner have saved**, against a house with no battery
  buying everything from the grid and selling what the roof made.
* **How much of that survives a bad forecast.** A perfect forecast is an
  upper bound; a forecast with an error is what actually happens.
* **When did it go wrong**, so the failure can be looked at rather than
  guessed at.
"""

from __future__ import annotations

from typing import Any

from .const import ACTION_HOLD
from .planner import apply_gate, plan, step
from .savings import baseline_cost
from .tariffs import peak_band


def baseline_p(day_slots: list[dict], load: list[float],
               pv: list[float]) -> float:
    """What the day costs with no battery at all.

    The house buys every kWh it uses that the roof did not make, at the
    import rate, and sells what the roof made beyond that at the export rate.
    Standing charges are the same either way, so they are left out.

    The baseline lives in ``savings`` because the live integration measures
    the same thing, against the same house: the number the card shows and
    the number published here have to be the same number.
    """
    import_p = [float(slot.get("import_p") or 0.0) for slot in day_slots or []]
    export_p = [float(slot.get("export_p") or 0.0) for slot in day_slots or []]
    return baseline_cost(import_p, export_p, load, pv)


def _scale(values: list[float], error: float) -> list[float]:
    """A forecast with a deliberate error in it."""
    return [max(0.0, value * (1.0 + error)) for value in values]


def _play_out(slots: list[dict], load: list[float], pv: list[float],
              result: dict[str, Any], soc_kwh: float, capacity_kwh: float,
              settings: dict[str, Any]) -> dict[str, Any]:
    """What the plan that is actually written costs when the day is played out.

    The gate patches slots after the plan has been made, so the plan's own
    totals still describe the plan that was replaced.  Measuring what the
    inverter would really have been given means playing the written slots
    forward, which is what this does.

    A slot the battery cannot cover is played as the house buying what it
    needs from the grid, because that is what happens.
    """
    params = {
        "capacity": max(0.1, float(capacity_kwh)),
        "reserve_soc": float(settings.get("reserve_soc", 30)),
        "max_soc": float(settings.get("max_soc", 95)),
        "inverter_kw": float(settings.get("inverter_kw", 5.0)),
        "degradation_p": float(settings.get("degradation_p", 1.0)),
    }
    written = result.get("slots") or []
    battery = soc_kwh
    cost_p = 0.0
    total_import = 0.0
    total_export = 0.0
    total_to_grid = 0.0
    for position, slot in enumerate(slots):
        planned = written[position] if position < len(written) else {}
        action = {"mode": planned.get("mode", ACTION_HOLD),
                  "kw": planned.get("kw", 0.0)}
        used = load[position] if position < len(load) else 0.0
        made = pv[position] if position < len(pv) else 0.0
        flows = step(battery, used, made, action, params)
        if flows is None:
            flows = {"battery": battery, "import": used, "export": 0.0,
                     "to_grid": 0.0, "charged": 0.0}
        import_price = float(slot.get("import_p") or 0.0)
        export_price = float(slot.get("export_p") or 0.0)
        cost_p += (import_price * flows["import"]
                   - export_price * flows["export"]
                   + params["degradation_p"] * flows["charged"])
        total_import += flows["import"]
        total_export += flows["export"]
        total_to_grid += flows["to_grid"]
        battery = flows["battery"]
    return {
        "slots": written,
        "cost_p": round(cost_p, 2),
        "import_kwh": round(total_import, 3),
        "export_kwh": round(total_export, 3),
        "to_grid_kwh": round(total_to_grid, 3),
        "end_soc": round(battery / params["capacity"] * 100.0, 1),
    }


def run_day(day: dict[str, Any], soc_kwh: float, capacity_kwh: float,
            settings: dict[str, Any], pv_error: float = 0.0,
            load_error: float = 0.0, trusted: bool = True) -> dict[str, Any]:
    """One day of the backtest.

    ``day`` holds the day's slots and the house's real load and sunlight for
    each of them. ``pv_error`` and ``load_error`` are the errors a forecast
    made that day would have had, as a fraction.

    ``trusted`` is whether the dump gate believes the forecast.  When it does
    not, the gate holds every dump back - including the ones the weather has
    no part in - and the plan the inverter would really have been given is
    the one that is measured and carried forward.

    This is a bound rather than a replay.  The live gate decides from a model
    learned by watching the sky, which a backtest over settled days cannot
    rebuild; ``trusted=False`` is the pessimistic end, a forecast never
    believed, and ``trusted=True`` the optimistic one.
    """
    slots = day.get("slots") or []
    load = _scale(day.get("load") or [], load_error)
    pv = _scale(day.get("pv") or [], pv_error)
    # The peak is a constraint in the shipped planner, so the backtest gives
    # it one: the plan is measured as it is actually made.
    band = set(peak_band(slots))
    result = plan(slots, load, pv, soc_kwh, capacity_kwh, settings, band)
    held = 0.0
    if not trusted:
        gated = apply_gate(result, {"veto": True},
                           float(settings.get("inverter_kw", 5.0)))
        held = float(gated.get("vetoed_kwh") or 0.0)
        result = _play_out(slots, load, pv, gated, soc_kwh, capacity_kwh,
                           settings)
    without = baseline_p(slots, load, pv)
    return {
        "day": day.get("day"),
        "baseline_p": round(without, 2),
        "planned_p": result["cost_p"],
        "saving_p": round(without - result["cost_p"], 2),
        "import_kwh": result["import_kwh"],
        "export_kwh": result["export_kwh"],
        "to_grid_kwh": result["to_grid_kwh"],
        "held_kwh": round(held, 3),
        "end_soc": result["end_soc"],
    }


def run(days: list[dict[str, Any]], capacity_kwh: float,
        settings: dict[str, Any], soc_start_kwh: float | None = None,
        pv_error: float = 0.0, load_error: float = 0.0,
        trusted: bool = True) -> dict[str, Any]:
    """The whole backtest.

    The battery carries its state of charge from one day to the next, because
    that is what the battery does.
    """
    if soc_start_kwh is None:
        soc_start_kwh = capacity_kwh * float(settings.get("reserve_soc", 30)) / 100.0
    soc = soc_start_kwh
    rows: list[dict[str, Any]] = []
    for day in days or []:
        result = run_day(day, soc, capacity_kwh, settings,
                          pv_error=pv_error, load_error=load_error,
                          trusted=trusted)
        soc = capacity_kwh * result["end_soc"] / 100.0
        rows.append(result)

    total_baseline = sum(row["baseline_p"] for row in rows)
    total_planned = sum(row["planned_p"] for row in rows)
    saving = total_baseline - total_planned
    best = max(rows, key=lambda row: row["saving_p"], default=None)
    worst = min(rows, key=lambda row: row["saving_p"], default=None)
    return {
        "days": rows,
        "baseline_p": round(total_baseline, 2),
        "planned_p": round(total_planned, 2),
        "saving_p": round(saving, 2),
        "saving_p_per_day": round(saving / len(rows), 2) if rows else 0.0,
        "import_kwh": round(sum(row["import_kwh"] for row in rows), 2),
        "export_kwh": round(sum(row["export_kwh"] for row in rows), 2),
        "to_grid_kwh": round(sum(row["to_grid_kwh"] for row in rows), 2),
        "held_kwh": round(sum(row["held_kwh"] for row in rows), 2),
        "best_day": best,
        "worst_day": worst,
        "pv_error": pv_error,
        "load_error": load_error,
        "trusted": trusted,
    }


def compare_tariffs(days_by_tariff: dict[str, list[dict[str, Any]]],
                    capacity_kwh: float, settings: dict[str, Any],
                    pv_error: float = 0.0, load_error: float = 0.0,
                    trusted: bool = True) -> dict[str, Any]:
    """Run the same days under each tariff and put them side by side.

    ``days_by_tariff`` maps a tariff name to its days. The days must be the
    same days - the same load, the same sun - or the comparison is worth
    nothing.
    """
    out: dict[str, Any] = {}
    for name, days in (days_by_tariff or {}).items():
        result = run(days, capacity_kwh, settings,
                     pv_error=pv_error, load_error=load_error,
                     trusted=trusted)
        out[name] = {
            "saving_p": result["saving_p"],
            "saving_p_per_day": result["saving_p_per_day"],
            "planned_p": result["planned_p"],
            "import_kwh": result["import_kwh"],
            "export_kwh": result["export_kwh"],
            "to_grid_kwh": result["to_grid_kwh"],
            "held_kwh": result["held_kwh"],
            "days": result["days"],
        }
    if len(out) >= 2:
        names = list(out)
        out["difference_p"] = round(out[names[0]]["saving_p"]
                                    - out[names[1]]["saving_p"], 2)
        out["difference_per_day_p"] = round(out[names[0]]["saving_p_per_day"]
                                            - out[names[1]]["saving_p_per_day"], 2)
    return out
