"""The base every entity in this integration shares.

Each entity hangs off one device - the inverter - and shows what the
coordinator knows. Nothing here polls: the coordinator does the polling, and
the entities are told when there is something new to show.
"""

from __future__ import annotations

import json
from importlib.resources import files

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import FoxESSAgileCoordinator


def _manifest_version() -> str | None:
    """The integration's own version, for the device."""
    try:
        raw = (files(__package__) / "manifest.json").read_text(encoding="utf-8")
        version = json.loads(raw).get("version")
    except (OSError, TypeError, ValueError, ModuleNotFoundError):
        return None
    return str(version) if version else None


class FoxESSAgileEntity(CoordinatorEntity[FoxESSAgileCoordinator]):
    """The coordinator's data, and one device to sit on."""

    _attr_has_entity_name = True

    #: The platform this entity belongs to: "sensor", "switch" or "button".
    _entity_domain: str = "sensor"

    def __init__(self, coordinator: FoxESSAgileCoordinator, entry: ConfigEntry,
                 key: str) -> None:
        """Set the entity up against the coordinator and its config entry."""
        super().__init__(coordinator)
        self._entry = entry
        self._key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        # The entity id is fixed, so a card or an automation keeps working
        # whatever the device is called.
        self.entity_id = f"{self._entity_domain}.{DOMAIN}_{key}"

    @property
    def device_info(self) -> DeviceInfo:
        """The inverter this entity belongs to."""
        data = dict(self._entry.data)
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=self._entry.title or "FoxESS Agile",
            manufacturer="FoxESS",
            model=str(data.get("device_type") or "FoxESS inverter"),
            sw_version=_manifest_version(),
            configuration_url="https://www.foxesscloud.com",
        )


__all__ = ["FoxESSAgileEntity"]
