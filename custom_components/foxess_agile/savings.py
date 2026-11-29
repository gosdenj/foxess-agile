"""What the battery has actually earned, and what the plan says it will.

There are two savings here, and they are not the same thing.

**The realised saving** is what the battery actually earned.  It is the
difference between two bills for the same day: what the house would have paid
with no battery at all, and what it actually paid.  Both are measured over
the same hours and at the same prices, and both include the sun the house
made and sold.  It settles a day or two later, because the meter's own
readings arrive late - and it can be negative, because a battery that filled
at the wrong price and emptied at a worse one lost money.

**The projected saving** is what the plan on screen is worth against doing
nothing.  It uses the forecast rather than the meter's readings, so it is
available at once, and it moves as the plan moves.

Both are measured against the same baseline, and that baseline is defined
once, here, so the number the card shows and the number the backtest
publishes are the same number and cannot drift apart.

**The baseline is the house with no battery.**  The roof still makes what it
makes: the house serves its own use from the sun, buys the shortfall from
the grid at the import rate, and sells what is left over at the export rate.
A house whose roof covered part of its use did not buy that part from the
grid, and the baseline has to say so.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

#: The periods the running totals are kept for.
PERIODS = ("day", "week", "month", "year", "total")


def baseline_cost(import_p: list[float], export_p: list[float],
                  load: list[float], pv: list[float]) -> float:
    """What the period costs with no battery at all, in pence.

    The house serves its own use from the sun first, buys the shortfall at
    the import rate, and sells what the sun made beyond its use at the export
    rate.  The standing charge is the same either way, so it is left out.
    """
    total = 0.0
    for index in range(len(load)):
        used = float(load[index])
        made = float(pv[index]) if index < len(pv) else 0.0
        price_in = float(import_p[index]) if index < len(import_p) else 0.0
        price_out = float(export_p[index]) if index < len(export_p) else 0.0
        if made < used:
            total += price_in * (used - made)
        else:
            total -= price_out * (made - used)
    return total


def actual_cost(import_p: list[float], export_p: list[float],
                imported: list[float], exported: list[float]) -> float:
    """What the period actually cost, in pence.

    This is the meter's own reading: what came off the grid, at the import
    rate, less what went back to it, at the export rate.
    """
    total = 0.0
    for index in range(len(imported)):
        price_in = float(import_p[index]) if index < len(import_p) else 0.0
        price_out = float(export_p[index]) if index < len(export_p) else 0.0
        total += price_in * float(imported[index])
        total -= price_out * (float(exported[index]) if index < len(exported)
                              else 0.0)
    return total


def settled_saving(hours: list[dict[str, Any]]) -> float:
    """The saving of a day, from the measured figures, in pence.

    Each hour carries the import and export prices, the house's own use, the
    sun's yield, what came off the grid and what went back to it.  The
    battery's own losses are in the meter's readings already - the house
    bought the extra kilowatt hours - so nothing is taken off again here.
    """
    import_p = [float(hour.get("import_p") or 0.0) for hour in hours]
    export_p = [float(hour.get("export_p") or 0.0) for hour in hours]
    load = [float(hour.get("load") or 0.0) for hour in hours]
    pv = [float(hour.get("pv") or 0.0) for hour in hours]
    imported = [float(hour.get("imported") or 0.0) for hour in hours]
    exported = [float(hour.get("exported") or 0.0) for hour in hours]
    without = baseline_cost(import_p, export_p, load, pv)
    with_battery = actual_cost(import_p, export_p, imported, exported)
    return without - with_battery


def projected_saving(import_p: list[float], export_p: list[float],
                     load: list[float], pv: list[float],
                     plan_cost_p: float) -> float:
    """What the plan is worth against doing nothing, in pence.

    The forecast says what the house will use and what the sun will make;
    the baseline is that house without a battery; the plan's own cost is
    what the house will pay with one.
    """
    return baseline_cost(import_p, export_p, load, pv) - float(plan_cost_p)


def period_totals(days: dict[str, float], today: date) -> dict[str, float]:
    """The totals for the day, the week, the month, the year and the run.

    The week is the calendar week, starting on Monday, which is how the
    money is reckoned.  The year is the calendar year, so it agrees with a
    bill.
    """
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    year_start = today.replace(month=1, day=1)
    out = {period: 0.0 for period in PERIODS}
    for day, value in (days or {}).items():
        try:
            when = date.fromisoformat(str(day))
        except ValueError:
            continue
        amount = float(value)
        out["total"] += amount
        if when == today:
            out["day"] += amount
        if when >= week_start:
            out["week"] += amount
        if when >= month_start:
            out["month"] += amount
        if when >= year_start:
            out["year"] += amount
    return out


def accumulate(days: dict[str, float], day: str, value: float) -> dict[str, float]:
    """Add a day's saving to the record, and give the record back.

    A day is only ever counted once: settling the same day twice would
    count it twice, and a day whose figure changed after it was settled
    would move the total backwards.
    """
    days = dict(days or {})
    if day in days:
        return days
    days[day] = float(value)
    return days


__all__ = ["PERIODS", "accumulate", "actual_cost", "baseline_cost",
           "period_totals", "projected_saving", "settled_saving"]
