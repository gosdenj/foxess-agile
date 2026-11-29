"""FoxESS Cloud Open API client - standard library only.

Vendored into the ``foxess_agile`` Home Assistant integration.  Only
``urllib.request`` is used: no third-party HTTP client and no async, so
the module imports cleanly on a Home Assistant install and can be driven
from ``asyncio.to_thread``.  Only the Open API family (``/op/v...``) is
implemented here: a long-lived API key plus an MD5 signature, with data
freshness limited by the datalogger's upload cadence (measured: 300 s).

The signature covers the request **path** with a real CRLF -
``md5(path + "\\r\\n" + token + "\\r\\n" + timestamp)`` - and the path is
signed **without** scheme, host or query string, so query parameters go
in the URL but never into the signature.  Getting either wrong gives
``errno 40256`` ("illegal signature").

Example: ``FoxESS(api_key="YOUR_API_KEY", device_sn="YOUR_DEVICE_SN")``
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

EU_DOMAIN = "https://www.foxesscloud.com"
US_DOMAIN = "https://portal.foxesscloud.us"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

ERRNO_SIGNATURE = 40256
ERRNO_RATE_LIMIT = 40400

# Numeric fields carried inside a scheduler group's ``extraParam``.
EXTRA_NUMERIC_FIELDS = (
    "fdPwr", "fdSoc", "maxSoc", "minSocOnGrid",
    "importLimit", "exportLimit", "pvLimit", "reactivePower",
)

#: The production report's name for the array's daily energy.
PV_TOTAL_VARIABLE = "PVEnergyTotal"

#: The production report's name for the house's own consumption.
LOADS_VARIABLE = "loads"

#: The production report's name for what came off the grid.
GRID_VARIABLE = "gridConsumption"

#: The production report's name for what went back to the grid.
FEEDIN_VARIABLE = "feedin"


def _report_values(result: Any, variable: str) -> list:
    """The values of one variable in a production report.

    The report's entries come back in the order they were asked for, each
    with a name and a positional list of values.
    """
    for entry in result or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("variable") or entry.get("name")
        if name == variable:
            values = entry.get("values")
            if isinstance(values, list):
                return values
    return []


def md5(text: str) -> str:
    """Return the hex MD5 of ``text`` (UTF-8)."""
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def build_headers(path: str, token: str, lang: str = "en") -> dict[str, str]:
    """Build the Open API headers for a call to ``path``, which must be the
    bare request path - no scheme, no host, no query string - because that is
    exactly what is signed.
    """
    timestamp = str(int(time.time() * 1000))
    return {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "token": token,
        "lang": lang,
        "timestamp": timestamp,
        "signature": md5(f"{path}\r\n{token}\r\n{timestamp}"),
    }


class FoxESSError(Exception):
    """Raised when the cloud returns a non-zero errno or the network fails.

    ``errno`` carries the cloud's numeric errno, or a short string tag such as
    ``"network"`` / ``"HTTP 500"`` for transport failures; ``en`` and ``zh``
    carry the server's English and Chinese messages when it supplied them.
    """

    def __init__(self, errno: Any, en: str = "", zh: str = "") -> None:
        self.errno = errno
        self.en = en
        self.zh = zh
        super().__init__(f"errno={errno} en={en} zh={zh}")


# -- coercion helpers - the cloud is not consistent about scalar types ------

def _as_int(value: Any, default: int = 0) -> int:
    """Coerce ``value`` to an int, falling back to ``default``."""
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any) -> bool:
    """Coerce ``value`` to a bool, understanding the strings ``"0"``/``"false"``."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _rows(result: Any) -> list[dict]:
    """Normalise a paged list result into a plain list of dicts."""
    if isinstance(result, list):
        return [row for row in result if isinstance(row, dict)]
    if isinstance(result, dict) and isinstance(result.get("data"), list):
        return [row for row in result["data"] if isinstance(row, dict)]
    return []


def _extra_param(group: dict) -> dict:
    """Return a group's parameter fields as a flat dict.

    The v3 read nests them under ``extraParam``, which some firmware returns
    as a JSON *string* rather than an object, and a few builds inline them at
    the group's top level instead.  All three shapes are folded into one dict.
    """
    extra = group.get("extraParam")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            extra = {}
    if not isinstance(extra, dict):
        extra = {}
    merged = dict(extra)
    for field in EXTRA_NUMERIC_FIELDS + ("secondWorkMode",):
        if merged.get(field) is None and group.get(field) is not None:
            merged[field] = group[field]
    return merged


