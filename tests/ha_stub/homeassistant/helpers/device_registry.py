"""Stub of homeassistant.helpers.device_registry."""

from typing import TypedDict


class DeviceInfo(TypedDict, total=False):
    """Device info."""

    identifiers: set
    name: str
    manufacturer: str
    model: str
    sw_version: str | None
    configuration_url: str
