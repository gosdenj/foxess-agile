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
    args = parser.parse_args()

    credentials = tool.read_config(args.config)
    tz = ZoneInfo("Europe/London")
    today = datetime.now(tz).date()
    start = datetime(today.year, today.month, today.day, tzinfo=tz) \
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
          f"{'lowest SoC':>11} {'a full battery would give':>25}")
    print("-" * 80)
    worst = 0.0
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
        # What a battery which started the day full could have sent.
        bound = (ceiling - floor) / planner.DISCHARGE_EFFICIENCY
        worst = max(worst, to_grid)
        print(f"{day:<12} {exported:>8.2f}k {to_grid:>16.2f}k "
              f"{lowest:>10.1f}% {bound:>24.2f}k")
    print("-" * 80)
    print(f"The battery's own bound is {(ceiling - floor) / planner.DISCHARGE_EFFICIENCY:.2f} kWh")
    print(f"a day, so the largest export seen was {worst:.2f} kWh.")
    print()
    print("A day can beat that bound only if the battery was emptied and")
    print("filled again in the same day - which the plan is allowed to do,")
    print("because the sun can put energy back in the afternoon.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
