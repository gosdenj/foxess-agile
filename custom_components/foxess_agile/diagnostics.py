"""Diagnostics: the whole picture, with the secrets taken out.

The download holds everything that would help with a problem: the plan, the
rates, the state of the inverter and what the integration has learned. The
things that must not leave the house - the API keys, the account number, the
MPANs and the meter serials - are taken out first.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import learning
from .const import DOMAIN

#: What a secret is replaced with.
REDACTED = "**REDACTED**"

#: The keys that hold something secret, wherever they are.
SECRET_KEYS = (
    "foxess_api_key",
    "octopus_api_key",
    "account_number",
    "mpan",
    "export_mpan",
    "meter_serial",
    "export_meter_serial",
    "device_sn",
)

#: A key name that looks as though it holds a secret.
_SECRET_NAME = re.compile(
    r"key|token|secret|password|passwd|api|auth", re.IGNORECASE)

#: A value that looks like an API key: 32 hex characters, or a UUID.
_SECRET_VALUE = re.compile(
    r"^(?:[0-9a-f]{32}"
    r"|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
    re.IGNORECASE)


def _redact(value: Any, *, look_at_values: bool = False) -> Any:
    """Take the secrets out of a piece of data."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if name in SECRET_KEYS or _SECRET_NAME.search(name):
                out[name] = REDACTED
            else:
                out[name] = _redact(
                    item, look_at_values=look_at_values or name == "tariffs")
        return out
    if isinstance(value, (list, tuple)):
        return [_redact(item, look_at_values=look_at_values) for item in value]
    if (look_at_values and isinstance(value, str)
            and _SECRET_VALUE.match(value.strip())):
        return REDACTED
    return value


def _jsonable(value: Any) -> Any:
    """Make the data something json can write."""
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


async def async_get_config_entry_diagnostics(
        hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """The coordinator's data, with the secrets taken out."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    return {
        "entry": {
            "title": entry.title,
            "version": entry.version,
            "data": _jsonable(_redact(dict(entry.data))),
            "options": _jsonable(_redact(dict(entry.options))),
        },
        "coordinator": _jsonable(_redact(coordinator.data)),
        "learning": learning.confidence(coordinator.model),
        "model": _jsonable(coordinator.model),
    }


__all__ = ["REDACTED", "SECRET_KEYS", "async_get_config_entry_diagnostics"]
