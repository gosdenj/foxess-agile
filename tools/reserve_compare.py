#!/usr/bin/env python3
"""What the reserve is worth, and what it costs.

The reserve is the state of charge the battery is not allowed to go below.
The inverter's own ``minSocOnGrid`` is set to 10 % here, and the battery
really does reach it before the cheap overnight rate - so 10 % is what this
house has actually lived with.  30 % is a policy choice, and a policy choice
ought to be made with numbers in front of it.

This tool runs the planner over real days - the house's own load and sunlight
from the inverter's own registers, the prices as Octopus published them - with
the reserve set to each value in turn, and sets the house's own manual rule
alongside them for comparison:

* 10:00 to 12:00 - top the battery up from the grid to 50 %
* 14:00 to 16:00 - top it up to 80 % if it is below that
* 16:00 to 19:00 - the no-go zone: the battery covers the house
* afterwards - let it run down; the cheap rate is at 02:00

Each day is planned from the same starting state of charge, so the reserve is
the only thing that changes between the runs.

    python3 tools/reserve_compare.py --days 14
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import types
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.join(ROOT, "custom_components", "foxess_agile")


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
    spec = importlib.util.spec_from_file_location(
        key, os.path.join(PACKAGE, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


planner = load("planner")
const = load("const")
foxess_api = load("foxess_api")
octopus_api = load("octopus_api")

ACTION_CHARGE = const.ACTION_CHARGE
ACTION_HOLD = const.ACTION_HOLD
FoxESS = foxess_api.FoxESS
Octopus = octopus_api.Octopus
band_rate = octopus_api.band_rate
split_series = octopus_api.split_series

DEFAULT_CONFIG = os.path.expanduser(
    "~/GitHub/foxess/foxess-dashboard/config.json")

#: The inverter's own limits.
INVERTER_KW = 5.0
CAPACITY_KWH = 11.52
MAX_SOC = 95

#: The house's own rule, in local time.
TOP_UP_1 = (10, 12, 50.0)
TOP_UP_2 = (14, 16, 80.0)
NO_GO = (16, 19)

#: What the inverter's ``minSocOnGrid`` is set to.
INVERTER_FLOOR = 10.0

#: The report variables the device will give.
LOAD_VARIABLE = "loads"
PV_VARIABLE = "PVEnergyTotal"


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def half_hourly(hourly: dict[int, float]) -> list[float]:
    """An hourly series as half hours, split evenly."""
    out: list[float] = []
    for hour in range(24):
        value = float(hourly.get(hour, 0.0) or 0.0)
        out.append(value / 2.0)
        out.append(value / 2.0)
    return out


def build_day_slots(rates: dict, day: date, tz) -> list[dict]:
    """The day's 48 priced half hours, in local time."""
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    import_rows = split_series(rates.get("import") or [])
    export_rows = split_series(rates.get("export") or [])
    slots = []
    for index in range(48):
        when = start + timedelta(minutes=30 * index)
        slots.append({
            "index": index,
            "start": when.isoformat(),
            "end": (when + timedelta(minutes=30)).isoformat(),
            "import_p": band_rate(import_rows, when) or 0.0,
            "export_p": band_rate(export_rows, when) or 0.0,
        })
    return slots


def manual_policy(slots: list[dict], load: list[float], pv: list[float],
                  soc_kwh: float, capacity_kwh: float,
                  params: dict) -> dict:
    """The house's own rule, played through the same physics."""
    battery = soc_kwh
    cost = 0.0
    total_import = 0.0
    total_export = 0.0
    peak = 0.0
    for index, slot in enumerate(slots):
        when = datetime.fromisoformat(slot["start"])
        mode = ACTION_HOLD
        kw = 0.0
        target = None
        if TOP_UP_1[0] <= when.hour < TOP_UP_1[1]:
            target = TOP_UP_1[2]
        elif TOP_UP_2[0] <= when.hour < TOP_UP_2[1]:
            target = TOP_UP_2[2]
        if target is not None:
            if battery / capacity_kwh * 100.0 < target:
                mode = ACTION_CHARGE
                kw = INVERTER_KW
        action = {"mode": mode, "kw": kw}
        flows = planner.step(battery, load[index], pv[index], action, params)
        if flows is None:
            flows = {"battery": battery, "import": load[index],
                     "export": 0.0, "to_grid": 0.0, "charged": 0.0}
        cost += (slot["import_p"] * flows["import"]
                 - slot["export_p"] * flows["export"]
                 + params["degradation_p"] * flows["charged"])
        total_import += flows["import"]
        total_export += flows["export"]
        if NO_GO[0] <= when.hour < NO_GO[1]:
            peak += flows["import"]
        battery = flows["battery"]
    return {"cost_p": round(cost, 2),
            "import_kwh": round(total_import, 3),
            "export_kwh": round(total_export, 3),
            "peak_import_kwh": round(peak, 3),
            "end_soc": round(battery / capacity_kwh * 100.0, 1)}


