"""Two years of the house's own history.

Supabase's PostgREST API is plain HTTPS with a bearer key, so this needs
nothing but the standard library - no extra dependency, no separate service.

The history is an **optional** input to the integration. With a URL and a key
configured, it seeds the learned model from two years of real data and gives
the backtester something to run against. Without one, the integration learns
from the meter's own readings as described in the learning model, and
everything else works exactly the same.

Nothing is ever written back. The database is read, and only read.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import learning

#: How many days of history to ask for at a time. PostgREST will happily
#: return a great deal; asking in slices keeps the reply a sensible size.
PAGE_DAYS = 90


class HistoryError(Exception):
    """Raised when the history cannot be read."""


class History:
    """A reader for the house's own record.

    The table is expected to hold a timestamp and, optionally, production and
    consumption in kWh. The column names are configurable, because a table
    that belongs to somebody else has names nobody here chose.
    """

    def __init__(self, url: str = "", key: str = "", table: str = "",
                 time_column: str = "recorded_at",
                 production_column: str = "production_kwh",
                 consumption_column: str = "consumption_kwh",
                 timezone_name: str = "Europe/London",
                 timeout: int = 30) -> None:
        self.url = (url or "").rstrip("/")
        self.key = (key or "").strip()
        self.table = (table or "").strip()
        self.time_column = time_column
        self.production_column = production_column
        self.consumption_column = consumption_column
        self.timezone_name = timezone_name
        self.timeout = timeout
        self.last_error = ""

    @property
    def configured(self) -> bool:
        """Whether there is enough to read anything with."""
        return bool(self.url and self.key and self.table)

    # -- reading -------------------------------------------------------------

    def fetch(self, since: date, until: date) -> list[dict[str, Any]]:
        """Every row between two dates, oldest first.

        An empty list is a valid answer - a table with nothing in that window
        is not an error. A failure to reach the server is.
        """
        if not self.configured:
            return []
        columns = [self.time_column]
        for column in (self.production_column, self.consumption_column):
            if column and column != self.time_column:
                columns.append(column)
        select = ",".join(columns)
        query = urllib.parse.urlencode({
            "select": select,
            "order": f"{self.time_column}.asc",
            "limit": 20000,
        })
        url = (f"{self.url}/rest/v1/{urllib.parse.quote(self.table)}"
               f"?{query}&{self.time_column}=gte.{since.isoformat()}"
               f"&{self.time_column}=lt.{until.isoformat()}")
        request = urllib.request.Request(url, headers={
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Accept": "application/json",
        })
        try:
            with self._open(request, self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise HistoryError(f"the history server said HTTP {exc.code}: "
                               f"{detail}") from exc
        except urllib.error.URLError as exc:
            raise HistoryError(f"could not reach the history server: "
                               f"{exc.reason}") from exc
        except (ValueError, OSError) as exc:
            raise HistoryError(str(exc)) from exc
        if not isinstance(payload, list):
            raise HistoryError("the history server did not return rows")
        return payload

    @staticmethod
    def _open(request: urllib.request.Request, timeout: int) -> Any:
        """Open the request. A seam, so the reader can be tested."""
        return urllib.request.urlopen(request, timeout=timeout)

    def fetch_all(self, since: date, until: date) -> list[dict[str, Any]]:
        """Two years, in slices."""
        rows: list[dict[str, Any]] = []
        cursor = since
        while cursor < until:
            stop = min(cursor + timedelta(days=PAGE_DAYS), until)
            rows.extend(self.fetch(cursor, stop))
            cursor = stop
        return rows

    # -- making sense of it --------------------------------------------------

    def _moment(self, row: dict[str, Any]) -> datetime | None:
        """The timestamp of a row."""
        value = row.get(self.time_column)
        if value is None:
            return None
        text = str(value).replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    def _number(self, row: dict[str, Any], column: str) -> float:
        """A number from a row, or zero."""
        value = row.get(column)
        if value is None or isinstance(value, bool):
            return 0.0
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    def daily(self, rows: list[dict[str, Any]], column: str) -> dict[str, float]:
        """The daily total of a column, by date."""
        out: dict[str, float] = {}
        for row in rows or []:
            moment = self._moment(row)
            if moment is None:
                continue
            key = moment.date().isoformat()
            out[key] = out.get(key, 0.0) + self._number(row, column)
        return out

    def half_hourly(self, rows: list[dict[str, Any]], column: str,
                    tz: Any) -> dict[tuple[str, int], float]:
        """Half-hourly readings, keyed by date and clock slot."""
        out: dict[tuple[str, int], float] = {}
        for row in rows or []:
            moment = self._moment(row)
            if moment is None:
                continue
            local = moment.astimezone(tz)
            key = (local.date().isoformat(), local.hour * 2
                   + (0 if local.minute < 30 else 1))
            out[key] = out.get(key, 0.0) + self._number(row, column)
        return out

    def observations(self, rows: list[dict[str, Any]], column: str,
                     tz: Any) -> list[dict[str, Any]]:
        """Half-hourly readings as the learning model wants them."""
        out: list[dict[str, Any]] = []
        for (day, slot), value in sorted(self.half_hourly(rows, column, tz).items()):
            out.append({"slot": slot, "kwh": value, "day": day})
        return out

    def seed(self, state: dict[str, Any], rows: list[dict[str, Any]],
             tz: Any) -> dict[str, Any]:
        """Fold a history into the learned model.

        The observations go in as they are, in date order, so the model's
        online update ends up reflecting the most recent two years rather
        than an average of all of them. The daily scale is set from the
        overall totals rather than learned, because there is nothing to
        learn it from.
        """
        observations = self.observations(rows, self.consumption_column, tz)
        learning.update_load(state, observations)

        days = sorted({observation["day"] for observation in observations})
        profile_total = learning.profile_total(state)
        if profile_total > 0 and days:
            # The most recent month is the one the scale should follow.
            recent = days[-31:]
            recent_total = sum(
                observation["kwh"] for observation in observations
                if observation["day"] in recent)
            if recent_total > 0:
                learning.update_scale(state, recent_total, profile_total)
        state["days"] = len(days)
        return state


def monthly_factors(pv_daily: dict[str, float],
                     poa_daily: dict[str, float]) -> dict[str, float]:
    """The array's collection factor, month by month.

    One factor across the year is a compromise across a seasonal swing of
    about eight to one: a December factor is not a June factor. Fitting it per
    month is what turns the forecast from an assumption into a measurement.

    ``factor`` is kWh collected per kWh/m² of irradiation.
    """
    months: dict[str, list[tuple[float, float]]] = {}
    for day, pv in (pv_daily or {}).items():
        poa = (poa_daily or {}).get(day)
        if poa is None:
            continue
        try:
            pv = float(pv)
            poa = float(poa)
        except (TypeError, ValueError):
            continue
        if poa < 0.4:      # a grey day is noise, not a measurement
            continue
        months.setdefault(day[:7], []).append((pv, poa))

    out: dict[str, float] = {}
    for month, samples in months.items():
        total_pv = sum(pv for pv, _poa in samples)
        total_poa = sum(poa for _pv, poa in samples)
        if total_poa > 0:
            out[month] = round(total_pv / total_poa, 4)
    return out


def factor_for_month(factors: dict[str, float], when: date,
                      fallback: float | None = None) -> float | None:
    """The factor for a month, falling back when there is nothing."""
    value = (factors or {}).get(when.strftime("%Y-%m"))
    if value:
        return value
    if fallback:
        return fallback
    values = list((factors or {}).values())
    if values:
        return sum(values) / len(values)
    return None
