#!/usr/bin/env python3
"""Check that the plan keeps the grid out of the most expensive period.

The house should not take anything from the grid while the price is at its
worst.  On Flux that is 16:00 to 19:00, at 37.20p against 16.09p in the
small hours, and the band is the same all year.  The planner is given that
band as a constraint, and this checks the constraint over a long run of real
days: how many days the peak was kept clear, how much was bought from the
grid in it, and how often the battery could not have covered it.

The forecast can be deliberately wrong, because a forecast that is right is
not the one to plan against:

    python3 tools/check_peak.py --days 210 --pv-error -0.15
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.join(ROOT, "custom_components", "foxess_agile")
DEFAULT_CONFIG = os.path.expanduser(
    "~/GitHub/foxess/foxess-dashboard/config.json")


def load(name: str):
    """Load one module of the integration without importing Home Assistant."""
    import types
    package = sys.modules.get("foxess_agile")
    if package is None:
        package = types.ModuleType("foxess_agile")
        package.__path__ = [PACKAGE]
        sys.modules["foxess_agile"] = package
    key = f"foxess_agile.{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(
        key, os.path.join(PACKAGE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "backtest_run_tool", os.path.join(HERE, "backtest_run.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["backtest_run_tool"] = module
    spec.loader.exec_module(module)
    return module


tool = load_tool()
octopus_api = load("octopus_api")
foxess_api = load("foxess_api")
planner = load("planner")
tariffs = load("tariffs")


def check(days: list[dict], capacity: float, settings: dict,
          pv_error: float = 0.0, load_error: float = 0.0) -> dict:
    """Run the planner over the days and see what happened in the peak."""
    soc = capacity * float(settings.get("reserve_soc", 30)) / 100.0
    clean = 0
    peak_hours = 0
    importing_hours = 0
    peak_kwh = 0.0
    protected_days = 0
    dirty: list[tuple[float, str, float]] = []
    bands: dict[str, int] = {}

    for day in days:
        slots = day.get("slots") or []
        if not slots:
            continue
        band = tariffs.peak_band(slots)
        load_kwh = [max(0.0, value * (1.0 + load_error))
                    for value in (day.get("load") or [])]
        pv_kwh = [max(0.0, value * (1.0 + pv_error))
                  for value in (day.get("pv") or [])]
        result = planner.plan(slots, load_kwh, pv_kwh, soc, capacity,
                              settings, set(band))
        soc = capacity * result["end_soc"] / 100.0

        if band:
            first = slots[band[0]].get("start")
            last = slots[band[-1]].get("end")
            key = (f"{first.hour:02d}:{first.minute:02d}-"
                   f"{last.hour:02d}:{last.minute:02d}")
            bands[key] = bands.get(key, 0) + 1
            if result.get("peak_protected"):
                protected_days += 1

        planned = result.get("slots") or []
        imported = sum(float(planned[index].get("import_kwh") or 0.0)
                       for index in band if index < len(planned))
        hours = sum(1 for index in band
                    if index < len(planned)
                    and float(planned[index].get("import_kwh") or 0.0) > 1e-6)
        peak_hours += len(band)
        importing_hours += hours
        peak_kwh += imported
        if imported <= 1e-6:
            clean += 1
        else:
            dirty.append((imported, day.get("day") or "",
                          float(slots[band[0]].get("import_p") or 0.0)))

    return {
        "days": len(days),
        "clean": clean,
        "peak_hours": peak_hours,
        "importing_hours": importing_hours,
        "peak_kwh": peak_kwh,
        "protected_days": protected_days,
        "dirty": sorted(dirty, reverse=True),
        "bands": bands,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--days", type=int, default=210)
    parser.add_argument("--start", default="",
                        help="the first day to check, YYYY-MM-DD")
    parser.add_argument("--end", default="",
                        help="the last day to check, YYYY-MM-DD")
    parser.add_argument("--tariff", default="Flux", choices=["Flux", "Agile"])
    parser.add_argument("--pv-error", type=float, default=0.0,
                        help="the forecast's error on the sun, as a fraction")
    parser.add_argument("--load-error", type=float, default=0.0,
                        help="the forecast's error on the load, as a fraction")
    args = parser.parse_args()

    credentials = tool.read_config(args.config)
    tz = ZoneInfo("Europe/London")
    if args.start:
        start = datetime.fromisoformat(args.start).replace(tzinfo=tz)
    else:
        last = date.fromisoformat(args.end) if args.end \
            else datetime.now(tz).date()
        start = datetime(last.year, last.month, last.day, tzinfo=tz) \
            - timedelta(days=args.days)
    if args.end:
        end = datetime.fromisoformat(args.end).replace(tzinfo=tz) \
            + timedelta(days=1)
    else:
        end = start + timedelta(days=args.days)

    client = octopus_api.Octopus(api_key=credentials["octopus_api_key"],
                                 account_number=credentials["octopus_account"],
                                 region="H")
    fox = foxess_api.FoxESS(api_key=credentials["foxess_api_key"],
                            device_sn=credentials["foxess_sn"])

    print(f"Period: {start.date().isoformat()} to "
          f"{(end - timedelta(days=1)).date().isoformat()}, "
          f"{args.tariff}, Europe/London.")

    points = client.meter_points()
    print("Reading the meter ...")
    grid = tool.meter_readings(client, octopus_api.REST, points["mpan"],
                                points["meter_serial"], start, end)
    print("Reading the inverter's registers ...")
    registers = tool.daily_registers(fox, credentials["foxess_sn"], start, end)
    hourly = tool.hourly_registers(fox, credentials["foxess_sn"], registers)
    occupancy = tool.occupancy_profile(hourly)

    print("Reading the prices ...")
    codes = tool.TARIFFS[args.tariff]
    rates = {
        side: client.rate_series(product, tariff, start, end)
        for side, (product, tariff) in codes.items()}

    print("Reading the reanalysis ...")
    poa = tool.half_hourly_solar(load("solar"),
                                 tool.archive_irradiance(start, end))

    days = [day for day in sorted(registers)
            if start.date().isoformat() <= day < end.date().isoformat()]
    print(f"Building {len(days)} days ...")
    built = tool.build_days(tariffs, days, rates["import"], rates["export"],
                            grid, registers, poa, occupancy, tz)

    rows = []
    for day in days:
        if day not in built:
            continue
        row = dict(built[day])
        row["slots"] = tool.day_slots(
            tariffs,
            tool.slice_series(rates["import"], *tool._window(day, tz)),
            tool.slice_series(rates["export"], *tool._window(day, tz)),
            datetime.fromisoformat(day).replace(tzinfo=tz), tz)
        rows.append(row)

    print(f"\nThe peak of {args.tariff}"
          + (f", with the forecast wrong: sun {args.pv_error:+.0%}, "
             f"load {args.load_error:+.0%}" if args.pv_error or args.load_error
             else ""))
    result = check(rows, tool.CAPACITY_KWH, tool.SETTINGS,
                    args.pv_error, args.load_error)

    for window, count in sorted(result["bands"].items(),
                                 key=lambda item: -item[1]):
        print(f"  the peak band was {window} on {count} days")
    print()
    print(f"  days with a clean peak: {result['clean']} of {result['days']}"
          f"  ({result['clean'] / max(1, result['days']) * 100:.1f}%)")
    print(f"  peak half hours that took anything from the grid: "
          f"{result['importing_hours']} of {result['peak_hours']}")
    print(f"  kWh bought during the peak: {result['peak_kwh']:.2f}")
    print(f"  days the battery could not have covered the peak: "
          f"{result['days'] - result['protected_days']}")
    if result["dirty"]:
        print("\n  the days it did import in the peak, worst first:")
        for kwh, day, price in result["dirty"][:10]:
            print(f"    {day}  {kwh:.2f} kWh at {price:.2f}p")
        if len(result["dirty"]) > 10:
            print(f"    ... and {len(result['dirty']) - 10} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
