"""Tariffs: which prices apply, and when.

Octopus publishes two shapes of price series. Agile is half-hourly - 48 rows a
day, each with its own price. Flux is banded - three or four rows a day, each
covering many hours, one of which straddles midnight. From here on they are
the same thing: one price per half hour, in local time.

The local clock matters. Octopus settles on the UK clock, the inverter's
schedule is in the account's local time, and the plant reports
``ianaTimezone: Europe/London`` - so a slot boundary is the same moment on
all three. On a clock-change day there are 46 or 50 of them, and nothing here
assumes 48.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .const import DEFAULT_REGION, PEAK_HOURS
from .octopus_api import band_rate, product_for_tariff_code, region_from_tariff_code

#: The products this integration knows how to price, and the tariff code
#: pattern for each. The region letter is filled in at runtime.
KNOWN_PRODUCTS = {
    "agile_import": ("AGILE-24-10-01", "E-1R-AGILE-24-10-01-{region}"),
    "agile_export": ("AGILE-OUTGOING-19-05-13", "E-1R-AGILE-OUTGOING-19-05-13-{region}"),
    "flux_import": ("FLUX-IMPORT-23-02-14", "E-1R-FLUX-IMPORT-23-02-14-{region}"),
    "flux_export": ("FLUX-EXPORT-23-02-14", "E-1R-FLUX-EXPORT-23-02-14-{region}"),
    "outgoing_export": ("OUTGOING-VAR-24-10-26", "E-1R-OUTGOING-VAR-24-10-26-{region}"),
}


def product_for(product_key: str) -> str:
    """The product code for a known product key."""
    entry = KNOWN_PRODUCTS.get(product_key)
    return entry[0] if entry else ""


def tariff_code(product_key: str, region: str = DEFAULT_REGION) -> str:
    """The tariff code for a product in a region."""
    entry = KNOWN_PRODUCTS.get(product_key)
    if not entry:
        return ""
    return entry[1].format(region=(region or DEFAULT_REGION).strip().upper())


def is_banded(series: list[dict]) -> bool:
    """True when the series is in bands rather than half hours.

    A band covers more than an hour; a half-hourly row does not.
    """
    for row in series or []:
        start, end = row.get("from"), row.get("to")
        if not start or not end:
            continue
        if (end - start) > timedelta(hours=1):
            return True
    return False


def series_kind(series: list[dict]) -> str:
    """'banded' or 'half-hourly', for display."""
    return "banded" if is_banded(series) else "half-hourly"


def build_slots(import_series: list[dict], export_series: list[dict],
                start: datetime, count: int, tz: Any) -> list[dict]:
    """The next *count* half hours, with the price on each side.

    The series is asked about each moment rather than being walked in step,
    so a band that began the evening before still covers the small hours.

    Slots whose price is not published come back with ``None`` for that side;
    the planner leaves them alone.
    """
    local = start.astimezone(tz)
    # The half hour that is running now, not the next one. A plan written at
    # 02:07 has to cover the 02:00 slot, because that is the cheapest slot of
    # the day and the window written for it takes effect straight away.
    minute = 0 if local.minute < 30 else 30
    first = local.replace(minute=minute, second=0, microsecond=0)
    # The slots are counted in real time rather than on the wall clock.  On
    # the day the clocks go forward the hour from one to two does not happen,
    # and a slot added to the wall clock would land on it - and land on it
    # twice, because the same wall-clock hour is read twice on the day the
    # clocks go back.
    moment = first.astimezone(timezone.utc)
    slots: list[dict] = []
    for index in range(max(0, int(count))):
        begins = (moment + timedelta(minutes=30 * index)).astimezone(tz)
        slots.append({
            "index": index,
            "start": begins,
            "end": begins + timedelta(minutes=30),
            "import_p": band_rate(import_series, begins),
            "export_p": band_rate(export_series, begins),
        })
    return slots


def priced(slots: list[dict]) -> list[dict]:
    """The slots that have a price on both sides - the ones worth planning."""
    return [slot for slot in slots or []
            if slot.get("import_p") is not None and slot.get("export_p") is not None]


def peak_band(slots: list[dict], hours: float = PEAK_HOURS) -> list[int]:
    """The half hours of the window's most expensive period.

    The band is the run of half hours that costs the most to buy from -
    the dearest *hours* of the day, taken as one contiguous stretch on the
    clock rather than as the dearest half hours wherever they fall.  On Flux,
    which is banded and the same all year, that is exactly 16:00 to 19:00 at
    37.20p.  On a half-hourly tariff, where the dearest hour moves with the
    market, it is the three hours around it.

    The band is worked out on the clock and not on the window, so that a plan
    made in the middle of the evening still protects the hours of the peak
    that are left, and the ones coming tomorrow.

    The band is only returned when it is a real peak: every half hour in it
    has to be dearer than the day's average.  A day of flat prices has no
    peak, and pretending otherwise would have the planner buying early for
    nothing.
    """
    entries = []
    for index, slot in enumerate(slots or []):
        price = slot.get("import_p")
        start = slot.get("start")
        if price is None or start is None:
            continue
        tick = start.hour * 2 + (1 if start.minute >= 30 else 0)
        entries.append((index, tick, float(price)))
    if not entries:
        return []

    # What each half hour of the clock costs, and the slots that fall in it.
    clock: dict[int, list[tuple[int, float]]] = {}
    for index, tick, price in entries:
        clock.setdefault(tick, []).append((index, price))

    count = max(1, int(round(float(hours) * 2)))
    ticks = sorted(clock)
    if len(ticks) < count:
        return [index for index, _, _ in entries]

    # The dearest contiguous run of half hours on the clock, wrapping midnight.
    best_total = None
    best_run: list[int] = []
    for offset in range(len(ticks)):
        run = [ticks[(offset + step) % len(ticks)] for step in range(count)]
        total = sum(sum(price for _, price in clock[tick]) / len(clock[tick])
                    for tick in run)
        if best_total is None or total > best_total:
            best_total = total
            best_run = run

    average = sum(price for _, _, price in entries) / len(entries)
    band_prices = [sum(price for _, price in clock[tick]) / len(clock[tick])
                   for tick in best_run]
    # The epsilon is because a day of one price has an average that is a
    # rounding error below that price, and a rounding error is not a peak.
    if min(band_prices) <= average + 1e-9:
        return []

    run_set = set(best_run)
    return [index for index, tick, _ in entries if tick in run_set]


def summarise(series: list[dict]) -> dict:
    """What a tariff looks like, for the card and for diagnostics."""
    values = [row.get("p_kwh") for row in series or []
              if row.get("p_kwh") is not None]
    if not values:
        return {"rows": 0, "kind": "unknown", "min": None, "max": None, "mean": None}
    return {
        "rows": len(values),
        "kind": series_kind(series),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
        "mean": round(sum(values) / len(values), 2),
    }


__all__ = [
    "KNOWN_PRODUCTS",
    "build_slots",
    "is_banded",
    "peak_band",
    "priced",
    "product_for",
    "product_for_tariff_code",
    "region_from_tariff_code",
    "series_kind",
    "summarise",
    "tariff_code",
]