def normalise_groups(raw: list[dict]) -> list[dict]:
    """Turn groups from a v3 scheduler read into the canonical write shape
    documented on :meth:`FoxESS.scheduler_set`: numeric fields become ints and
    ``extraParam`` is flattened into one dict of scalars, whether the read
    nested it (as an object or a JSON string) or inlined it at the group's top
    level.

    Groups whose ``workMode`` is ``'Invalid'`` are dropped - the placeholders
    the inverter pre-allocates.  Disabled groups are kept, with ``enable``
    preserved as read so a round trip does not activate a window.  A missing
    numeric field defaults to ``0``, a missing ``secondWorkMode`` to ``''``.
    """
    groups: list[dict] = []
    for group in raw or []:
        if not isinstance(group, dict):
            continue
        work_mode = group.get("workMode")
        work_mode = "" if work_mode is None else str(work_mode)
        if work_mode == "Invalid":
            continue
        extra = _extra_param(group)
        second = extra.get("secondWorkMode")
        groups.append({
            "startHour": _as_int(group.get("startHour"), 0),
            "startMinute": _as_int(group.get("startMinute"), 0),
            "endHour": _as_int(group.get("endHour"), 0),
            "endMinute": _as_int(group.get("endMinute"), 0),
            "workMode": work_mode,
            "enable": 1 if _as_bool(group.get("enable")) else 0,
            "extraParam": {
                field: _as_int(extra.get(field), 0)
                for field in EXTRA_NUMERIC_FIELDS
            } | {"secondWorkMode": "" if second is None else str(second)},
        })
    return groups


