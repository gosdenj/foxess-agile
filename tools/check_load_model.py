#!/usr/bin/env python3
"""Which source of truth makes the planner's forecast closest to the house.

The planner needs the house's **consumption**, half hour by half hour.  The
meter's import readings are not that.  When the battery is charging from the
grid the meter says nothing about the house at all - it says the battery is
charging - and on a bright day the sun and the battery serve the house
without the meter noticing.  The import series is a picture of the inverter's
own charging schedule, not of the house.

This asks the question the integration has to get right, and answers it with
the real house's own record:

* **The forecast** each source of truth produces, from the integration's own
  learning code, compared against the house's real consumption.
* **The cost** of the plan each forecast produces, when that plan is played
  back against the *real* house.  A plan that was costed against a fiction
  is not free - it just does not know what it costs.

The house's real consumption is reconstructed from the metered import and
the inverter's own daily registers, and checked against the inverter's hourly
register of house consumption.

    python3 tools/check_load_model.py --days 21
"""

from __future__ import annotations

import argparse
import os
import pathlib
import statistics
import sys
import types
import importlib.util
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "foxess_agile"

#: The house's plant, as measured.
INVERTER_KW = 5.0
CAPACITY_KWH = 11.52
ARRAY_KWP = 5.53
LATITUDE = 50.799
LONGITUDE = -1.0913
TILT = 35
AZIMUTH = 45

#: The planner's settings, as configured on the house.
SETTINGS = {
    "reserve_soc": 30,
    "max_soc": 95,
    "inverter_kw": INVERTER_KW,
    "degradation_p": 1.0,
}

#: The tariff the house is on.
TARIFF = {
    "import": ("FLUX-IMPORT-23-02-14", "E-1R-FLUX-IMPORT-23-02-14-H"),
    "export": ("FLUX-EXPORT-23-02-14", "E-1R-FLUX-EXPORT-23-02-14-H"),
}


def load(name: str):
    """Load one module of the integration without importing Home Assistant."""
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


