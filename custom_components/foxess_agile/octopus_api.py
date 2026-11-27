"""Octopus Energy API client.

Ported from foxess-dashboard's ``foxess/octopus.py`` for a Home Assistant
custom integration.  Standard library only.

The REST API covers the account, the consumption, the product catalogue and
the tariff rates; the GraphQL (Kraken) API covers the smart meter's live
reading.  Auth is HTTP Basic with the API key as the *username* and an empty
password.  The catalogue, the rates and the standing charges are public.

Three things are easy to get wrong here: the meter settles on the UK clock,
not UTC; rates may be banded (Flux) or half-hourly (Agile); and a negative
consumption row is export, not import, and is skipped rather than summed.
"""

from __future__ import annotations

import base64
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from zoneinfo import ZoneInfo

REST = "https://api.octopus.energy/v1"
GRAPHQL = "https://api.octopus.energy/v1/graphql/"

#: The DNO regions Octopus uses as the suffix on a tariff code.  I and O are
#: skipped by Octopus: the catalogue runs _A .. _H, _J .. _N, _P.
REGIONS = "ABCDEFGHJKLMNP"

#: The region assumed when the caller gives none and the account does not
#: say.  The house this was written for is in region H.
DEFAULT_REGION = "H"

#: The products this client knows how to price.
KNOWN_PRODUCTS = (
    "AGILE-24-10-01",            # Agile Octopus, import, half-hourly
    "AGILE-OUTGOING-19-05-13",   # Agile Outgoing Octopus, export
    "FLUX-IMPORT-23-02-14",      # Octopus Flux, import, banded
    "FLUX-EXPORT-23-02-14",      # Octopus Flux, export, banded
    "OUTGOING-VAR-24-10-26",     # Outgoing Octopus, export, flat 12p
)

#: The settlement interval Octopus meters on.
HALF_HOUR = timedelta(minutes=30)

#: How many pages of rates to follow, so a long window cannot run away.
MAX_RATE_PAGES = 10


class OctopusError(Exception):
    """Raised for any problem talking to Octopus."""


# -- helpers ---------------------------------------------------------------


def _zone(name: str) -> Any:
    """The timezone, or UTC if the box has no timezone database."""
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - no tz database on the box
        return timezone.utc


def _to_utc(when: datetime, tz: Any) -> datetime:
    """A moment as an aware UTC datetime.

    A naive datetime is read as the *local* clock, because that is the
    clock Octopus settles on and the clock a caller in the house means.
    """
    if when.tzinfo is None:
        when = when.replace(tzinfo=tz)
    return when.astimezone(timezone.utc)


