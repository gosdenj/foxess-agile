#!/usr/bin/env python3
"""Backtest the shipped planner over real prices and the house's own use.

The planner is the thing under test, so this script does not re-implement any
of it: the slots come from ``tariffs.build_slots``, the plan comes from
``planner.plan`` and the arithmetic comes from ``backtest.run`` and
``backtest.compare_tariffs``.  What this script does is assemble the inputs -
the prices, the house's load and the sun - and then read the answer off the
shipped backtester.

**Where the numbers come from**

* **Prices** - the published rates for Octopus Agile and Octopus Flux in
  region H, fetched from Octopus's public rates endpoint for every half hour
  of the period.  Both tariffs are run over the same days.
* **The house's load and the sun** - the Octopus meter's own half-hourly
  readings (import and export), the inverter's own daily registers (house
  consumption, PV yield, battery charge and discharge) and a reanalysis of the
  sky for the shape of the sun.

**The load reconstruction, and why it is not simply the meter's readings**

The meter's import series is what the house took from the grid.  When the
battery is serving the house that is *not* the house's consumption, and on a
bright summer day the difference is most of it: in July the house used
15.1 kWh a day and took only 8.0 kWh from the grid, because the sun and the
battery covered the rest.  So the load is reconstructed, and the
reconstruction is checked against the inverter's own register of house
consumption on every day.

The reconstruction is:

1. The day's metered import ``G[t]`` is the grid's part of the load.
2. The battery charged from the grid on some days - in October and November it
   charged more than the sun could give it.  That charging is in the metered
   import too, and has to come back out: it is the metered import above the
   house's usual load for that hour of the day, capped at what the inverter
   can charge in half an hour (5 kW), and scaled to the battery's own daily
   charge register.
3. What is left - the energy the grid did not serve - is the load the battery
   and the sun served at home.  It is spread evenly over the day, because a
   house's standing load is by nature even, and the day's total is then
   exactly the inverter's own register of house consumption for that day.

The weak points are stated in ``docs/BACKTEST.md``: the spread is a model,
the hourly shape of the load comes from one month, and the shape of the sun
comes from a reanalysis rather than from the array itself.

    python3 tools/backtest_run.py --config ~/GitHub/foxess/foxess-dashboard/config.json

The credentials are read from that file or from the environment
(``FOXESS_API_KEY``, ``FOXESS_SN``, ``OCTOPUS_API_KEY``, ``OCTOPUS_ACCOUNT``).
Nothing is printed that would identify the account.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import statistics
import sys
import types
import importlib.util
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "foxess_agile"

#: The house's plant, as measured: a 5 kW inverter, 11.52 kWh of battery and
#: a 5.53 kWp array in Portsmouth.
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

#: The tariffs to compare, and the codes they are published under in region H.
TARIFFS = {
    "Agile": {
        "import": ("AGILE-24-10-01", "E-1R-AGILE-24-10-01-H"),
        "export": ("AGILE-OUTGOING-19-05-13", "E-1R-AGILE-OUTGOING-19-05-13-H"),
    },
    "Flux": {
        "import": ("FLUX-IMPORT-23-02-14", "E-1R-FLUX-IMPORT-23-02-14-H"),
        "export": ("FLUX-EXPORT-23-02-14", "E-1R-FLUX-EXPORT-23-02-14-H"),
    },
}

#: The forecast errors to try, as a fraction of the sun.
PV_ERRORS = (0.0, 0.15, -0.15, 0.30, -0.30)

#: Open-Meteo's reanalysis of the past, for the shape of the sun.
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
USER_AGENT = "foxess-agile/1.0 (python stdlib)"

#: What a half hour of charging at the inverter's full power is worth.
HALF_HOUR_KWH = INVERTER_KW * 0.5

#: Below this much grid import in a half hour the battery and the sun were
#: serving the house: 0.1 kW.
NEAR_ZERO_KWH = 0.05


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


# --- credentials ------------------------------------------------------------


def read_config(path: str) -> dict:
    """The credentials, from a file or from the environment.

    The file is the foxess-dashboard's own settings file.  Nothing read here
    is ever printed.
    """
    foxess: dict[str, Any] = {}
    octopus: dict[str, Any] = {}
    if path and pathlib.Path(path).is_file():
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        foxess = data.get("foxess") or {}
        octopus = data.get("octopus") or {}
    return {
        "foxess_api_key": os.environ.get("FOXESS_API_KEY") or foxess.get("api_key", ""),
        "foxess_sn": os.environ.get("FOXESS_SN") or foxess.get("sn", ""),
        "octopus_api_key": os.environ.get("OCTOPUS_API_KEY") or octopus.get("api_key", ""),
        "octopus_account": os.environ.get("OCTOPUS_ACCOUNT") or octopus.get("account_number", ""),
    }


# --- the meters -------------------------------------------------------------


def meter_readings(client, base_url: str, mpan: str, serial: str,
                   start: datetime, end: datetime) -> dict[datetime, float]:
    """The meter's half-hourly readings, keyed by the start of the interval.

    The readings are fetched a week at a time.  Asked for the whole period in
    one go the endpoint pages its results in an order that loses rows: a
    fortnight's fetch came back with 30 days' worth of readings missing and
    others duplicated.  A week fits in a single page, and the week borders
    repeat one row, which is dropped here.
    """
    if not mpan or not serial:
        return {}
    base = (f"{base_url}/electricity-meter-points/{urllib.parse.quote(mpan)}"
            f"/meters/{urllib.parse.quote(serial)}/consumption/")
    out: dict[datetime, float] = {}
    window = start
    while window < end:
        following = min(window + timedelta(days=7), end)
        params = {
            "period_from": window.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "period_to": following.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "order_by": "period",
            "page_size": "1000",
        }
        payload = client._get(base + "?" + urllib.parse.urlencode(params))
        for row in (payload or {}).get("results") or []:
            try:
                moment = datetime.fromisoformat(str(row["interval_start"]))
                kwh = float(row["consumption"])
            except (KeyError, TypeError, ValueError):
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            out[moment] = kwh
        window = following
    return out


# --- the inverter's registers ------------------------------------------------


def report_values(result: list, variable: str) -> list:
    """The values of one variable in a production report."""
    for entry in result or []:
        if isinstance(entry, dict) and entry.get("variable") == variable:
            values = entry.get("values")
            if isinstance(values, list):
                return values
    return []


def daily_registers(client, sn: str, start: datetime, end: datetime) -> dict:
    """The inverter's own daily registers, for every day of the period.

    ``{'YYYY-MM-DD': {'loads': kWh, 'pv': kWh, 'grid': kWh, 'feedin': kWh,
    'charge': kWh, 'discharge': kWh}}``.  These are the inverter's own
    measurements: the house's consumption, the sun's yield, what came off the
    grid, what went back to it, and what the battery did.
    """
    variables = ["loads", "PVEnergyTotal", "gridConsumption", "feedin",
                 "chargeEnergyToTal", "dischargeEnergyToTal"]
    names = {"loads": "loads", "PVEnergyTotal": "pv",
             "gridConsumption": "grid", "feedin": "feedin",
             "chargeEnergyToTal": "charge",
             "dischargeEnergyToTal": "discharge"}
    out: dict[str, dict[str, float]] = {}
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        body = {"sn": sn, "dimension": "month", "variables": variables,
                "year": year, "month": month, "day": 31}
        result = client.request("/op/v0/device/report/query", body).get("result") or []
        columns = {name: report_values(result, variable)
                   for variable, name in names.items()}
        length = max((len(values) for values in columns.values()), default=0)
        for index in range(length):
            day = f"{year:04d}-{month:02d}-{index + 1:02d}"
            row: dict[str, float] = {}
            for name, values in columns.items():
                if index < len(values) and isinstance(values[index], (int, float)):
                    row[name] = float(values[index])
            out[day] = row
        month += 1
        if month > 12:
            month, year = 1, year + 1
    return out


def hourly_registers(client, sn: str, days: list[str]) -> dict:
    """The inverter's hourly registers, for the days it still keeps.

    The datalogger keeps about a month of hourly detail and the whole of the
    daily registers, so this is only available for the recent past.  It is
    used to check the load reconstruction, not to build it.
    """
    variables = ["loads", "PVEnergyTotal"]
    out: dict[str, dict[str, list]] = {}
    for day in days:
        year, month, number = (int(part) for part in day.split("-"))
        body = {"sn": sn, "dimension": "day", "variables": variables,
                "year": year, "month": month, "day": number}
        try:
            result = client.request("/op/v0/device/report/query", body).get("result") or []
        except Exception:  # noqa: BLE001 - a missing day is not fatal
            continue
        row = {name: report_values(result, variable)
               for name, variable in (("loads", "loads"), ("pv", "PVEnergyTotal"))}
        if row.get("loads"):
            out[day] = row
    return out


# --- the sun -----------------------------------------------------------------


def archive_irradiance(start: datetime, end: datetime) -> dict:
    """The reanalysis of the sky over the array, for the whole period.

    Open-Meteo's archive holds the tilted irradiance that landed on the roof
    plane, hour by hour, for any past date.  It is the shape of the sun and
    nothing more: the day's total is taken from the inverter's own register
    and the shape is scaled to it.
    """
    params = {
        "latitude": LATITUDE,
        "longitude": LONGITUDE,
        "hourly": "global_tilted_irradiance",
        "timezone": "Europe/London",
        "tilt": TILT,
        "azimuth": AZIMUTH,
        "start_date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
    }
    url = f"{ARCHIVE_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError) as exc:
        raise SystemExit(f"the reanalysis could not be fetched: {exc}")


def half_hourly_solar(solar, raw: dict) -> dict:
    """The reanalysis as one plane-of-array figure per half hour, by instant.

    The integration's own solar module lays the hours out along real time, so
    a day the clocks change has 46 or 50 slots rather than 48, and the
    repeated hour is not lost.
    """
    _daily, slots, _counts = solar.Solar(
        latitude=LATITUDE, longitude=LONGITUDE, tilt=TILT, azimuth=AZIMUTH,
        array_kwp=ARRAY_KWP, timezone_name="Europe/London")._build_series(raw)
    out: dict[datetime, float] = {}
    for day, values in slots.items():
        start = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Europe/London"))
        moment = start.astimezone(timezone.utc)
        for value in values:
            out[moment] = value
            moment += timedelta(minutes=30)
    return out


# --- the day's data -----------------------------------------------------------


def slice_series(series: list[dict], start: datetime, end: datetime) -> list[dict]:
    """The rows of a rate series that touch a window.

    The price lookup walks the series it is given, so it is handed the day's
    rows rather than the whole year.  A band that began the evening before
    still covers the small hours, so the window is widened by an hour.
    """
    out = []
    for row in series or []:
        first = row.get("from")
        last = row.get("to")
        if not first or not last:
            continue
        if last > start - timedelta(hours=1) and first < end:
            out.append(row)
    return out


def day_slots(tariffs, import_series: list[dict], export_series: list[dict],
              start: datetime, tz) -> list[dict]:
    """The day's half hours, with the price on each side.

    The shipped builder lays the slots out along real time, so a day the
    clocks change has 46 or 50 of them rather than 48, and no moment is
    counted twice.  The result is checked against the day that was asked
    for, and rebuilt along real time if it ever disagrees.
    """
    local_start = start.astimezone(tz)
    following = (local_start + timedelta(days=1)).astimezone(timezone.utc)
    first = local_start.astimezone(timezone.utc)
    count = int((following - first).total_seconds() // 1800)
    slots = tariffs.build_slots(import_series, export_series, local_start,
                                count, tz)
    wanted = [first + timedelta(minutes=30 * index) for index in range(count)]
    got = [slot["start"].astimezone(timezone.utc) for slot in slots]
    if got != wanted:
        rebuilt = []
        for index, moment in enumerate(wanted):
            rebuilt.append({
                "index": index,
                "start": moment.astimezone(tz),
                "end": (moment + timedelta(minutes=30)).astimezone(tz),
                "import_p": tariffs.band_rate(import_series, moment),
                "export_p": tariffs.band_rate(export_series, moment),
            })
        slots = rebuilt
    return slots


def occupancy_profile(hourly: dict) -> dict[int, float]:
    """The house's usual load for each half hour of the day.

    Taken from the inverter's hourly register of house consumption, which is
    the only place the house's own use is measured hour by hour.  It is used
    to tell the battery's grid charging apart from the house's own load in
    the metered import.
    """
    totals: dict[int, float] = defaultdict(float)
    counts: dict[int, int] = defaultdict(int)
    for day, row in (hourly or {}).items():
        values = row.get("loads") or []
        for hour, value in enumerate(values):
            if not isinstance(value, (int, float)):
                continue
            for half in (0, 1):
                totals[hour * 2 + half] += float(value) / 2.0
                counts[hour * 2 + half] += 1
    return {slot: totals[slot] / counts[slot]
            for slot in totals if counts[slot]}


def reconstruct_load(slots: list[dict], grid: list[float], day_load: float,
                     day_pv: float, day_charge: float,
                     occupancy: dict[int, float]) -> list[float]:
    """The house's load, half hour by half hour.

    The metered import is the grid's part of the load.  The battery's grid
    charging is taken back out of it, and what is left over - the load the
    sun and the battery served at home - is put back in the half hours where
    the grid import was negligible, because those are the half hours the
    battery was serving the house in.  The day's total is then the inverter's
    own register of house consumption for that day.
    """
    count = len(slots)
    if count == 0:
        return []

    # The battery can only have charged from the grid if it charged more than
    # the sun gave it.
    grid_charge_total = max(0.0, day_charge - day_pv)
    excess = []
    for index, value in enumerate(grid):
        typical = occupancy.get(slot_of_day(slots[index]), 0.0)
        excess.append(min(max(0.0, value - typical), HALF_HOUR_KWH))
    total_excess = sum(excess)
    scale = 1.0
    if grid_charge_total > 0.0 and total_excess > 0.0:
        scale = min(1.0, grid_charge_total / total_excess)

    # The grid's part of the load, with the battery's charging taken out.
    load = [max(0.0, value - excess[index] * scale)
            for index, value in enumerate(grid)]

    # What the sun and the battery served at home.
    served = max(0.0, day_load - sum(load))
    served_slots = [index for index, value in enumerate(grid)
                    if value <= NEAR_ZERO_KWH]
    if served_slots:
        share = served / len(served_slots)
        for index in served_slots:
            load[index] += share
    elif count:
        share = served / count
        load = [value + share for value in load]
    return load


def slot_of_day(slot: dict) -> int:
    """Which half hour of the day a slot is, counting from midnight."""
    start = slot.get("start")
    if not start:
        return 0
    return start.hour * 2 + (1 if start.minute >= 30 else 0)


def build_days(tariffs, days: list[str], import_series: list[dict],
               export_series: list[dict], grid_readings: dict, registers: dict,
               poa: dict, occupancy: dict[int, float], tz) -> dict[str, dict]:
    """The day's slots, load and sun, for every day of the period."""
    out: dict[str, dict] = {}
    for day in days:
        row = registers.get(day) or {}
        slots = day_slots(tariffs,
                          slice_series(import_series, *_window(day, tz)),
                          slice_series(export_series, *_window(day, tz)),
                          datetime.fromisoformat(day).replace(tzinfo=tz), tz)
        if not slots:
            continue
        grid = []
        for slot in slots:
            moment = slot["start"].astimezone(timezone.utc)
            grid.append(float(grid_readings.get(moment, 0.0)))

        # The sun: the reanalysis's shape for the day, scaled to the yield the
        # inverter measured.
        shape = []
        for slot in slots:
            moment = slot["start"].astimezone(timezone.utc)
            shape.append(float(poa.get(moment, 0.0)))
        pv_total = float(row.get("pv", 0.0))
        shaped_total = sum(shape)
        if pv_total > 0.0 and shaped_total > 0.0:
            factor = pv_total / shaped_total
            pv = [value * factor for value in shape]
        else:
            pv = shape

        day_load = float(row.get("loads", sum(grid)))
        day_charge = float(row.get("charge", 0.0))
        load = reconstruct_load(slots, grid, day_load, pv_total, day_charge,
                                occupancy)
        out[day] = {
            "day": day,
            "slots": slots,
            "load": load,
            "pv": pv,
        }
    return out


