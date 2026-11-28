#!/usr/bin/env python3
"""Check the reconstructed load against the inverter's own register.

The backtest's headline numbers rest on one thing being right: the house's
load, half hour by half hour.  It cannot be read directly from the meter -
when the battery is serving the house the meter says nothing about it - so it
is reconstructed from the metered import and the inverter's own daily
registers.

That is a model, and a model can be wrong in a way that flatters the plan.
This checks it against the one measurement that is not a model: the
inverter's own hourly register of house consumption, which the device
measures directly.

For each day it prints the two totals and the worst half hour they disagree
on.  A day's total is set to the register by construction, so the total
always agrees; the half-hourly shape is the thing being checked.

    python3 tools/check_load.py --days 30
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


def load(name: str, path: str):
    """Load one module of the integration without importing Home Assistant."""
    package = sys.modules.get("foxess_agile")
    if package is None:
        package = types.ModuleType("foxess_agile")
        package.__path__ = [PACKAGE]
        sys.modules["foxess_agile"] = package
    key = f"foxess_agile.{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, os.path.join(path, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


def load_tool():
    """Load the backtest tool, which is not part of the integration."""
    spec = importlib.util.spec_from_file_location(
        "backtest_run_tool", os.path.join(HERE, "backtest_run.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["backtest_run_tool"] = module
    spec.loader.exec_module(module)
    return module


tool = load_tool()
octopus_api = load("octopus_api", PACKAGE)
foxess_api = load("foxess_api", PACKAGE)

#: The half hour of the day a slot is, counting from midnight.
SLOT_OF_HOUR = {}


def half_hourly(values: list) -> list[float]:
    """An hourly series as half hours, split evenly."""
    out: list[float] = []
    for value in values[:24]:
        out.append(float(value or 0.0) / 2.0)
        out.append(float(value or 0.0) / 2.0)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--end", default="")
    args = parser.parse_args()

    credentials = tool.read_config(args.config)
    tz = ZoneInfo("Europe/London")
    last = date.fromisoformat(args.end) if args.end else date.today()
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
    print(f"  {len(grid)} import readings")

    print("Reading the inverter's registers ...")
    registers = tool.daily_registers(fox, credentials["foxess_sn"], start,
                                      start + timedelta(days=args.days))
    hourly = tool.hourly_registers(fox, credentials["foxess_sn"],
                                   {day: row for day, row in registers.items()})
    occupancy = tool.occupancy_profile(hourly)
    print(f"  {len(registers)} days of registers, {len(hourly)} with hourly detail")

    print(f"\n{'day':<12} {'register':>9} {'metered':>9} {'worst half hour':>18}")
    print("-" * 52)
    worst_overall = 0.0
    checked = 0
    for day in sorted(hourly):
        row = registers.get(day) or {}
        truth = hourly[day].get("loads") or []
        if not truth:
            continue
        measured = half_hourly(truth)
        # The metered import for that day, in local time.
        day_start = datetime.fromisoformat(day).replace(tzinfo=tz)
        metered = []
        for index in range(48):
            when = day_start + timedelta(minutes=30 * index)
            metered.append(grid.get(when, 0.0))
        reconstructed = tool.reconstruct_load(
            [{"start": day_start + timedelta(minutes=30 * index)}
             for index in range(48)],
            metered, float(row.get("loads", 0.0)), float(row.get("pv", 0.0)),
            float(row.get("charge", 0.0)), occupancy)
        if len(reconstructed) != len(measured):
            continue
        differences = [abs(a - b) for a, b in zip(reconstructed, measured)]
        worst = max(differences) if differences else 0.0
        worst_overall = max(worst_overall, worst)
        checked += 1
        if checked <= 12 or worst > 0.5:
            index = differences.index(worst) if differences else 0
            print(f"{day:<12} {sum(measured):>8.2f}k {sum(metered):>8.2f}k "
                  f"{worst:>10.2f}k at {index // 2:02d}:{30 * (index % 2):02d}")
    print("-" * 52)
    print(f"{checked} days checked.  The worst half hour on any day differs by "
          f"{worst_overall:.2f} kWh.")
    print()
    print("The day's total is set to the inverter's register by construction,")
    print("so what is being checked here is the shape: whether the")
    print("reconstruction puts the load in the right half hours.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