def _iso(when: datetime, tz: Any) -> str:
    """A moment as the API wants it: ISO 8601, in UTC, with a Z."""
    return _to_utc(when, tz).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_datetime(value: Any) -> datetime | None:
    """A datetime from a datetime or an ISO string; None if unreadable.

    A string with no offset is taken as UTC, which is what Octopus sends.
    """
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _number(value: Any) -> float | None:
    """A float, or None if it will not convert."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _walk(value: Any) -> Iterator[dict]:
    """Every dict in a reply, however deep it is."""
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _agreements(point: dict) -> list[dict]:
    """Every agreement on a meter point.

    The agreements sit on the meter point in some replies and on the meter
    in others, so both are looked at.
    """
    found = [a for a in (point.get("agreements") or []) if isinstance(a, dict)]
    for meter in point.get("meters") or []:
        if isinstance(meter, dict):
            found += [a for a in (meter.get("agreements") or [])
                      if isinstance(a, dict)]
    return found


def _agreement_code(agreement: dict) -> str:
    """The tariff code on an agreement."""
    value = agreement.get("value")
    if isinstance(value, dict):
        code = value.get("code") or value.get("tariff_code")
        if code:
            return str(code)
    code = agreement.get("code") or agreement.get("tariff_code")
    return str(code) if code else ""


def _active_codes(point: dict) -> list[str]:
    """The tariff codes of the agreements running now - the ones whose
    ``valid_to`` is None."""
    codes = []
    for agreement in _agreements(point):
        if agreement.get("valid_to") not in (None, ""):
            continue
        code = _agreement_code(agreement)
        if code and code not in codes:
            codes.append(code)
    return codes


# -- tariff codes ----------------------------------------------------------


def product_for_tariff_code(code: str) -> str | None:
    """The product code inside a tariff code.

    ``E-1R-FLUX-IMPORT-23-02-14-H`` -> ``FLUX-IMPORT-23-02-14``: the product
    sits between the register marker (``1R``) and the region letter.  None if
    the code is not shaped like that.  The product need not be one this
    client knows - the product page is public, so any product can be read.
    """
    parts = str(code or "").strip().split("-")
    if len(parts) < 4:
        return None
    register = parts[1]
    if not (len(register) == 2 and register[0].isdigit()
            and register[1] == "R"):
        return None
    if len(parts[-1]) != 1 or not parts[-1].isalpha():
        return None
    return "-".join(parts[2:-1]) or None


def region_from_tariff_code(code: str) -> str:
    """The region letter at the end of a tariff code.

    ``E-1R-FLUX-IMPORT-23-02-14-H`` -> ``H``; empty string if there is none.
    """
    parts = str(code or "").strip().split("-")
    if len(parts) < 4:
        return ""
    region = parts[-1]
    if len(region) != 1 or region.upper() not in REGIONS:
        return ""
    return region.upper()


# -- rate series -----------------------------------------------------------


def band_rate(series: list[dict], when: datetime) -> float | None:
    """The rate covering a moment, from a series that may be banded.

    The series is a list of ``{'from', 'to', 'p_kwh'}`` rows as
    :meth:`Octopus.rate_series` returns them - banded or half-hourly, the row
    containing the moment is the answer.  None if it falls outside every row.
    """
    moment = _as_datetime(when)
    if moment is None:
        return None
    for row in series or []:
        start = _as_datetime(row.get("from"))
        end = _as_datetime(row.get("to"))
        if start is None or end is None:
            continue
        if start <= moment < end:
            return _number(row.get("p_kwh"))
    return None


def split_series(series: list[dict]) -> list[dict]:
    """Expand a banded series into one row per half hour.

    Some Octopus tariffs are published as bands - a rate covering many hours,
    as Octopus Flux is - and some half-hourly, as Agile is.  The planner wants
    half-hour rows either way, so a band is cut into half-hour pieces at the
    same price.  Each row keeps the ``{'from', 'to', 'p_kwh'}`` shape.
    """
    out: list[dict] = []
    for row in series or []:
        start = _as_datetime(row.get("from"))
        end = _as_datetime(row.get("to"))
        price = _number(row.get("p_kwh"))
        if start is None or end is None or end <= start:
            continue
        for step in range(math.ceil((end - start) / HALF_HOUR)):
            out.append({"from": start + step * HALF_HOUR,
                        "to": min(start + (step + 1) * HALF_HOUR, end),
                        "p_kwh": price})
    out.sort(key=lambda r: r["from"])
    return out


# -- the client ------------------------------------------------------------


class Octopus:
    """A small Octopus client.

    Nothing is cached except the product catalogue and the Kraken token; the
    caller decides the polling cadence.  The region is a default for this
    house (H), used only where the account cannot say which region it is in.
    """

    def __init__(self, api_key: str = "", account_number: str = "",
                 region: str = "H",
                 timezone_name: str = "Europe/London") -> None:
        self.api_key = (api_key or "").strip()
        self.account_number = (account_number or "").strip()
        self.region = ((region or DEFAULT_REGION).strip().upper()
                       or DEFAULT_REGION)
        self.timezone_name = timezone_name or "Europe/London"
        self.tz = _zone(self.timezone_name)
        self.last_error = ""
        self._kraken = ""
        self._catalogues: dict[str, dict | None] = {}
        self._device_ids: list[str] = []

    # -- time --------------------------------------------------------------

    def day_start(self) -> datetime:
        """Midnight this morning, local time, returned in UTC.

        "Today" means the local day - the meter settles on the UK clock, not
        on UTC, so the two are an hour apart for half the year.
        """
        midnight = datetime.now(self.tz).replace(hour=0, minute=0, second=0,
                                                 microsecond=0)
        return midnight.astimezone(timezone.utc)

    # -- plumbing ----------------------------------------------------------

    def _auth_header(self) -> dict[str, str]:
        """Basic auth: the API key is the username, the password empty."""
        token = base64.b64encode(f"{self.api_key}:".encode()).decode()
        return {"Authorization": f"Basic {token}"}

    def _fetch(self, request: urllib.request.Request, label: str) -> Any:
        """The body of a request, as JSON."""
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise OctopusError(f"{label} {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise OctopusError(
                f"could not reach Octopus: {exc.reason}") from exc
        except (ValueError, OSError) as exc:
            raise OctopusError(str(exc)) from exc

    def _get(self, url: str, auth: bool = True) -> Any:
        """A GET, as JSON.

        ``auth=False`` is for the public endpoints - the catalogue, the rates
        and the standing charges.
        """
        headers = {"Accept": "application/json"}
        if auth and self.api_key:
            headers.update(self._auth_header())
        request = urllib.request.Request(url, headers=headers)
        return self._fetch(request, "HTTP")

    def _graphql(self, query: str, variables: dict | None = None,
                 token: str | None = None) -> dict:
        """A GraphQL call, against the Kraken API."""
        body = json.dumps({"query": query,
                           "variables": variables or {}}).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            # the Kraken token goes in the Authorization header as it is -
            # no "Bearer " prefix
            headers["Authorization"] = token
        request = urllib.request.Request(GRAPHQL, data=body, headers=headers)
        payload = self._fetch(request, "GraphQL HTTP")
        if payload.get("errors"):
            # Octopus puts the useful part in the extensions, so say that too
            # - "Invalid data." on its own tells you nothing
            details = [e.get("message", "") for e in payload["errors"]]
            for error in payload["errors"]:
                details += [x.get("message", "")
                            for x in (error.get("extensions") or {}).get(
                                "validationErrors") or []]
            raise OctopusError("; ".join(d for d in details if d)
                               or "GraphQL error")
        return payload.get("data") or {}

    # -- account -----------------------------------------------------------

    def account(self) -> dict:
        """The account payload: properties, meter points, gas meter points.

        ``GET /v1/accounts/{account_number}/`` with Basic auth - the endpoint
        is not public, so it needs the API key.
        """
        if not self.account_number:
            raise OctopusError("no account number")
        if not self.api_key:
            raise OctopusError("no API key")
        url = f"{REST}/accounts/{urllib.parse.quote(self.account_number)}/"
        payload = self._get(url)
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _points(payload: dict) -> list[dict]:
        """The electricity meter points on the account."""
        points: list[dict] = []
        for prop in payload.get("properties") or []:
            if isinstance(prop, dict):
                points += [p for p in
                           (prop.get("electricity_meter_points") or [])
                           if isinstance(p, dict)]
        return points

    @staticmethod
    def _serial(point: dict) -> str:
        """The meter serial on a meter point.

        A dual-register meter - one physical meter with an import and an
        export register - is registered as two meter points that share the
        serial.
        """
        serial = str(point.get("meter_serial") or "")
        if serial:
            return serial
        for meter in point.get("meters") or []:
            if isinstance(meter, dict):
                found = str(meter.get("serial_number")
                            or meter.get("serialNumber") or "")
                if found:
                    return found
        return ""

    @staticmethod
    def _is_export(point: dict) -> bool:
        """Is this meter point the export half of the meter?

        Octopus marks it with ``is_export`` on the meter point.  When that is
        missing the tariff code is used - an export tariff says so in its name.
        """
        if "is_export" in point:
            return bool(point.get("is_export"))
        return any("EXPORT" in code.upper() for code in _active_codes(point))

    def meter_points(self) -> dict:
        """The meter points on the account, import and export.

        ``{'mpan', 'meter_serial', 'export_mpan', 'export_meter_serial'}``.
        A meter point marked ``is_export`` is the export half, and the import
        and export meter points of one dual-register meter share a serial.  An
        account with no export meter point gets an empty export MPAN.
        """
        result = {"mpan": "", "meter_serial": "",
                  "export_mpan": "", "export_meter_serial": ""}
        for point in self._points(self.account()):
            mpan = str(point.get("mpan") or "")
            if not mpan:
                continue
            serial = self._serial(point)
            if self._is_export(point):
                if not result["export_mpan"]:
                    result["export_mpan"] = mpan
                    result["export_meter_serial"] = serial
            elif not result["mpan"]:
                result["mpan"] = mpan
                result["meter_serial"] = serial
        if not result["mpan"] and result["export_mpan"]:
            # only an export meter point: use it for the import readings
            result["mpan"] = result["export_mpan"]
            result["meter_serial"] = result["export_meter_serial"]
        return result

    def tariff_codes(self) -> dict:
        """The tariffs the account is on right now.

        ``{'import', 'export', 'import_product', 'export_product',
        'region'}``.  The code comes from the ACTIVE agreement on each meter
        point - the one whose ``valid_to`` is None.  The product is found by
        looking the tariff code up in the product catalogue, which holds one
        variant per region and lists each variant's code; parsing the code is
        the fallback when the catalogue cannot be reached.  Raises
        OctopusError when the account has no active agreement at all.
        """
        import_code = ""
        export_code = ""
        for point in self._points(self.account()):
            point_is_export = self._is_export(point)
            for code in _active_codes(point):
                if point_is_export or "EXPORT" in code.upper():
                    export_code = export_code or code
                else:
                    import_code = import_code or code
        if not import_code and not export_code:
            raise OctopusError(
                "no active electricity agreement found on that account - "
                "the tariffs could not be read")
        region = (region_from_tariff_code(import_code)
                  or region_from_tariff_code(export_code) or self.region)
        return {
            "import": import_code,
            "export": export_code,
            "import_product": self._product_for_code(import_code),
            "export_product": self._product_for_code(export_code),
            "region": region,
        }

    # -- products and tariffs ----------------------------------------------

    def _catalogue(self, product: str) -> dict | None:
        """The product page, or None if it cannot be read.

        The catalogue is public and does not change often, so it is kept for
        the life of the client.
        """
        if product not in self._catalogues:
            data: dict | None = None
            try:
                payload = self._get(
                    f"{REST}/products/{urllib.parse.quote(product)}/",
                    auth=False)
                data = payload if isinstance(payload, dict) else None
            except OctopusError as exc:
                self.last_error = str(exc)
            self._catalogues[product] = data
        return self._catalogues[product]

    def _product_for_code(self, code: str) -> str | None:
        """The product behind a tariff code.

        The catalogue is the authority: a tariff code is one variant of a
        product, and the product's own page lists every variant with its
        code.  Parsing the code is the fallback when the catalogue cannot be
        reached or does not know the tariff.
        """
        if not code:
            return None
        parsed = product_for_tariff_code(code)
        order = ([parsed] if parsed else [])
        order += [p for p in KNOWN_PRODUCTS if p != parsed]
        for product in order:
            data = self._catalogue(product)
            for variant in (data or {}).get(
                    "single_register_electricity_tariffs", {}).values():
                for entry in (variant or {}).values():
                    if isinstance(entry, dict) and entry.get("code") == code:
                        return product
        return parsed

    def tariff_code_for(self, product: str, region: str | None = None) -> str:
        """The tariff code of a product in a region.

        The catalogue holds one variant per region, keyed ``_A`` to ``_P``,
        and the region letter is the last character of the code.  The region
        defaults to the client's own.  If the catalogue cannot be reached the
        code is built from the pattern instead - the documented default.
        """
        letter = (region or self.region or DEFAULT_REGION).strip().upper()
        variants = ((self._catalogue(product) or {}).get(
            "single_register_electricity_tariffs") or {})
        entry = variants.get(f"_{letter}") or {}
        for value in (entry or {}).values():
            if isinstance(value, dict) and value.get("code"):
                return str(value["code"])
        return f"E-1R-{product}-{letter}"

    # -- rates -------------------------------------------------------------

    def rate_series(self, product: str, tariff: str,
                     start: datetime, end: datetime) -> list[dict]:
        """Every published rate between two times.

        ``GET /v1/products/{product}/electricity-tariffs/{tariff}/
        standard-unit-rates/`` with the window as ISO UTC and a page size of
        1500.  No auth - the rates are public.

        Each row is ``{'from': datetime, 'to': datetime, 'p_kwh': float}`` in
        UTC, sorted by time.  The rows may be BANDED - one rate covering many
        hours, as Octopus Flux is - or HALF-HOURLY, as Agile is; do not assume
        half-hour windows.  :func:`split_series` levels the two.
        """
        params = {"period_from": _iso(start, self.tz),
                  "period_to": _iso(end, self.tz),
                  "page_size": "1500"}
        url = (f"{REST}/products/{urllib.parse.quote(product)}"
               f"/electricity-tariffs/{urllib.parse.quote(tariff)}"
               f"/standard-unit-rates/?{urllib.parse.urlencode(params)}")
        rows: list[dict] = []
        for _ in range(MAX_RATE_PAGES):
            payload = self._get(url, auth=False)
            if not isinstance(payload, dict):
                break
            for row in payload.get("results") or []:
                first = _as_datetime(row.get("valid_from"))
                last = _as_datetime(row.get("valid_to"))
                if first is None or last is None:
                    continue
                price = _number(row.get("value_inc_vat"))
                if price is None:
                    price = _number(row.get("value_exc_vat"))
                rows.append({"from": first, "to": last, "p_kwh": price})
            url = payload.get("next")
            if not url or not str(url).startswith("https://"):
                break
        rows.sort(key=lambda row: row["from"])
        return rows

    def active_rates(self, start: datetime, end: datetime) -> dict:
        """The rates on the account's current tariffs.

        ``{'import': [rows], 'export': [rows]}``, the same row shape as
        :meth:`rate_series`.  The tariffs are the ones the account is on now,
        read through :meth:`tariff_codes`, so a tariff change needs no change
        here.  A side with no tariff comes back as an empty list.
        """
        codes = self.tariff_codes()
        out: dict[str, list[dict]] = {"import": [], "export": []}
        for kind in ("import", "export"):
            product = codes.get(f"{kind}_product")
            tariff = codes.get(kind)
            if not product or not tariff:
                continue
            try:
                out[kind] = self.rate_series(product, tariff, start, end)
            except OctopusError as exc:
                self.last_error = str(exc)
        return out

    def standing_charge(self, kind: str) -> float | None:
        """The daily standing charge in pence, for 'import' or 'export'.

        The current charge is the row with no end date.  Export tariffs
        usually have no standing charge at all, and then this is None rather
        than zero - zero would say "free", not "not charged".
        """
        if kind not in ("import", "export"):
            raise OctopusError(f"unknown standing charge: {kind}")
        codes = self.tariff_codes()
        product = codes.get(f"{kind}_product")
        tariff = codes.get(kind)
        if not product or not tariff:
            return None
        url = (f"{REST}/products/{urllib.parse.quote(product)}"
               f"/electricity-tariffs/{urllib.parse.quote(tariff)}"
               f"/standing-charges/")
        try:
            payload = self._get(url, auth=False)
        except OctopusError as exc:
            self.last_error = str(exc)
            return None
        rows = (payload or {}).get("results") or []
        current = [r for r in rows
                   if isinstance(r, dict) and r.get("valid_to") in (None, "")]
        row = current[0] if current else next(
            (r for r in rows if isinstance(r, dict)), None)
        return _number(row.get("value_inc_vat")) if row else None

    # -- consumption -------------------------------------------------------

    def consumption(self, mpan: str, meter_serial: str,
                    start: datetime, end: datetime,
                    direction: str = "import") -> list[dict]:
        """Half-hourly readings between two times.

        Each reading is ``{'start': datetime, 'to': datetime, 'kwh': float}``
        in UTC.  A NEGATIVE reading is export rather than import; with
        ``direction`` set to ``"export"`` those are the readings returned,
        as positive amounts, and the import readings are left out.

        The window is cut out of the latest page rather than asked for
        directly: a query bounded by ``period_from`` and ``period_to`` comes
        back with the right number of periods and next to no energy in them,
        and with the same answer for two different meters, so it is not
        trusted.  It is only used when the latest page does not reach back.
        """
        if not mpan or not meter_serial:
            raise OctopusError("no meter point")
        base = (f"{REST}/electricity-meter-points/{urllib.parse.quote(mpan)}"
                f"/meters/{urllib.parse.quote(meter_serial)}/consumption/")
        first = _to_utc(start, self.tz)
        last = _to_utc(end, self.tz)
        payload = self._get(base + "?page_size=1000")
        rows = (payload or {}).get("results") or []
        readings = self._readings(rows, direction)
        inside = [r for r in readings if first <= r["start"] < last]
        if inside:
            return inside
        # Nothing in the window - ask for the period itself, in case the
        # readings are older than the latest page reaches.
        params = {"period_from": _iso(start, self.tz),
                  "period_to": _iso(end, self.tz),
                  "order_by": "period", "page_size": "250"}
        payload = self._get(base + "?" + urllib.parse.urlencode(params))
        rows = (payload or {}).get("results") or []
        readings = self._readings(rows, direction)
        if rows and not readings:
            raise OctopusError(
                f"the meter returned {len(rows)} readings but none could be "
                f"read - the first one was {rows[0]}")
        return [r for r in readings if first <= r["start"] < last]

    @staticmethod
    def _readings(rows: list, direction: str = "import") -> list[dict]:
        """The API's consumption rows, as ``{'start', 'to', 'kwh'}``.

        Which sign means what depends on the meter.  A meter with one
        register reports the export as a *negative* consumption.  A meter with
        two registers has a register of its own, and its export readings come
        back **positive** on that register.  So for the export direction the
        negative readings are the export when there are any, and the positive
        readings are the export when there are none.

        The same period can come back twice - the API repeats a page at the
        boundary - so a period that has already been seen is only counted
        once.  Counting it twice would double the energy.
        """
        parsed: list[tuple[float, Any, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            kwh = _number(row.get("consumption"))
            start = _as_datetime(row.get("interval_start"))
            end = _as_datetime(row.get("interval_end"))
            if kwh is None or start is None or end is None:
                continue
            parsed.append((kwh, start, end))

        if direction == "export":
            negatives = [row for row in parsed if row[0] < 0]
            chosen = negatives if negatives else [row for row in parsed
                                                 if row[0] > 0]
            parsed = [(abs(kwh), start, end) for kwh, start, end in chosen]
        else:
            parsed = [row for row in parsed if row[0] > 0]

        readings = []
        seen: set = set()
        for kwh, start, end in parsed:
            key = (start, end)
            if key in seen:
                continue
            seen.add(key)
            readings.append({"start": start, "to": end, "kwh": kwh})
        readings.sort(key=lambda r: r["start"])
        return readings

    # -- live meter --------------------------------------------------------

    def _kraken_token(self, force: bool = False) -> str:
        """A Kraken token, made from the API key.

        The GraphQL API wants one of these in the Authorization header, not
        the API key itself, and without a ``Bearer `` prefix.
        """
        if self._kraken and not force:
            return self._kraken
        if not self.api_key:
            raise OctopusError("no API key")
        data = self._graphql(
            "mutation obtainKrakenToken($input: ObtainJSONWebTokenInput!) "
            "{obtainKrakenToken(input: $input) {token}}",
            {"input": {"APIKey": self.api_key}})
        token = (data.get("obtainKrakenToken") or {}).get("token") or ""
        if not token:
            raise OctopusError(
                "the Octopus API key was not accepted - check it and try "
                "again")
        self._kraken = str(token)
        return self._kraken

    def _device_ids(self) -> list[str]:
        """The ids of the smart devices on the account.

        The telemetry hangs off the device that does the reading, and the
        device is found through the meter.  The reply is walked rather than
        picked apart, because its shape moves about.
        """
        if self._device_ids:
            return self._device_ids
        query = ("query($account: String!) { account(accountNumber: $account)"
                 " { electricityAgreements { meterPoint { meters { "
                 "smartImportElectricityMeter { deviceId id } "
                 "smartExportElectricityMeter { deviceId id } "
                 "smartDevices { deviceId id } } } } } }")
        data = self._graphql(query, {"account": self.account_number},
                              token=self._kraken_token())
        found: list[str] = []
        for value in _walk(data):
            for field in ("deviceId", "id"):
                device = value.get(field)
                if device and str(device) not in found:
                    found.append(str(device))
        if not found:
            raise OctopusError("no smart meter found on this account - the "
                               "live data needs a SMETS2 smart meter")
        self._device_ids = found
        return found

    def _telemetry_rows(self) -> list[dict]:
        """The meter's readings over the last half hour."""
        query = ("query getSmartMeterTelemetry($meterDeviceId: String!, "
                 "$start: DateTime, $end: DateTime, $grouping: "
                 "TelemetryGrouping) {smartMeterTelemetry(deviceId: "
                 "$meterDeviceId, start: $start, end: $end, grouping: "
                 "$grouping) {readAt demand consumption export}}")
        now = datetime.now(timezone.utc)
        variables = {"start": _iso(now - timedelta(minutes=30), self.tz),
                     "end": _iso(now, self.tz), "grouping": "ONE_MINUTE"}
        problems: list[str] = []
        for device_id in self._device_ids():
            variables["meterDeviceId"] = device_id
            try:
                data = self._graphql(query, variables,
                                      token=self._kraken_token())
                break
            except OctopusError as exc:
                problems.append(str(exc))
                # the token may have expired - get a new one and try again
                try:
                    data = self._graphql(query, variables,
                                          token=self._kraken_token(force=True))
                    break
                except OctopusError as second:
                    problems.append(str(second))
        else:
            raise OctopusError("; ".join(problems) or
                               "the smart meter would not give any readings")
        rows = []
        for row in (data.get("smartMeterTelemetry") or []):
            if isinstance(row, dict):
                rows.append({
                    "read_at": row.get("readAt"),
                    "demand": _number(row.get("demand")) or 0.0,
                    "consumption": _number(row.get("consumption")) or 0.0,
                    "export": _number(row.get("export")) or 0.0,
                })
        return rows

    def live_meter(self) -> dict:
        """The meter's live reading.

        ``{'consumption_wh', 'export_wh', 'demand_w', 'read_at'}``, taken from
        the smart meter's own telemetry over GraphQL.  The counters are
        running totals in Wh and ``demand_w`` is the power in W at that
        moment.  An empty dict when there is no live reading to be had - no
        smart meter on the account, no GraphQL access, or no telemetry in the
        last half hour.  The reason is in ``last_error``.
        """
        try:
            rows = self._telemetry_rows()
        except OctopusError as exc:
            self.last_error = str(exc)
            return {}
        if not rows:
            return {}
        latest = rows[-1]
        return {
            "consumption_wh": latest.get("consumption") or 0.0,
            "export_wh": latest.get("export") or 0.0,
            "demand_w": latest.get("demand") or 0.0,
            "read_at": latest.get("read_at") or "",
        }