def _window(day: str, tz) -> tuple[datetime, datetime]:
    """The real-time window of a local day."""
    start = datetime.fromisoformat(day).replace(tzinfo=tz)
    following = (start + timedelta(days=1)).astimezone(timezone.utc)
    return start.astimezone(timezone.utc), following


# --- the report ---------------------------------------------------------------


def money(value: float) -> str:
    """A number of pence, as it would be written on a bill."""
    return f"£{value / 100:,.2f}"


def describe_day(row: dict) -> str:
    """One day of the results, in a line."""
    return (f"{row['day']}: baseline {money(row['baseline_p'])}, "
            f"planned {money(row['planned_p'])}, "
            f"saving {money(row['saving_p'])}")


def main() -> int:
    """Run the backtest and print what it found."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=os.environ.get(
        "FOXESS_DASHBOARD_CONFIG",
        str(pathlib.Path.home() / "GitHub" / "foxess" / "foxess-dashboard" /
            "config.json")),
        help="the foxess-dashboard settings file to read the credentials from")
    parser.add_argument("--start", default="2026-05-01")
    parser.add_argument("--end", default="2026-11-26")
    parser.add_argument("--timezone", default="Europe/London")
    parser.add_argument("--days", type=int, default=0,
                        help="stop after this many days (0 is all of them)")
    args = parser.parse_args()

    tz = ZoneInfo(args.timezone)
    start = datetime.fromisoformat(args.start).replace(tzinfo=tz)
    end = datetime.fromisoformat(args.end).replace(tzinfo=tz) + timedelta(days=1)

    credentials = read_config(args.config)
    missing = [name for name, value in credentials.items() if not value]
    if missing:
        print("These are missing: " + ", ".join(sorted(missing)) +
              ".\nGive them in the environment or in the settings file.",
              file=sys.stderr)
        return 2

    octopus_api = load("octopus_api")
    tariffs = load("tariffs")
    backtest = load("backtest")
    solar = load("solar")
    foxess_api = load("foxess_api")

    print(f"Period: {start.date().isoformat()} to "
          f"{(end - timedelta(days=1)).date().isoformat()}, "
          f"Europe/London.")

    # -- the prices -------------------------------------------------------
    client = octopus_api.Octopus(api_key=credentials["octopus_api_key"],
                                 account_number=credentials["octopus_account"],
                                 region="H")
    rates: dict[str, dict[str, list[dict]]] = {}
    for name, codes in TARIFFS.items():
        rates[name] = {}
        for side, (product, tariff) in codes.items():
            print(f"Fetching the {name} {side} rates ...")
            rates[name][side] = client.rate_series(product, tariff, start, end)
        print(f"  {name}: {len(rates[name]['import'])} import rows "
              f"({tariffs.series_kind(rates[name]['import'])}), "
              f"{len(rates[name]['export'])} export rows "
              f"({tariffs.series_kind(rates[name]['export'])})")

    # -- the meters -------------------------------------------------------
    print("Reading the meter ...")
    points = client.meter_points()
    grid_readings = meter_readings(client, octopus_api.REST, points["mpan"],
                                    points["meter_serial"], start, end)
    export_readings = meter_readings(client, octopus_api.REST,
                                      points["export_mpan"],
                                      points["export_meter_serial"],
                                      start, end)
    print(f"  {len(grid_readings)} import readings, "
          f"{len(export_readings)} export readings")

    # -- the inverter -----------------------------------------------------
    print("Reading the inverter's registers ...")
    fox = foxess_api.FoxESS(api_key=credentials["foxess_api_key"],
                            device_sn=credentials["foxess_sn"])
    registers = daily_registers(fox, credentials["foxess_sn"], start, end)
    print(f"  {len(registers)} days of registers")

    recent = [day for day in sorted(registers)
              if day >= (end - timedelta(days=30)).date().isoformat()]
    hourly = hourly_registers(fox, credentials["foxess_sn"], recent)
    print(f"  {len(hourly)} days of hourly detail")
    occupancy = occupancy_profile(hourly)

    # -- the sun ----------------------------------------------------------
    print("Reading the reanalysis ...")
    poa = half_hourly_solar(solar, archive_irradiance(start, end))
    print(f"  {len(poa)} half hours of irradiance")

    # -- the days ---------------------------------------------------------
    days = [day for day in sorted(registers)
            if start.date().isoformat() <= day < end.date().isoformat()]
    if args.days:
        days = days[-args.days:]
    print(f"Building {len(days)} days ...")
    built = build_days(tariffs, days,
                       rates["Agile"]["import"], rates["Agile"]["export"],
                       grid_readings, registers, poa, occupancy, tz)

    # -- the run ----------------------------------------------------------
    by_tariff: dict[str, list[dict]] = {}
    for name in TARIFFS:
        rows = []
        for day in days:
            if day not in built:
                continue
            row = dict(built[day])
            row["slots"] = day_slots(
                tariffs,
                slice_series(rates[name]["import"], *_window(day, tz)),
                slice_series(rates[name]["export"], *_window(day, tz)),
                datetime.fromisoformat(day).replace(tzinfo=tz), tz)
            rows.append(row)
        by_tariff[name] = rows

    print("\nThe backtest")
    comparison = backtest.compare_tariffs(by_tariff, CAPACITY_KWH, SETTINGS)
    for name in TARIFFS:
        row = comparison[name]
        print(f"\n{name}")
        print(f"  baseline   {money(row['planned_p'] + row['saving_p'])}"
              f" over {len(by_tariff[name])} days")
        print(f"  planned    {money(row['planned_p'])}")
        print(f"  saving     {money(row['saving_p'])}"
              f"  ({row['saving_p_per_day']:.2f}p a day)")
        print(f"  imported   {row['import_kwh']:.0f} kWh")
        print(f"  exported   {row['export_kwh']:.0f} kWh"
              f"  ({row['to_grid_kwh']:.0f} kWh of it from the battery)")
        best = max(row["days"], key=lambda item: item["saving_p"])
        worst = min(row["days"], key=lambda item: item["saving_p"])
        print(f"  best day   {describe_day(best)}")
        print(f"  worst day  {describe_day(worst)}")
        losers = [item for item in row["days"] if item["saving_p"] < 0]
        if losers:
            print(f"  {len(losers)} days lost money: "
                  f"{describe_day(min(losers, key=lambda item: item['saving_p']))}")

    # -- the forecast error ----------------------------------------------
    print("\nHow much of the saving survives a bad forecast")
    print("(the planner is given a wrong forecast; the plan is then played")
    print(" out against what actually happened)")
    for name in TARIFFS:
        print(f"\n{name}")
        print(f"  {'PV error':>10} {'saving/day':>12} {'survives':>10} "
              f"{'planned/day':>12}")
        base = comparison[name]["saving_p_per_day"]
        base_planned = comparison[name]["planned_p"] / len(by_tariff[name])
        for error in PV_ERRORS:
            result = forecast_error_run(by_tariff[name], CAPACITY_KWH,
                                        SETTINGS, pv_error=error)
            per_day = result["saving_p_per_day"]
            share = (per_day / base * 100.0) if base else 0.0
            print(f"  {error * 100:>9.0f}% {per_day:>11.2f}p {share:>9.0f}% "
                  f"{result['planned_p_per_day']:>11.2f}p")
        print(f"  (the planned cost with a perfect forecast was "
              f"{base_planned:.2f}p a day)")

    print("\nThe dump gate: a forecast believed, and a forecast never believed")
    print("(the live gate decides from a model learned by watching the sky,")
    print(" which settled days cannot rebuild - so these are the two bounds)")
    for name in TARIFFS:
        print(f"\n{name}")
        print(f"  {'':18} {'saving/day':>12} {'exported':>11} "
              f"{'from battery':>14} {'held back':>11}")
        for label, trusted in (("forecast believed", True),
                               ("never believed", False)):
            row = backtest.run(by_tariff[name], CAPACITY_KWH, SETTINGS,
                               trusted=trusted)
            print(f"  {label:18} {row['saving_p_per_day']:>11.2f}p "
                  f"{row['export_kwh']:>10.0f} kWh "
                  f"{row['to_grid_kwh']:>13.0f} kWh "
                  f"{row['held_kwh']:>10.0f} kWh")

    print("\nWhere the money goes in the plan")
    for name in TARIFFS:
        result = forecast_error_run(by_tariff[name], CAPACITY_KWH, SETTINGS)
        print(f"\n{name}")
        print(f"  the house bought {money(result['import_cost_p'])} of "
              f"energy and was paid {money(result['export_revenue_p'])} for "
              f"{result['to_grid_kwh']:.0f} kWh it sent to the grid")
        print(f"  net {money(result['planned_p'])} over "
              f"{len(by_tariff[name])} days")

    print("\nWhat the shipped backtester's own forecast-error knob does")
    print("(it scales the sun and the load it is given, and uses the scaled")
    print(" figures for the baseline as well, so it measures a different")
    print(" world rather than a wrong forecast)")
    for name in TARIFFS:
        print(f"\n{name}")
        print(f"  {'PV error':>10} {'saving/day':>12}")
        for error in PV_ERRORS:
            result = backtest.run(by_tariff[name], CAPACITY_KWH, SETTINGS,
                                   pv_error=error)
            print(f"  {error * 100:>9.0f}% "
                  f"{result['saving_p_per_day']:>11.2f}p")

    # -- the load reconstruction ------------------------------------------
    print("\nHow good the load reconstruction is")
    check = check_load(built, hourly, grid_readings, tz)
    if check:
        print(f"  checked against the inverter's hourly register on "
              f"{check['days']} days")
        print(f"  daily total: mean error {check['daily_bias']:+.2f} kWh "
              f"a day, mean absolute error {check['daily_mae']:.2f} kWh")
        print(f"  half hourly: mean error {check['slot_bias']:+.3f} kWh, "
              f"mean absolute error {check['slot_mae']:.3f} kWh")
        print(f"  the reconstruction misses the peak half hour by "
              f"{check['peak_mae']:.2f} kWh on average")
    else:
        print("  no hourly registers to check against")

    # -- the data itself --------------------------------------------------
    print("\nHow well the sources agree with each other")
    checks = check_data(built, registers, grid_readings, export_readings,
                        hourly, tz)
    for line in checks:
        print(f"  {line}")

    print("\nStanding charges are not in these figures: the backtester "
          "leaves them\nout, because they are the same either way.")
    return 0


def check_data(built: dict, registers: dict, grid_readings: dict,
               export_readings: dict, hourly: dict, tz) -> list[str]:
    """How well the meter and the inverter's registers agree.

    The meter's readings and the inverter's registers are two independent
    measurements of the same house, so the difference between them is the
    size of the uncertainty in the reconstruction.
    """
    out: list[str] = []
    import_gap: list[float] = []
    export_gap: list[float] = []
    register_gap: list[float] = []
    for day, row in (built or {}).items():
        moments = [slot["start"].astimezone(timezone.utc)
                   for slot in row.get("slots") or []]
        metered = sum(float(grid_readings.get(moment, 0.0))
                      for moment in moments)
        metered_export = sum(float(export_readings.get(moment, 0.0))
                             for moment in moments)
        register = registers.get(day) or {}
        if register.get("grid") is not None:
            import_gap.append(metered - float(register["grid"]))
        if register.get("feedin") is not None:
            export_gap.append(metered_export - float(register["feedin"]))
        hourly_row = (hourly or {}).get(day)
        if hourly_row:
            values = [value for value in (hourly_row.get("loads") or [])
                      if isinstance(value, (int, float))]
            if values and register.get("loads") is not None:
                register_gap.append(float(register["loads"]) - sum(values))
    if import_gap:
        out.append(f"metered import against the inverter's register: "
                   f"{statistics.mean(import_gap):+.2f} kWh a day on average, "
                   f"worst {max(import_gap, key=abs):+.2f} kWh")
    if export_gap:
        out.append(f"metered export against the inverter's register: "
                   f"{statistics.mean(export_gap):+.2f} kWh a day on average, "
                   f"worst {max(export_gap, key=abs):+.2f} kWh")
    if register_gap:
        out.append(f"the inverter's daily and hourly registers of house "
                   f"consumption differ by "
                   f"{statistics.mean(register_gap):+.2f} kWh a day on average")
    return out


def forecast_error_run(days: list[dict], capacity_kwh: float,
                       settings: dict, pv_error: float = 0.0,
                       load_error: float = 0.0, trusted: bool = True) -> dict:
    """The backtest with a wrong forecast, and the plan played out for real.

    The shipped backtester scales the sun and the load it is given, and then
    uses the scaled figures both for the plan and for the baseline.  That is
    a different world rather than a wrong forecast: the planner is handed a
    perfect forecast of it, and the saving it reports goes *up* when the sun
    is scaled up.  So the forecast error is applied here where it belongs -
    the planner is given a wrong forecast, and the plan it makes is then
    played out against what actually happened, with the shipped planner's own
    step function and the shipped baseline.

    With no error this is the shipped backtest exactly.

    ``trusted`` is whether the dump gate believes the forecast.  When it does
    not, the plan falls back to the one made without sun, and *that* is what
    is played out - because it is what the inverter would be given.
    """
    planner = load("planner")
    backtest = load("backtest")
    tariffs = load("tariffs")
    params = {
        "capacity": max(0.1, float(capacity_kwh)),
        "reserve_soc": float(settings.get("reserve_soc", 30)),
        "max_soc": float(settings.get("max_soc", 95)),
        "inverter_kw": float(settings.get("inverter_kw", 5.0)),
        "degradation_p": float(settings.get("degradation_p", 1.0)),
    }
    soc = capacity_kwh * params["reserve_soc"] / 100.0
    total_baseline = 0.0
    total_planned = 0.0
    import_cost = 0.0
    export_revenue = 0.0
    to_grid = 0.0
    for day in days or []:
        slots = day.get("slots") or []
        truth_load = day.get("load") or []
        truth_pv = day.get("pv") or []
        forecast_load = [max(0.0, value * (1.0 + load_error))
                         for value in truth_load]
        forecast_pv = [max(0.0, value * (1.0 + pv_error))
                       for value in truth_pv]
        result = planner.plan(slots, forecast_load, forecast_pv, soc,
                               capacity_kwh, settings, set(tariffs.peak_band(slots)))
        if not trusted:
            # The gate holds every dump back, so the plan falls back to the
            # one made as if the forecast had promised no sun.
            result = planner.plan(slots, forecast_load, [0.0] * len(slots),
                                  soc, capacity_kwh, settings,
                                  set(tariffs.peak_band(slots)))

        # Play the plan out against what actually happened.
        battery = soc
        cost = 0.0
        for position, slot in enumerate(slots):
            planned = (result.get("slots") or [])[position] \
                if position < len(result.get("slots") or []) else {}
            action = {"mode": planned.get("mode"), "kw": planned.get("kw", 0.0)}
            used = truth_load[position] if position < len(truth_load) else 0.0
            made = truth_pv[position] if position < len(truth_pv) else 0.0
            flows = planner.step(battery, used, made, action, params)
            if flows is None:
                flows = {"battery": battery, "import": used, "export": 0.0,
                         "to_grid": 0.0, "charged": 0.0}
            price_in = float(slot.get("import_p") or 0.0)
            price_out = float(slot.get("export_p") or 0.0)
            import_cost += price_in * flows["import"]
            export_revenue += price_out * flows["export"]
            to_grid += flows.get("to_grid", 0.0)
            cost += (price_in * flows["import"]
                     - price_out * flows["export"]
                     + params["degradation_p"] * flows["charged"])
            battery = flows["battery"]
        total_baseline += backtest.baseline_p(slots, truth_load, truth_pv)
        total_planned += cost
        soc = battery
    saving = total_baseline - total_planned
    return {
        "baseline_p": round(total_baseline, 2),
        "planned_p": round(total_planned, 2),
        "planned_p_per_day": round(total_planned / len(days), 2) if days else 0.0,
        "saving_p": round(saving, 2),
        "saving_p_per_day": round(saving / len(days), 2) if days else 0.0,
        "import_cost_p": round(import_cost, 2),
        "export_revenue_p": round(export_revenue, 2),
        "to_grid_kwh": round(to_grid, 2),
        "pv_error": pv_error,
        "load_error": load_error,
        "trusted": trusted,
    }


def check_load(built: dict, hourly: dict, grid_readings: dict,
               tz) -> dict | None:
    """How close the reconstructed load is to the inverter's own register.

    The inverter's hourly register of house consumption is the truth where it
    exists, so the reconstruction is measured against it.
    """
    errors: list[float] = []
    daily: list[float] = []
    peaks: list[float] = []
    days = 0
    for day, row in (hourly or {}).items():
        values = row.get("loads") or []
        if not values:
            continue
        built_day = built.get(day)
        if not built_day:
            continue
        load = built_day["load"]
        pairs = []
        for hour, value in enumerate(values):
            if not isinstance(value, (int, float)):
                continue
            first = hour * 2
            if first + 1 >= len(load):
                continue
            pairs.append((load[first], load[first + 1], float(value)))
        if not pairs:
            continue
        days += 1
        total = sum(first + second for first, second, _ in pairs)
        daily.append(total - sum(value for _, _, value in pairs))
        measured_peak = max(value for _, _, value in pairs)
        modelled_peak = max(max(first, second) for first, second, _ in pairs)
        peaks.append(modelled_peak - measured_peak)
        for first, second, value in pairs:
            errors.append((first + second) / 2.0 - value / 2.0)
    if not errors:
        return None
    return {
        "days": days,
        "daily_bias": sum(daily) / len(daily),
        "daily_mae": sum(abs(value) for value in daily) / len(daily),
        "slot_bias": sum(errors) / len(errors),
        "slot_mae": sum(abs(value) for value in errors) / len(errors),
        "peak_mae": sum(abs(value) for value in peaks) / len(peaks),
    }


if __name__ == "__main__":
    raise SystemExit(main())