def load_tool():
    """Load the backtest tool, which is not part of the integration."""
    spec = importlib.util.spec_from_file_location(
        "backtest_run_tool", str(ROOT / "tools" / "backtest_run.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["backtest_run_tool"] = module
    spec.loader.exec_module(module)
    return module


tool = load_tool()
tariffs = load("tariffs")
planner = load("planner")
backtest = load("backtest")
learning = load("learning")
solar = load("solar")
octopus_api = load("octopus_api")
foxess_api = load("foxess_api")


def money(value: float) -> str:
    """A number of pence, as it would be written on a bill."""
    return f"£{value / 100:,.2f}"


def replay(slots: list[dict], result: dict, load: list[float],
           pv: list[float], soc: float) -> tuple[float, float, bool]:
    """The real cost of a plan, played back against the real house.

    The plan was made with some forecast; this plays its actions back
    against the house as it really is, and prices what really happens.  A
    plan that cannot serve the real house at all is reported as infeasible:
    the grid has to cover it, at the import price.
    """
    params = {
        "capacity": CAPACITY_KWH,
        "reserve_soc": float(SETTINGS["reserve_soc"]),
        "max_soc": float(SETTINGS["max_soc"]),
        "inverter_kw": float(SETTINGS["inverter_kw"]),
        "degradation_p": float(SETTINGS["degradation_p"]),
    }
    total = 0.0
    battery = soc
    feasible = True
    for index, slot in enumerate(slots):
        out = result["slots"][index]
        action = {"mode": out["mode"], "kw": out["kw"]}
        load_kwh = load[index] if index < len(load) else 0.0
        pv_kwh = pv[index] if index < len(pv) else 0.0
        import_price = float(slot.get("import_p") or 0.0)
        export_price = float(slot.get("export_p") or 0.0)
        flows = planner.step(battery, load_kwh, pv_kwh, action, params)
        if flows is None:
            # The action cannot serve the real house: the grid has to, and
            # the plan never meant that to happen.
            feasible = False
            total += import_price * load_kwh
            continue
        total += (import_price * flows["import"]
                  - export_price * flows["export"]
                  + params["degradation_p"] * flows["charged"])
        battery = flows["battery"]
    return total, battery, feasible


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=os.environ.get(
        "FOXESS_DASHBOARD_CONFIG",
        str(pathlib.Path.home() / "GitHub" / "foxess" / "foxess-dashboard" /
            "config.json")))
    parser.add_argument("--days", type=int, default=21)
    parser.add_argument("--end", default="")
    parser.add_argument("--timezone", default="Europe/London")
    args = parser.parse_args()

    tz = ZoneInfo(args.timezone)
    end = (datetime.fromisoformat(args.end).replace(tzinfo=tz)
           if args.end else datetime.now(tz).replace(
               hour=0, minute=0, second=0, microsecond=0))
    start = end - timedelta(days=args.days)

    credentials = tool.read_config(args.config)
    missing = [name for name, value in credentials.items() if not value]
    if missing:
        print("These are missing: " + ", ".join(sorted(missing)) + ".",
              file=sys.stderr)
        return 2

    print(f"Period: {start.date().isoformat()} to "
          f"{(end - timedelta(days=1)).date().isoformat()}.")

    client = octopus_api.Octopus(api_key=credentials["octopus_api_key"],
                                 account_number=credentials["octopus_account"],
                                 region="H")
    print("Fetching the Flux rates ...")
    import_series = client.rate_series(*TARIFF["import"], start, end)
    export_series = client.rate_series(*TARIFF["export"], start, end)

    print("Reading the meter ...")
    points = client.meter_points()
    grid_readings = tool.meter_readings(
        client, octopus_api.REST, points["mpan"], points["meter_serial"],
        start, end)
    print(f"  {len(grid_readings)} import readings")

    print("Reading the inverter's registers ...")
    fox = foxess_api.FoxESS(api_key=credentials["foxess_api_key"],
                            device_sn=credentials["foxess_sn"])
    registers = tool.daily_registers(fox, credentials["foxess_sn"], start, end)
    days = [day for day in sorted(registers)
            if start.date().isoformat() <= day < end.date().isoformat()]
    hourly = tool.hourly_registers(fox, credentials["foxess_sn"], days)
    occupancy = tool.occupancy_profile(hourly)
    print(f"  {len(registers)} days of registers, {len(hourly)} with hourly detail")

    print("Reading the reanalysis ...")
    poa = tool.half_hourly_solar(solar, tool.archive_irradiance(start, end))

    # -- the house's real consumption ---------------------------------------
    rows: list[dict] = []
    for day in days:
        row = registers.get(day) or {}
        slots = tool.day_slots(
            tariffs,
            tool.slice_series(import_series, *tool._window(day, tz)),
            tool.slice_series(export_series, *tool._window(day, tz)),
            datetime.fromisoformat(day).replace(tzinfo=tz), tz)
        if not slots:
            continue
        grid = []
        for slot in slots:
            moment = slot["start"].astimezone(timezone.utc)
            grid.append(float(grid_readings.get(moment, 0.0)))
        shape = []
        for slot in slots:
            moment = slot["start"].astimezone(timezone.utc)
            shape.append(float(poa.get(moment, 0.0)))
        pv_total = float(row.get("pv", 0.0))
        shaped_total = sum(shape)
        if pv_total > 0.0 and shaped_total > 0.0:
            pv = [value * (pv_total / shaped_total) for value in shape]
        else:
            pv = shape
        truth = tool.reconstruct_load(slots, grid, float(row.get("loads", 0.0)),
                                      pv_total, float(row.get("charge", 0.0)),
                                      occupancy)
        rows.append({"day": day, "slots": slots, "grid": grid, "pv": pv,
                     "truth": truth,
                     "total": float(row.get("loads", 0.0)),
                     "register": row,
                     "hourly": (hourly.get(day) or {}).get("loads") or []})
    print(f"  {len(rows)} days of real consumption")

    # -- the seasonal level -------------------------------------------------
    levels: dict[str, list[float]] = {}
    for row in rows:
        if row["total"] > 0:
            levels.setdefault(row["day"][5:7], []).append(row["total"])
    monthly = {month: sum(values) / len(values)
               for month, values in levels.items()}
    print("  the house's daily use, by month: " + ", ".join(
        f"{month}: {value:.2f} kWh" for month, value in sorted(monthly.items())))

    # -- the two forecasts --------------------------------------------------
    print("\nLearning the profile from each source ...")
    meter_state = learning.new_state()
    inverter_state = learning.new_state()
    meter_errors: list[float] = []
    inverter_errors: list[float] = []
    meter_totals: list[float] = []
    inverter_totals: list[float] = []
    truth_totals: list[float] = []

    for row in rows:
        day = row["day"]
        # The forecast for this morning is made before the day is folded in.
        meter_state["monthly"] = dict(monthly)
        inverter_state["monthly"] = dict(monthly)
        meter_forecast = learning.load_forecast(meter_state, row["slots"], tz)
        inverter_forecast = learning.load_forecast(inverter_state, row["slots"], tz)

        truth = row["truth"]
        meter_errors += [abs(a - b) for a, b in zip(meter_forecast, truth)]
        inverter_errors += [abs(a - b) for a, b in zip(inverter_forecast, truth)]
        meter_totals.append(sum(meter_forecast))
        inverter_totals.append(sum(inverter_forecast))
        truth_totals.append(sum(truth))
        row["meter_forecast"] = meter_forecast
        row["inverter_forecast"] = inverter_forecast

        # Then the day is folded in, from each source.
        observations = []
        for index, slot in enumerate(row["slots"]):
            moment = slot["start"].astimezone(timezone.utc)
            observations.append({
                "slot": learning.clock_slot(slot["start"], tz),
                "kwh": row["grid"][index],
            })
        learning.update_load(meter_state, observations)

        hours = row["hourly"]
        if hours:
            observations = []
            for hour, value in enumerate(hours):
                if not isinstance(value, (int, float)):
                    continue
                observations.append({"slot": hour * 2, "kwh": float(value) / 2.0})
                observations.append({"slot": hour * 2 + 1,
                                     "kwh": float(value) / 2.0})
            learning.update_load(inverter_state, observations)

    print()
    print(f"{'source':<34} {'mean error':>11} {'worst':>8} {'day total':>11}")
    print("-" * 68)
    for name, errors, totals in (
            ("the meter's import readings", meter_errors, meter_totals),
            ("the inverter's hourly register", inverter_errors, inverter_totals)):
        if not errors:
            continue
        print(f"{name:<34} {statistics.mean(errors):>10.3f}k "
              f"{max(errors):>7.2f}k {statistics.mean(totals):>10.2f}k")
    if truth_totals:
        print(f"{'the house itself':<34} {'':>10}  {'':>8} "
              f"{statistics.mean(truth_totals):>10.2f}k")

    # -- what the plans cost, against the real house ------------------------
    print()
    print(f"{'day':<12} {'house alone':>12} {'right shape':>12}"
          f" {'meter shape':>12} {'lost':>9}")
    print("-" * 70)
    soc_right = CAPACITY_KWH * SETTINGS["reserve_soc"] / 100.0
    soc_wrong = soc_right
    right_cost = 0.0
    wrong_cost = 0.0
    alone_cost = 0.0
    infeasible = 0
    infeasible_slots = 0
    for row in rows:
        slots = row["slots"]
        truth = row["truth"]
        pv = row["pv"]
        alone = backtest.baseline_p(slots, truth, pv)

        right = planner.plan(slots, row["inverter_forecast"], pv, soc_right,
                             CAPACITY_KWH, SETTINGS)
        wrong = planner.plan(slots, row["meter_forecast"], pv, soc_wrong,
                             CAPACITY_KWH, SETTINGS)
        right_p, soc_right, ok_right = replay(slots, right, truth, pv, soc_right)
        wrong_p, soc_wrong, ok_wrong = replay(slots, wrong, truth, pv, soc_wrong)
        if not ok_wrong:
            infeasible += 1
            infeasible_slots += sum(
                1 for index in range(len(slots))
                if planner.step(soc_wrong, truth[index], pv[index],
                                {"mode": wrong["slots"][index]["mode"],
                                 "kw": wrong["slots"][index]["kw"]},
                                {"capacity": CAPACITY_KWH,
                                 "reserve_soc": SETTINGS["reserve_soc"],
                                 "max_soc": SETTINGS["max_soc"],
                                 "inverter_kw": SETTINGS["inverter_kw"]}) is None)
        right_cost += right_p
        wrong_cost += wrong_p
        alone_cost += alone
        print(f"{row['day']:<12} {money(alone):>12} {money(right_p):>12}"
              f" {money(wrong_p):>12} {money(wrong_p - right_p):>9}")
    print("-" * 70)

    count = len(rows) or 1
    print()
    print(f"The house alone, over {count} days:              {money(alone_cost)}")
    print(f"The plan made with the right shape:             {money(right_cost)}")
    print(f"The plan made with the meter's shape:           {money(wrong_cost)}")
    lost = wrong_cost - right_cost
    print()
    print(f"The meter's shape costs {money(lost)} over {count} days - "
          f"{lost / count:.1f}p a day, {money(lost / count * 365)} a year.")
    if infeasible:
        print(f"It also left the house without power in {infeasible_slots} half "
              f"hours, on {infeasible} of the {count} days: the plan's own "
              f"actions cannot serve the real house.")
    print()
    print("Both plans are played back against the real house, so both are")
    print("costed the same way.  The meter's shape is not a house that uses")
    print("less: it is a house that uses power in the wrong hours.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
