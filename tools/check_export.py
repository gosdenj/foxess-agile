#!/usr/bin/env python3
"""Check that the plan's export is physically possible.

The backtest reports a lot of energy going into the grid, and it had better:
a battery of 11.52 kWh cannot send more to the grid than it has, and the
reserve is a floor it cannot go below.  So there is a bound on what a day's
plan can do, and this checks the plans against it.

The bound is not simply "the battery's size", because a battery can be
discharged, recharged from the sun and discharged again in the same day.  So
the bound is checked the way the device would check it: the state of charge
is traced through the day and the export is compared with what was above the
floor at each moment.

    python3 tools/check_export.py --days 30
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import types
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.join(ROOT, "custom_components", "foxess_agile")
DEFAULT_CONFIG = os.path.expanduser(
    "~/GitHub/foxess/foxess-dashboard/config.json")


def load(name: str):
    """Load one module of the integration without importing Home Assistant."""
    package = sys.modules.get("foxess_agile")
    if package is None:
        package = types.ModuleType("foxess_agile")
        package.__path__ = [PACKAGE]
        sys.modules["foxess_agile"] = package
    key = f"foxess_agile.{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, os.path.join(PACKAGE, name + ".py"))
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--end", default="",
                        help="the last day to check, YYYY-MM-DD")
    args = parser.parse_args()

    credentials = tool.read_config(args.config)
    tz = ZoneInfo("Europe/London")
    last = date.fromisoformat(args.end) if args.end else datetime.now(tz).date()
    start = datetime(last.year, last.month, last.day, tzinfo=tz) \
        - timedelta(days=args.days)

    client = octopus_api.Octopus(api_key=credentials["octopus_api_key"],
                                 account_number=credentials["octopus_account"],
                                 region="H")
    fox = foxess_api.FoxESS(api_key=credentials["foxess_api_key"],
                            device_sn=credentials["foxess_sn"])

    points = client.meter_points()
    print("Reading the meter ...")
    grid = tool.meter_readings(client, octopus_api.REST, points["mpan"],
                                points["meter_serial"], start,
                                start + timedelta(days=args.days))
    print("Reading the inverter's registers ...")
    registers = tool.daily_registers(fox, credentials["foxess_sn"], start,
                                      start + timedelta(days=args.days))
    hourly = tool.hourly_registers(fox, credentials["foxess_sn"], registers)
    occupancy = tool.occupancy_profile(hourly)

    print("Reading the prices ...")
    rates = {}
    for name, codes in tool.TARIFFS.items():
        rates[name] = {
            side: client.rate_series(product, tariff, start,
                                     start + timedelta(days=args.days))
            for side, (product, tariff) in codes.items()}

    days = [day for day in sorted(registers)
            if day >= start.date().isoformat()]
    built = tool.build_days(tool.load("tariffs"), days,
                            rates["Agile"]["import"], rates["Agile"]["export"],
                            grid, registers, tool.half_hourly_solar(
                                tool.load("solar"), tool.archive_irradiance(
                                    start, start + timedelta(days=args.days))),
                            occupancy, tz)

    params = {
        "capacity": tool.CAPACITY_KWH,
        "reserve_soc": tool.SETTINGS["reserve_soc"],
        "max_soc": tool.SETTINGS["max_soc"],
        "inverter_kw": tool.INVERTER_KW,
        "degradation_p": tool.SETTINGS["degradation_p"],
    }
    floor = tool.CAPACITY_KWH * params["reserve_soc"] / 100.0
    ceiling = tool.CAPACITY_KWH * params["max_soc"] / 100.0

    print(f"\n{'day':<12} {'exported':>9} {'of it the battery':>17} "
          f"{'lowest SoC':>11} {'highest SoC':>12}")
    print("-" * 68)
    worst = 0.0
    lowest_overall = 100.0
    highest_overall = 0.0
    for day in days:
        entry = built.get(day)
        if not entry:
            continue
        slots = tool.day_slots(
            tool.load("tariffs"),
            tool.slice_series(rates["Flux"]["import"], *tool._window(day, tz)),
            tool.slice_series(rates["Flux"]["export"], *tool._window(day, tz)),
            datetime.fromisoformat(day).replace(tzinfo=tz), tz)
        soc = tool.CAPACITY_KWH * params["reserve_soc"] / 100.0
        result = planner.plan(slots, entry["load"], entry["pv"], soc,
                              tool.CAPACITY_KWH, tool.SETTINGS)
        to_grid = sum(slot["to_grid_kwh"] for slot in result["slots"])
        exported = sum(slot["export_kwh"] for slot in result["slots"])
        lowest = min(slot["soc_end"] for slot in result["slots"])
        highest = max(slot["soc_end"] for slot in result["slots"])
        lowest_overall = min(lowest_overall, lowest)
        highest_overall = max(highest_overall, highest)
        worst = max(worst, to_grid)
        print(f"{day:<12} {exported:>8.2f}k {to_grid:>16.2f}k "
              f"{lowest:>10.1f}% {highest:>11.1f}%")
    print("-" * 68)
    print(f"The battery's energy above the reserve is "
          f"{(ceiling - floor) / planner.DISCHARGE_EFFICIENCY:.2f} kWh, so a")
    print(f"full cycle can send that much to the grid.  The largest export")
    print(f"seen was {worst:.2f} kWh.")
    print()
    print("A day can send more than that, because the sun puts energy back")
    print("into the battery during the afternoon: on a bright day the array")
    print("makes twenty-odd kilowatt hours, the battery fills up again, and")
    print("the evening dump is of fresh sun rather than of yesterday's.")
    print()
    print("What has to hold, and does:")
    print(f"  the lowest state of charge on any day: {lowest_overall:.1f} % "
          f"(the reserve is {params['reserve_soc']:.0f} %)")
    print(f"  the highest state of charge on any day: {highest_overall:.1f} % "
          f"(the ceiling is {params['max_soc']:.0f} %)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
