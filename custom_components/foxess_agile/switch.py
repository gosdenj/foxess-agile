"""The switch: whether the plan is written to the inverter.

On means the integration is in automatic, and writes the plan it works out.
Off means it is in a dry run: the plan is still worked out and still shown,
but nothing is written. Turning it off is the way to stop the inverter being
changed.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, MODE_AUTO, MODE_DRY_RUN
from .coordinator import FoxESSAgileCoordinator
from .entity import FoxESSAgileEntity

PLATFORMS = ["switch"]


class FoxESSAgileAutoSwitch(FoxESSAgileEntity, SwitchEntity):
    """Automatic mode."""

    _entity_domain = "switch"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:robot"

    entity_description = SwitchEntityDescription(
        key="auto",
        translation_key="auto",
        name="Automatic mode",
    )

    def __init__(self, coordinator: FoxESSAgileCoordinator,
                 entry: ConfigEntry) -> None:
        """Set the switch up against the coordinator."""
        super().__init__(coordinator, entry, "auto")

    @property
    def is_on(self) -> bool:
        """On when the integration writes to the inverter itself."""
        return self.coordinator.mode == MODE_AUTO

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Let the integration write the plan."""
        await self.coordinator.async_set_mode(MODE_AUTO)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Work the plan out, but do not write it."""
        await self.coordinator.async_set_mode(MODE_DRY_RUN)
        self.async_write_ha_state()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    """Set up the switch from a config entry."""
    coordinator: FoxESSAgileCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([FoxESSAgileAutoSwitch(coordinator, entry)])


__all__ = ["PLATFORMS", "FoxESSAgileAutoSwitch"]
