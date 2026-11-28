"""Two years of the house's own history.

Supabase's PostgREST API is plain HTTPS with a bearer key, so this needs
nothing but the standard library - no extra dependency, no separate service.

The history is an **optional** input to the integration. With a URL and a key
configured, it seeds the learned model from two years of real data and gives
the backtester something to run against. Without one, the integration learns
the house's level from the inverter's own registers as described in the
learning model, and everything else works exactly the same.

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

    def daily(self, rows: list[dict[str, Any]], column: str,
              tz: Any = None) -> dict[str, float]:
        """The daily total of a column, by date.

        The date is the **local** date when a timezone is given.  A row
        stamped 23:00 UTC is midnight in Britain in summer, and the energy
        in it belongs to the day the house actually used it - so a table
        that stamps its rows at local midnight has to be read in local time
        or every summer row lands on the wrong day.
        """
        out: dict[str, float] = {}
        for row in rows or []:
            moment = self._moment(row)
            if moment is None:
                continue
            if tz is not None:
                key = moment.astimezone(tz).date().isoformat()
            else:
                key = moment.date().isoformat()
            out[key] = out.get(key, 0.0) + self._number(row, column)
        return out

    def granularity(self, rows: list[dict[str, Any]], tz: Any) -> str:
        """Whether the rows are a day each or a half hour each.

        A table of daily totals and a table of half-hourly readings are
        read differently: one gives the house's *level* in each month, the
        other gives the *shape* of a day.  Which it is can be told from the
        rows themselves.
        """
        days: set[Any] = set()
        counted = 0
        for row in rows or []:
            moment = self._moment(row)
            if moment is None:
                continue
            counted += 1
            days.add(moment.astimezone(tz).date())
        if not days or not counted:
            return "day"
        per_day = counted / len(days)
        return "half_hour" if per_day > 2 else "day"

    def monthly_totals(self, rows: list[dict[str, Any]], column: str,
                       tz: Any) -> dict[str, float]:
        """The house's typical use in each calendar month, a day at a time.

        The months are calendar months - "01" to "12" - and not particular
        years, because the pattern repeats and two winters are better than
        one.  Each month's own days are averaged first, so that a part
        month in one year does not outweigh a whole one in another, and the
        calendar months are then averaged across the years.

        A day's rows are summed before the month is averaged, so the answer
        is the same whether the table holds a day each or a half hour each.
        """
        per_day: dict[str, float] = {}
        for row in rows or []:
            moment = self._moment(row)
            if moment is None:
                continue
            day = moment.astimezone(tz).date().isoformat()
            per_day[day] = per_day.get(day, 0.0) + self._number(row, column)
        per_month: dict[str, list[float]] = {}
        for day, value in per_day.items():
            per_month.setdefault(day[:7], []).append(value)
        by_calendar: dict[str, list[float]] = {}
        for stamp, values in per_month.items():
            if not values:
                continue
            by_calendar.setdefault(stamp[5:7], []).append(
                sum(values) / len(values))
        return {month: sum(values) / len(values)
                for month, values in by_calendar.items() if values}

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

        A table of daily totals and a table of half-hourly readings say
        different things, and are folded in differently.

        The seasonal level - how much this house uses on an ordinary January
        against an ordinary August - comes from the history.  It is put in as
        an average, so putting it in again with fresher rows is simply
        better and nothing is lost.

        The shape of a day - how much of it is used before breakfast and how
        much after work - comes from the history too, when the history has
        half-hourly readings.  That is folded in **once**: folding two years
        of it in a second time would pull the profile back towards the past
        and undo what the inverter's hourly register has since learned.

        The observations go in as they are, in date order, so the model's
        online update ends up reflecting the most recent two years rather
        than an average of all of them. The daily scale is set from the
        recent days against the month's level, so the model knows whether
        this house is using more or less than it used to.
        """
        granularity = self.granularity(rows, tz)

        # The monthly level, whatever the granularity.  This is an average
        # that replaces the old one, so a re-seed is safe.
        totals = self.monthly_totals(rows, self.consumption_column, tz)
        if totals:
            learning.update_monthly(state, totals)

        if granularity == "day":
            # A table of daily totals gives the house's *level* in each
            # calendar month - how much this house uses on an ordinary
            # January against an ordinary August.  No number of recent
            # readings can tell you that, because recent readings are
            # recent.
            state["days"] = len(self.daily(rows, self.consumption_column, tz))
            return state

        if state.get("profile_seeded"):
            # The shape has already been folded in, and the inverter's hourly
            # register has been keeping it up to date since.  Folding it in
            # again would undo that, so only the level is refreshed.
            return state

        observations = self.observations(rows, self.consumption_column, tz)
        learning.update_load(state, observations)

        days = sorted({observation["day"] for observation in observations})
        profile_total = learning.profile_total(state)
        if days:
            # The most recent days are the ones the scale should follow, and
            # the scale is a day against a day: the month's typical use when
            # the model knows it, and the profile's own total when it does
            # not.
            recent = days[-31:]
            recent_total = sum(
                observation["kwh"] for observation in observations
                if observation["day"] in recent)
            daily_average = recent_total / len(recent)
            try:
                expected = float(state["monthly"].get(days[-1][5:7], 0.0))
            except (TypeError, ValueError):
                expected = 0.0
            if expected <= 0:
                expected = profile_total
            if daily_average > 0 and expected > 0:
                learning.update_scale(state, daily_average, expected)
        state["profile_seeded"] = True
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