class FoxESS:
    """Synchronous client for the FoxESS Cloud Open API.  ``api_key`` is the
    account's Open API key (sent as the ``token`` header), ``device_sn`` the
    serial number of the inverter, ``domain`` either ``EU_DOMAIN`` (Europe)
    or ``US_DOMAIN`` (US).
    """

    def __init__(self, api_key: str, device_sn: str = "",
                 domain: str = "https://www.foxesscloud.com",
                 timeout: int = 25) -> None:
        self.api_key = api_key
        self.device_sn = device_sn
        self.domain = domain.rstrip("/")
        self.timeout = timeout
        self.lang = "en"
        # Last error swallowed by a "never raise" method (scheduler_set_flag).
        self.last_error: str | None = None

    # -- low level ---------------------------------------------------------

    def request(self, path: str, body: dict | None = None,
                params: dict | None = None) -> dict:
        """Perform one signed Open API call and return the full envelope.

        The envelope is ``{"errno": 0, "msg": "success", "result": ...}``;
        errno 0 means success.  The raw envelope is returned so a caller can
        see ``result`` even when it is null - the normal answer for a schedule
        set in the mobile app.  ``params`` go in the URL but are not part of
        the signed path; only ``path`` is signed.

        Raises FoxESSError on a transport failure or a non-zero errno.
        """
        if not path.startswith("/"):
            path = "/" + path
        url = self.domain + path
        if params:
            url = f"{url}?{urlencode(params)}"
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        req = Request(url, data=payload,
                      headers=build_headers(path, self.api_key, self.lang),
                      method="POST" if payload is not None else "GET")
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise FoxESSError(f"HTTP {exc.code}", detail) from None
        except URLError as exc:
            raise FoxESSError("network", str(exc.reason)) from None

        try:
            data = json.loads(raw)
        except ValueError:
            raise FoxESSError("bad-json", raw[:300]) from None
        if not isinstance(data, dict):
            raise FoxESSError("bad-envelope", str(data)[:300])

        errno = data.get("errno")
        if errno not in (0, None):
            raise FoxESSError(
                errno, str(data.get("en") or ""), str(data.get("zh_CN") or ""))
        return data

    # -- discovery ---------------------------------------------------------

    def plant_list(self) -> list[dict]:
        """Return the plants on the account; each item carries at least
        ``name`` and ``ianaTimezone`` (the plant's local time).
        """
        result = self.request("/op/v0/plant/list",
                              {"currentPage": 1, "pageSize": 100}).get("result")
        return _rows(result)

    def device_list(self) -> list[dict]:
        """Return the devices (inverters) on the account."""
        result = self.request("/op/v0/device/list",
                              {"currentPage": 1, "pageSize": 100}).get("result")
        return _rows(result)

    def device_detail(self) -> dict:
        """Return the detail record for this client's device: ``deviceType``
        (model), ``capacity`` (kW), ``batteryDesignCapacity`` (kWh), the
        ``function`` map and ``masterVersion``.
        """
        sn = self._require_sn()
        result = self.request("/op/v1/device/detail",
                              params={"sn": sn}).get("result")
        return result if isinstance(result, dict) else {}

    def scheduler_flag(self) -> dict:
        """Return the scheduler master switch: ``{'enable': bool, 'support': bool}``.

        ``support`` is the device's own declaration that it can run a scheduler.
        """
        sn = self._require_sn()
        result = self.request("/op/v1/device/scheduler/get/flag",
                              {"deviceSN": sn}).get("result")
        if not isinstance(result, dict):
            result = {}
        return {"enable": _as_bool(result.get("enable")),
                "support": _as_bool(result.get("support"))}

    # -- schedule ----------------------------------------------------------

    def scheduler_get(self) -> dict:
        """Read the device's schedule and its own declared limits.

        Returns ``{'groups': [...], 'properties': {...}, 'maxGroupCount': int}``.
        Each group carries the window bounds, ``workMode``, ``enable`` and an
        ``extraParam`` dict of the power/SoC/limit fields; ``properties`` holds
        the declared limits keyed by lowercase field name (``{'unit',
        'precision', 'range': {'min', 'max'}}`` for a number,
        ``{'enumList': [...]}`` for a mode).

        Gotcha: ``maxGroupCount`` is what the device *declares* (96 on the
        H1-5.0-E-G2), not what the cloud will accept on a write.  A null
        ``result`` means the schedule was set in the mobile app, so an empty
        schedule is returned, not an error.
        """
        sn = self._require_sn()
        result = self.request("/op/v3/device/scheduler/get",
                              {"deviceSN": sn}).get("result")
        if not isinstance(result, dict):
            return {"groups": [], "properties": {}, "maxGroupCount": 0}
        groups = result.get("groups")
        properties = result.get("properties")
        return {
            "groups": groups if isinstance(groups, list) else [],
            "properties": properties if isinstance(properties, dict) else {},
            "maxGroupCount": _as_int(result.get("maxGroupCount"), 0),
        }

    def scheduler_set(self, groups: list[dict]) -> None:
        """Write the device's schedule.  Each group is written as::

            {'startHour': int, 'startMinute': int, 'endHour': int, 'endMinute': int,
             'workMode': str, 'enable': 1,
             'extraParam': {'fdPwr': int, 'fdSoc': int, 'maxSoc': int,
                            'minSocOnGrid': int, 'importLimit': int, 'exportLimit': int,
                            'pvLimit': int, 'reactivePower': int, 'secondWorkMode': str}}

        The groups are canonicalised first (see :func:`normalise_groups`), and
        every group is written with ``enable: 1`` - this is the "enable"
        endpoint, so the window is armed as it is written.  A null ``result``
        in the reply is success.  Raises ``FoxESSError`` on a non-zero errno.
        """
        sn = self._require_sn()
        payload_groups = normalise_groups(groups)
        for group in payload_groups:
            group["enable"] = 1
        self.request("/op/v3/device/scheduler/enable",
                     {"deviceSN": sn, "groups": payload_groups})

    def scheduler_set_flag(self, enable: bool) -> None:
        """Arm or disarm the scheduler master switch.

        The endpoint is absent on some firmware, so this method never raises:
        a failure is recorded on ``self.last_error`` (cleared on success).
        """
        if not self.device_sn:
            self.last_error = "no device_sn configured"
            return
        try:
            self.request("/op/v1/device/scheduler/set/flag",
                         {"deviceSN": self.device_sn,
                          "enable": 1 if enable else 0})
        except FoxESSError as exc:
            self.last_error = str(exc)
        else:
            self.last_error = None

    # -- telemetry ---------------------------------------------------------

    def daily_report(self, when: date,
                     variables: list[str]) -> dict[str, dict[int, float]]:
        """One value per day of a month, for several variables.

        The report's "month" dimension gives one value per day of the month,
        positionally, so the first value is the first of the month.  The days
        are given as numbers - 1 to 31 - because that is what they are.

        A day with nothing in it - a day in the future, or a day with no
        sun - comes back as zero, which is also what an unreadable day looks
        like, so the two cannot be told apart.  That is why the daily
        figures are only used as a total, and the hourly report is used
        where the shape matters.
        """
        sn = self._require_sn()
        result = self.request("/op/v0/device/report/query", {
            "sn": sn,
            "dimension": "month",
            "variables": list(variables),
            "year": when.year,
            "month": when.month,
            "day": 31,
        }).get("result")
        out: dict[str, dict[int, float]] = {}
        for variable in variables:
            days: dict[int, float] = {}
            for index, value in enumerate(_report_values(result, variable)):
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if number < 0:
                    continue
                days[index + 1] = number
            out[variable] = days
        return out

    def daily_pv(self, year: int, month: int) -> dict[str, float]:
        """The array's production for each day of a month, in kWh.

        The production report gives one value per day of the month,
        positionally, so the first value is the first of the month.  A day
        with nothing in it - a day in the future, or a day with no sun - is
        left out rather than reported as zero, because zero is also what an
        unreadable day looks like and the two mean different things.
        """
        values = (self.daily_report(date(year, month, 1),
                                    [PV_TOTAL_VARIABLE])
                  .get(PV_TOTAL_VARIABLE) or {})
        out: dict[str, float] = {}
        for day, number in values.items():
            if number <= 0:
                continue
            try:
                when = date(year, month, day)
            except ValueError:
                break
            out[when.isoformat()] = number
        return out

    def hourly_report(self, day: date,
                      variables: list[str]) -> dict[str, dict[int, float]]:
        """One day of the device's hourly report, for several variables.

        The report's "day" dimension gives one value per hour, in order, so
        the first value is the first hour of the day.  The values are rounded
        to a tenth of a kilowatt hour, so the hours add up to slightly more
        or less than the day's total; the daily figure is the better one.

        The variables are asked for together because the device will only give
        them in one report - asking twice costs twice the time and the
        device does not like being asked twice.
        """
        sn = self._require_sn()
        result = self.request("/op/v0/device/report/query", {
            "sn": sn,
            "dimension": "day",
            "variables": list(variables),
            "year": day.year,
            "month": day.month,
            "day": day.day,
        }).get("result")
        out: dict[str, dict[int, float]] = {}
        for variable in variables:
            values = _report_values(result, variable)
            hours: dict[int, float] = {}
            for hour, value in enumerate(values[:24]):
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if number < 0:
                    continue
                hours[hour] = number
            out[variable] = hours
        return out

    def hourly_pv(self, year: int, month: int, day: int) -> dict[int, float]:
        """The array's production for each hour of a day, in kWh.

        The report's "day" dimension gives one value per hour, in order, so
        the first value is the first hour of the day.  The values are rounded
        to a tenth of a kilowatt hour, so the hours add up to slightly more
        or less than the day's total; the daily figure is the better one.
        """
        return self.hourly_report(date(year, month, day),
                                   [PV_TOTAL_VARIABLE])[PV_TOTAL_VARIABLE]

    def pv_history(self, months: int = 2,
                   today: date | None = None) -> dict[str, float]:
        """The array's daily production over the last few months.

        The forecast is calibrated against this: the ratio of what the array
        made to the sun that fell on it is the measurement that turns the
        forecast from an assumption into a number.
        """
        today = today or date.today()
        out: dict[str, float] = {}
        for back in range(max(1, int(months))):
            year = today.year
            month = today.month - back
            while month < 1:
                month += 12
                year -= 1
            try:
                out.update(self.daily_pv(year, month))
            except FoxESSError:
                # A month the device will not report is not a reason to give
                # up on the others.
                continue
        return out

    def real_time(self, variables: list[str] | None = None) -> dict:
        """Read live values from the device.

        Returns ``{'values': {variable: float}, 'time': str | None}`` where
        ``time`` is the device's sample time.  ``variables`` is optional; omit
        it to ask the device for everything it reports.

        Gotcha: a variable the device does not report is **absent** from
        ``values``.  Absence means "unavailable" - never zero.
        """
        sn = self._require_sn()
        body: dict[str, Any] = {"sns": [sn]}
        if variables is not None:
            body["variables"] = list(variables)
        result = self.request("/op/v1/device/real/query", body).get("result")
        devices = result if isinstance(result, list) else []

        values: dict[str, float] = {}
        sample_time: str | None = None
        for device in devices:
            if not isinstance(device, dict):
                continue
            if sample_time is None and device.get("time"):
                sample_time = str(device.get("time"))
            for entry in device.get("datas") or []:
                if not isinstance(entry, dict):
                    continue
                name = entry.get("variable")
                if not name:
                    continue
                try:
                    values[str(name)] = float(entry.get("value"))
                except (TypeError, ValueError):
                    continue
                # Older firmware put the timestamp on the variable itself.
                if sample_time is None and entry.get("time"):
                    sample_time = str(entry.get("time"))
        return {"values": values, "time": sample_time}

    def set_setting(self, key: str, value: str) -> None:
        """Write one of the device's global settings.

        ``key`` is the setting name as the cloud spells it (for example
        ``ExportLimit``), ``value`` its string value.  Raises ``FoxESSError``
        on any non-zero errno.
        """
        sn = self._require_sn()
        self.request("/op/v0/device/setting/set",
                     {"sn": sn, "key": key, "value": value})

    # -- internals ---------------------------------------------------------

    def _require_sn(self) -> str:
        """Return the device serial number, or fail loudly if there is none."""
        if not self.device_sn:
            raise FoxESSError("no-device-sn", "device_sn is not configured")
        return self.device_sn