def peak_import(slots: list[dict], result: dict) -> float:
    """How much the grid supplied during the no-go zone."""
    total = 0.0
    for index, slot in enumerate(slots):
        when = datetime.fromisoformat(slot["start"])
        if NO_GO[0] <= when.hour < NO_GO[1]:
            total += result["slots"][index]["import_kwh"]
    return round(total, 3)


def build_params(reserve_soc: float, capacity_kwh: float) -> dict:
    """The parameters the planner and the physics model both work on."""
    return {
        "capacity": max(0.1, float(capacity_kwh)),
        "reserve_soc": float(reserve_soc),
        "max_soc": float(MAX_SOC),
        "inverter_kw": float(INVERTER_KW),
        "degradation_p": 1.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--days", type=int, default=14,
                        help="how many days back to look")
    parser.add_argument("--end", default="", help="the last day, YYYY-MM-DD")
    parser.add_argument("--reserves", default="10,20,30,40")
    parser.add_argument("--start-soc", type=float, default=INVERTER_FLOOR,
                        help="the state of charge each day starts from, %%")
    args = parser.parse_args()

    config = load_config(args.config)
    tz = ZoneInfo("Europe/London")

    fox = FoxESS(config["foxess"]["api_key"], config["foxess"]["sn"])
    octopus = Octopus(config["octopus"]["api_key"],
                      config["octopus"]["account_number"])

    last = date.fromisoformat(args.end) if args.end else date.today()
    days = [last - timedelta(days=offset)
            for offset in range(args.days - 1, -1, -1)]
    reserves = [float(value) for value in args.reserves.split(",")]

    # -- the data ---------------------------------------------------------
    series: list[dict] = []
    for day in days:
        try:
            report = fox.hourly_report(day, [LOAD_VARIABLE, PV_VARIABLE])
        except Exception as exc:  # the device may refuse a day
            print(f"  {day} - not read ({exc})")
            continue
        start = datetime(day.year, day.month, day.day, tzinfo=tz)
        rates = octopus.active_rates(start, start + timedelta(days=1))
        series.append({
            "day": day,
            "slots": build_day_slots(rates, day, tz),
            "load": half_hourly(report.get(LOAD_VARIABLE) or {}),
            "pv": half_hourly(report.get(PV_VARIABLE) or {}),
        })
    if not series:
        print("no days could be read")
        return 1

    # -- the sweep --------------------------------------------------------
    soc = CAPACITY_KWH * args.start_soc / 100.0
    print(f"\nThe reserve, over {len(series)} days from "
          f"{series[0]['day']} to {series[-1]['day']}")
    print(f"(each day planned from {args.start_soc:.0f} % state of charge; "
          f"the inverter's own floor is {INVERTER_FLOOR:.0f} %)")

    rows: list[tuple[str, float, float, float]] = []
    for reserve in reserves:
        params = build_params(reserve, CAPACITY_KWH)
        costs: list[float] = []
        imports: list[float] = []
        peaks: list[float] = []
        for entry in series:
            result = planner.plan(entry["slots"], entry["load"], entry["pv"],
                                  soc, CAPACITY_KWH, params)
            costs.append(result["cost_p"])
            imports.append(result["import_kwh"])
            peaks.append(peak_import(entry["slots"], result))
        rows.append((f"{reserve:.0f} %", sum(costs) / len(costs),
                     sum(imports) / len(imports), sum(peaks) / len(peaks)))

    # The house's own rule, for comparison.
    params = build_params(INVERTER_FLOOR, CAPACITY_KWH)
    manual = [manual_policy(entry["slots"], entry["load"], entry["pv"],
                            soc, CAPACITY_KWH, params) for entry in series]
    manual_mean = sum(row["cost_p"] for row in manual) / len(manual)
    manual_peak = sum(row["peak_import_kwh"] for row in manual) / len(manual)

    print()
    print(f"  {'the house rule':>13} {manual_mean:>9.2f}p "
          f"{'':>9} {'':>10} {manual_peak:>13.2f}k")
    print(f"  {'(top up 10-12 to 50 %, 14-16 to 80 %, cover 16-19)'}")
    print()

    base = rows[0][1] if rows else 0.0
    print(f"  {'reserve':>8} {'cost/day':>10} {'vs 10%':>9} "
          f"{'import/day':>11} {'no-go import':>14}")
    for label, mean_cost, mean_import, mean_peak in rows:
        print(f"  {label:>8} {mean_cost:>9.2f}p {mean_cost - base:>+8.2f}p "
              f"{mean_import:>10.2f}k {mean_peak:>13.2f}k")

    print("\nThe no-go zone is 16:00 to 19:00.  'no-go import' is how much the")
    print("grid had to supply during it: the less there is, the better.")
    print("\nThe prices and the sun are the same in every run, so the")
    print("difference between the rows is the reserve and nothing else.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
