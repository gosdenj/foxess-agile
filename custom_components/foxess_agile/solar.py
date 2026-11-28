"""Solar forecast for the FoxESS Agile integration - Open-Meteo, standard library only.

Open-Meteo needs no API key and is asked for the *global tilted irradiance* -
the sun that lands on the panels at their own tilt and compass direction.

Two ideas do the work.  **The array is measured, not assumed**: the inverter's
own daily PV yield is compared with the forecast's irradiation for the same
days, and the ratio of the two is the *system factor* - kWh made per kWh per
square metre of sun.  **Hours are halved into slots**: each hour is split into
the two half hours it covers, so a slot carries ``W/m² x 0.5 h / 1000`` kWh per
square metre of sun and the day's slots add up to the day's irradiation.  The
slots are local, so a clock-change day has 46 of them, or 50.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

#: Open-Meteo asks for a credit rather than payment, and needs no key.
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
USER_AGENT = "foxess-agile/1.0 (python stdlib)"
SOURCE = "open-meteo"        # where the numbers came from, for the caller
#: What a good array collects, as a share of the sun that lands on it; used
#: to turn the measured system factor into a size in kWp.
DEFAULT_PERFORMANCE_RATIO = 0.85
#: Below this much sun a day says more about the cloud than about the panels,
#: so such days are left out of the calibration.
MIN_POA = 0.4
#: How many comparable days are needed before a factor is fitted; with fewer
#: than this the answer would be a guess.
MIN_CALIBRATION_DAYS = 3
MIN_PLAUSIBLE_KWP = 0.3     # the size an array of this many kWp would have
MAX_PLAUSIBLE_KWP = 30.0
CALIBRATION_PAST_DAYS = 21  # how much history the calibration asks for
SLOT_MINUTES = 30           # minutes in a half-hourly slot


class SolarError(Exception):
    """Raised when the forecast cannot be fetched."""


class Solar:
    """The solar forecast for one array.

    *latitude* and *longitude* are the array's position; they default to zero
    on purpose, so a half-built configuration asks for nothing real.  *tilt* is
    the angle of the panels from the horizontal and *azimuth* their compass
    direction in Open-Meteo's convention: 0 is south, positive towards west.
    *array_kwp* is the nameplate size; it stands in for a measured factor
    until one exists.  *performance_ratio* is the share of the sun's energy a
    good array collects, and it is what the measured factor is divided by to
    give a size in kWp.  *timezone_name* is the timezone the days and slots
    are counted in - the plant's own, where the clock-change days get their 46
    or 50 slots.  *timeout* is the network timeout in seconds.
    """

    def __init__(self, latitude: float = 0.0, longitude: float = 0.0,
                 tilt: int = 35, azimuth: int = 0,
                 array_kwp: float = 0.0, performance_ratio: float = 0.85,
                 timezone_name: str = "Europe/London",
                 timeout: int = 25) -> None:
        self.latitude = float(latitude)
        self.longitude = float(longitude)
        self.tilt = max(0, min(90, int(tilt)))
        self.azimuth = self._clamp_azimuth(azimuth)
        self.array_kwp = max(0.0, float(array_kwp))
        self.performance_ratio = self._clean_ratio(performance_ratio)
        self.timezone_name = str(timezone_name or "")
        self.timeout = max(1, int(timeout))
        #: The measured system factor, or None until one has been fitted.
        self.factor: float | None = None
        self._series: tuple[dict[str, float], dict[str, list[float]],
                            dict[str, int]] | None = None

    # -- The public surface ------------------------------------------

    def forecast(self, days: int = 2, past_days: int = 21) -> dict:
        """The forecast, in the shape the planner wants it.

        Returns ``poa_kwh_m2`` (the irradiation on the roof plane for each day,
        in kWh per square metre), ``half_hourly_kwh`` (PV generation for each
        day, in kWh, one entry per half-hourly slot), ``half_hourly_slots``
        (how many slots each day has), ``calibrated``, ``factor`` (kWh per
        kWh/m², or None), ``kwp`` (the size of the array), ``source``, ``note``
        (a caveat worth reading, or '' when all is well) and
        ``half_hourly_kwh_m2`` (each slot's plane-of-array energy, before any
        factor is applied, so a caller with a factor of its own need not fetch
        again).

        The dates are local dates, so the dict covers both the *past_days* of
        history asked for and the *days* of forecast.  The slots of a day are
        in local time and in order; on a clock-change day there are 46 of them
        (clocks forward) or 50 (clocks back) rather than 48, and the real count
        is kept, because the caller has to know.  Raises :class:`SolarError`
        only when the fetch fails: an empty forecast is valid.
        """
        raw = self._fetch(days=days, past_days=past_days)
        poa_daily, slot_poa, counts = self._build_series(raw)
        self._series = (poa_daily, slot_poa, counts)
        factor = self.factor
        calibrated = factor is not None
        # kWh/m² of sun multiplied by kWh made per kWh/m² of sun.  Without a
        # measured factor the array's nameplate size and the performance
        # ratio stand in for one.
        scale = factor if calibrated else self.array_kwp * self.performance_ratio
        generation = {day: [round(value * scale, 4) for value in values]
                      for day, values in slot_poa.items()}
        kwp = (round(factor / self.performance_ratio, 2) if calibrated
               else round(self.array_kwp, 2) if self.array_kwp > 0 else None)
        return {
            "poa_kwh_m2": {day: round(v, 3) for day, v in sorted(poa_daily.items())},
            "half_hourly_kwh": generation,
            "half_hourly_slots": counts,
            "calibrated": calibrated,
            "factor": round(factor, 4) if calibrated else None,
            "kwp": kwp,
            "source": SOURCE,
            "note": self._note(calibrated, counts),
            "half_hourly_kwh_m2": {day: [round(v, 6) for v in values]
                                   for day, values in slot_poa.items()},
        }

    def calibrate(self, pv_daily: dict) -> dict:
        """Work out how much the array collects, and how big it is.

        *pv_daily* maps a local date to the inverter's own measured PV yield
        for that day, in kWh.  It is compared with the forecast's irradiation
        for the same days, and the ratio of the totals is the *system factor*:
        the kWh the array makes for every kWh per square metre of sun.  The
        size of the array in kWp is the factor divided by the performance
        ratio - the factor is a measurement, the kWp an estimate.

        Returns ``factor`` (kWh per kWh/m²), ``kwp``, ``days`` (how many days
        were compared), ``sum_ratio`` (the same aggregate ratio as ``factor``,
        under the name the dashboard's module gave it), ``low`` and ``high``
        (the smallest and largest of the per-day ratios), ``plausible``
        (whether the kWp is a sensible size) and ``note``.  Days with almost
        no sun are left out - they say more about the cloud than about the
        panels - and with fewer than three comparable days no factor is
        returned, because the answer would be a guess; the note says so.  A
        factor that is fitted is kept on the instance, so the forecasts that
        follow use it.
        """
        if self._series is None:
            try:
                raw = self._fetch(days=2, past_days=CALIBRATION_PAST_DAYS)
            except SolarError as exc:
                return self._empty(f"the forecast could not be fetched: {exc}")
            self._series = self._build_series(raw)
        poa_daily = self._series[0]
        samples: list[tuple[float, float]] = []
        for day in sorted(poa_daily):
            produced = (pv_daily or {}).get(day)
            try:
                produced = float(produced)
                poa = float(poa_daily[day])
            except (TypeError, ValueError):
                continue
            if poa < MIN_POA or produced <= 0:
                continue
            samples.append((poa, produced))
        if len(samples) < MIN_CALIBRATION_DAYS:
            return self._empty(
                f"only {len(samples)} comparable day(s) so far - at least "
                f"{MIN_CALIBRATION_DAYS} are needed before a factor can be "
                "fitted, so none is guessed", days=len(samples))
        total_poa = sum(poa for poa, _ in samples)
        total_pv = sum(pv for _, pv in samples)
        factor = total_pv / total_poa
        kwp = factor / self.performance_ratio
        ratios = sorted(pv / poa for poa, pv in samples)
        self.factor = factor
        return {
            "factor": round(factor, 4),
            "kwp": round(kwp, 2),
            "days": len(samples),
            "sum_ratio": round(factor, 4),
            "low": round(ratios[0], 4),
            "high": round(ratios[-1], 4),
            "plausible": MIN_PLAUSIBLE_KWP <= kwp <= MAX_PLAUSIBLE_KWP,
            "note": self._size_note(kwp),
        }

    def forecast_kwh(self, factor: float | None = None) -> dict:
        """The forecast's half-hourly PV generation, in kWh.

        A convenience wrapper around :meth:`forecast`: it returns only what
        the planner needs, with the calibration applied.  *factor* overrides
        the fitted factor for this call only; without one the fitted factor is
        used, and without a fitted factor the forecast falls back to the
        configured array size times the performance ratio and says so in
        ``note``.  Returns ``half_hourly_kwh`` (a list of kWh per slot, one
        list per local date), ``calibrated``, ``factor`` and ``note``.
        """
        return self.scale_forecast(self.forecast(), factor)

    def scale_forecast(self, full: dict, factor: float | None = None) -> dict:
        """A forecast that has already been fetched, with a factor applied.

        This is the same work :meth:`forecast_kwh` does, split out so that a
        caller which needs the forecast's irradiation *before* it knows which
        factor to apply - because the factor is fitted per month, and the
        irradiation is what it is fitted against - does not have to fetch the
        sky twice.
        """
        used = factor if factor is not None else self.factor
        if used is None:
            return {
                "half_hourly_kwh": full["half_hourly_kwh"],
                "calibrated": False,
                "factor": None,
                "note": full["note"],
            }
        kwp = used / self.performance_ratio
        return {
            "half_hourly_kwh": {
                day: [round(value * used, 4) for value in values]
                for day, values in full["half_hourly_kwh_m2"].items()
            },
            "calibrated": True,
            "factor": round(used, 4),
            "note": self._size_note(kwp),
        }

    # -- Talking to Open-Meteo ---------------------------------------

    def _fetch(self, days: int, past_days: int) -> dict:
        """One call for the sun on the roof."""
        params = {"latitude": round(self.latitude, 4),
                  "longitude": round(self.longitude, 4),
                  "hourly": "global_tilted_irradiance",
                  "timezone": "auto", "tilt": self.tilt,
                  "azimuth": self.azimuth,
                  "past_days": max(0, min(92, int(past_days))),
                  "forecast_days": max(1, min(16, int(days)))}
        url = f"{FORECAST_URL}?{urlencode(params)}"
        request = Request(url, headers={"User-Agent": USER_AGENT,
                                        "Accept": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise SolarError(f"HTTP {exc.code}: {detail}") from None
        except (URLError, OSError) as exc:
            raise SolarError(f"network: {getattr(exc, 'reason', exc)}") from None
        try:
            data = json.loads(raw)
        except ValueError:
            raise SolarError("the service sent something that is not JSON") from None
        if not isinstance(data, dict):
            raise SolarError("unexpected reply from the service")
        if data.get("error"):
            raise SolarError(str(data.get("reason") or "the request was refused"))
        return data

    # -- Turning the reply into slots --------------------------------

    def _build_series(self, raw: dict) -> tuple[dict[str, float],
                                                dict[str, list[float]],
                                                dict[str, int]]:
        """The daily irradiation and the half-hourly slots of a reply.

        Open-Meteo replies with one value per hour of the location's own local
        day, labelled by the wall clock - 24 labels a day, whatever the clocks
        did.  A local day is not always 24 hours long, so the slots are laid
        out along real time: the clock-change days get 50 and 46 slots, and
        every other day gets 48.  An hour the service has no value for - the
        archive only goes back so far - is a slot of zero, so the shape of a
        day is the shape of the day and not of the data; a day with nothing in
        it at all is left out.
        """
        # With no usable timezone the labels are read as UTC, which leaves
        # the reply's own 24 hours and 48 slots a day.
        reply_zone = self._zone(raw.get("timezone")) or timezone.utc
        target = self._zone(self.timezone_name) or reply_zone
        values: dict[datetime, float] = {}
        for label, watts in self._hours(raw):
            values[label.replace(minute=0, second=0, microsecond=0)] = watts
        moments: list[datetime] = []
        for label in values:
            moments.extend(self._resolve(label, reply_zone))
        if not moments:
            return {}, {}, {}
        moments.sort()
        daily: dict[str, float] = {}
        slots: dict[str, list[float]] = {}
        day = moments[0].astimezone(target).date()
        last = moments[-1].astimezone(target).date()
        while day <= last:
            nxt = day + timedelta(days=1)
            start = datetime(day.year, day.month, day.day, tzinfo=target)
            end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=target)
            start = start.astimezone(timezone.utc)
            end = end.astimezone(timezone.utc)
            count = int((end - start).total_seconds() // (SLOT_MINUTES * 60))
            row = []
            for step in range(count):
                moment = start + timedelta(minutes=SLOT_MINUTES * step)
                label = moment.astimezone(reply_zone).replace(tzinfo=None, minute=0,
                                                              second=0, microsecond=0)
                row.append(values.get(label, 0.0) * SLOT_MINUTES / 60 / 1000)
            key = day.isoformat()
            slots[key] = row
            daily[key] = sum(row)
            day = nxt
        return daily, slots, {day: len(v) for day, v in slots.items()}

    @staticmethod
    def _hours(raw: dict) -> list[tuple[datetime, float]]:
        """The reply's hours as (local label, W/m²), duplicates left out."""
        hourly = raw.get("hourly") or {}
        rows: list[tuple[datetime, float]] = []
        seen: set[datetime] = set()
        for stamp, value in zip(hourly.get("time") or [],
                                hourly.get("global_tilted_irradiance") or []):
            if value is None:
                continue
            try:
                label = datetime.fromisoformat(str(stamp))
                watts = float(value)
            except (TypeError, ValueError):
                continue
            if label not in seen:
                seen.add(label)
                rows.append((label, watts))
        return rows

    @staticmethod
    def _resolve(label: datetime, zone: ZoneInfo) -> list[datetime]:
        """The real instants a local wall-clock label stands for.

        Normally one.  On the day the clocks go back the hour happens twice
        and there are two; on the day they go forward there are none.
        """
        first = label.replace(tzinfo=zone, fold=0)
        second = label.replace(tzinfo=zone, fold=1)
        if first.utcoffset() == second.utcoffset():
            return [first.astimezone(timezone.utc)]
        back_first = first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
        back_second = second.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
        if back_first == label and back_second == label:
            return [first.astimezone(timezone.utc), second.astimezone(timezone.utc)]
        if back_first == label:
            return [first.astimezone(timezone.utc)]
        if back_second == label:
            return [second.astimezone(timezone.utc)]
        return []      # the hour does not happen here

    # -- Odds and ends ------------------------------------------------

    def _note(self, calibrated: bool, counts: dict[str, int]) -> str:
        """The caveat a caller should read, or '' when all is well."""
        parts: list[str] = []
        if not calibrated:
            if self.array_kwp > 0:
                parts.append(f"uncalibrated: no factor has been measured yet, so "
                             f"the sun is turned into kWh with the configured "
                             f"array size ({self.array_kwp:g} kWp x "
                             f"{self.performance_ratio:g}) rather than a measured "
                             f"factor - run calibrate()")
            else:
                parts.append("uncalibrated: no factor has been measured and no "
                             "array size is set, so every slot is zero - set "
                             "array_kwp or run calibrate()")
        odd = {day: count for day, count in counts.items() if count != 48}
        if odd:
            parts.append("the clock changes on " +
                         ", ".join(f"{day} ({count} slots)"
                                   for day, count in sorted(odd.items())))
        return "; ".join(parts)

    @staticmethod
    def _size_note(kwp: float) -> str:
        """The caveat about a size in kWp, or '' when it is a sensible one."""
        if MIN_PLAUSIBLE_KWP <= kwp <= MAX_PLAUSIBLE_KWP:
            return ""
        return (f"{kwp:.1f} kWp is outside the plausible range of "
                f"{MIN_PLAUSIBLE_KWP}-{MAX_PLAUSIBLE_KWP} kWp")

    @staticmethod
    def _empty(note: str, days: int = 0) -> dict:
        """A calibration that found nothing - a factor is never guessed."""
        return {"factor": None, "kwp": None, "days": days, "sum_ratio": None,
                "low": None, "high": None, "plausible": False, "note": note}

    @staticmethod
    def _clamp_azimuth(value: Any) -> int:
        """Open-Meteo only accepts an azimuth between -180 and 180."""
        try:
            value = int(round(float(value)))
        except (TypeError, ValueError):
            return 0
        if value < -180 or value > 180:
            value = ((value + 180) % 360) - 180
        return value

    @staticmethod
    def _clean_ratio(value: Any) -> float:
        """The performance ratio, if it is a sensible one."""
        try:
            ratio = float(value)
        except (TypeError, ValueError):
            return DEFAULT_PERFORMANCE_RATIO
        return ratio if 0.3 < ratio < 1.0 else DEFAULT_PERFORMANCE_RATIO

    @staticmethod
    def _zone(name: Any) -> ZoneInfo | None:
        """A timezone by name, if the name is one that is known."""
        if not name:
            return None
        try:
            return ZoneInfo(str(name))
        except (ZoneInfoNotFoundError, ValueError, OSError):
            return None
