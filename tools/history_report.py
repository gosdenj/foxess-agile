#!/usr/bin/env python3
"""Read the house's own history and say what it shows.

The integration can be pointed at a Supabase database holding two years of
solar production and household consumption.  This script does the reading and
prints the result, so the history can be looked at before it is trusted with
anything.

The history is **optional**.  Without it the integration learns the
house's level from the inverter's own register, and everything else works
the same way.

    python3 tools/history_report.py \
        --url https://xxxx.supabase.co \
        --key "$SUPABASE_KEY" \
        --table solar_readings \
        --time-column recorded_at \
        --production-column production_kwh \
        --consumption-column consumption_kwh

The key is read from the environment as well, so it need not appear in the
shell's history.
"""

from __future__ import annotations

import argparse
import os
import sys
import types
import importlib.util
import pathlib
from datetime import date, timedelta
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "foxess_agile"


def load(name: str):
    """Load one module of the integration without importing Home Assistant.

    The integration's package imports Home Assistant, which is not installed
    here, so the module is loaded from its file and its relative imports are
    resolved against a stand-in package.
    """
    package = sys.modules.get("foxess_agile")
    if package is None:
        package = types.ModuleType("foxess_agile")
        package.__path__ = [str(PACKAGE)]
        sys.modules["foxess_agile"] = package
    key = f"foxess_agile.{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, PACKAGE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


def monthly_totals(daily: dict[str, float]) -> dict[str, tuple[float, int]]:
    """The total of each month, with the number of days that had a reading."""
    months: dict[str, list[float]] = {}
    for day, value in (daily or {}).items():
        months.setdefault(day[:7], []).append(float(value))
    return {month: (sum(values), len(values))
            for month, values in sorted(months.items())}


def weekday_means(daily: dict[str, float]) -> list[tuple[int, float, int]]:
    """The average use on each day of the week, Monday first."""
    totals: dict[int, float] = {}
    counts: dict[int, int] = {}
    for day, value in (daily or {}).items():
        try:
            weekday = date.fromisoformat(day).weekday()
        except ValueError:
            continue
        totals[weekday] = totals.get(weekday, 0.0) + float(value)
        counts[weekday] = counts.get(weekday, 0) + 1
    return [(weekday, totals[weekday] / counts[weekday], counts[weekday])
            for weekday in sorted(totals) if counts.get(weekday)]


def main() -> int:
    """Read the history and print what it says."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("SUPABASE_URL", ""),
                        help="the Supabase project's URL")
    parser.add_argument("--key", default=os.environ.get("SUPABASE_KEY", ""),
                        help="the API key; read from SUPABASE_KEY by default")
    parser.add_argument("--table", default=os.environ.get("SUPABASE_TABLE", ""),
                        help="the table the readings are in")
    parser.add_argument("--time-column", default="recorded_at")
    parser.add_argument("--production-column", default="production_kwh")
    parser.add_argument("--consumption-column", default="consumption_kwh")
    parser.add_argument("--timezone", default="Europe/London")
    parser.add_argument("--years", type=float, default=2.0,
                        help="how many years back to read")
    args = parser.parse_args()

    history = load("history")
    reader = history.History(
        url=args.url, key=args.key, table=args.table,
        time_column=args.time_column,
        production_column=args.production_column,
        consumption_column=args.consumption_column,
        timezone_name=args.timezone,
    )
    if not reader.configured:
        print("The history needs a URL, a key and a table name.\n"
              "Give them on the command line or in SUPABASE_URL, "
              "SUPABASE_KEY and SUPABASE_TABLE.", file=sys.stderr)
        return 2

    tz = ZoneInfo(args.timezone)
    today = date.today()
    since = today - timedelta(days=int(round(args.years * 365.25)))
    print(f"Reading {reader.table} from {since} to {today} ...", flush=True)
    try:
        rows = reader.fetch_all(since, today)
    except history.HistoryError as exc:
        print(f"The history could not be read: {exc}", file=sys.stderr)
        return 1
    if not rows:
        print("There were no rows in that window.")
        return 0

    print(f"{len(rows)} rows.")
    granularity = reader.granularity(rows, tz)
    print(f"Each row is {'a day' if granularity == 'day' else 'a half hour'}.")

    # The rows are stamped at local midnight, so they are read in local time:
    # a row stamped 23:00 UTC is the day the house actually used the energy.
    consumption = reader.daily(rows, reader.consumption_column, tz)
    production = reader.daily(rows, reader.production_column, tz)

    used_by_month = monthly_totals(consumption)
    made_by_month = monthly_totals(production)
    months = sorted(set(used_by_month) | set(made_by_month))
    print("\nMonthly totals")
    print(f"{'month':<9} {'days':>5} {'used (kWh)':>12} {'a day':>8} "
          f"{'made (kWh)':>12} {'a day':>8}")
    for month in months:
        used_total, used_days = used_by_month.get(month, (0.0, 0))
        made_total, made_days = made_by_month.get(month, (0.0, 0))
        used_avg = used_total / used_days if used_days else 0.0
        made_avg = made_total / made_days if made_days else 0.0
        print(f"{month:<9} {used_days:>5} {used_total:>12.1f} {used_avg:>8.1f} "
              f"{made_total:>12.1f} {made_avg:>8.1f}")

    used_total = sum(consumption.values())
    made_total = sum(production.values())
    days = len(set(consumption) | set(production))
    print(f"\nOver {days} days: {used_total:.0f} kWh used "
          f"({used_total / days:.1f} a day), {made_total:.0f} kWh made "
          f"({made_total / days:.1f} a day).")

    # A table of daily totals says what the house uses on an ordinary
    # Tuesday; it does not say what happens at half past six in the evening.
    # Only a table of half-hourly readings says that, and pretending
    # otherwise would put every day's whole total into the midnight slot.
    if granularity == "day":
        print("\nThe use on each day of the week, on average")
        for weekday, mean, count in weekday_means(consumption):
            name = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                    "Saturday", "Sunday")[weekday]
            print(f"  {name:<9} {mean:>6.2f} kWh  ({count} days)")
        busiest = sorted(consumption.items(), key=lambda item: -item[1])[:5]
        print("\nThe five biggest days")
        for day, value in busiest:
            print(f"  {day}  {value:.2f} kWh")
    else:
        observations = reader.observations(rows, reader.consumption_column, tz)
        profile: dict[int, float] = {}
        counts: dict[int, int] = {}
        for observation in observations:
            slot = observation["slot"]
            profile[slot] = profile.get(slot, 0.0) + observation["kwh"]
            counts[slot] = counts.get(slot, 0) + 1
        if profile:
            means = {slot: profile[slot] / counts[slot] for slot in profile}
            busiest = sorted(means, key=lambda slot: -means[slot])[:5]
            print("\nThe five busiest half hours, on average")
            for slot in busiest:
                hour = slot // 2
                minute = "00" if slot % 2 == 0 else "30"
                print(f"  {hour:02d}:{minute}  {means[slot]:.3f} kWh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
