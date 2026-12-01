"""The buttons: work out a plan, write it, or put the old one back.

The three actions the plan needs. Planning is free - it only works out what
would be done. Applying writes to the inverter, which is why it keeps a
backup first. Restoring puts that backup back.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, MODE_AUTO
from .coordinator import FoxESSAgileCoordinator
from .entity import FoxESSAgileEntity
from .writer import WriteError

PLATFORMS = ["button"]


class FoxESSAgilePlanNowButton(FoxESSAgileEntity, ButtonEntity):
    """Work out a plan, without writing it."""

    _entity_domain = "button"
    _attr_icon = "mdi:calendar-refresh"

    entity_description = ButtonEntityDescription(
        key="plan_now",
        translation_key="plan_now",
        name="Plan now",
    )

    def __init__(self, coordinator: FoxESSAgileCoordinator,
                 entry: ConfigEntry) -> None:
        """Set the button up against the coordinator."""
        super().__init__(coordinator, entry, "plan_now")

    async def async_press(self) -> None:
        """Work out a new plan and show it."""
        await self.coordinator.async_plan_now()


class FoxESSAgileApplyButton(FoxESSAgileEntity, ButtonEntity):
    """Write the plan on screen to the inverter."""

    _entity_domain = "button"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:upload"

    entity_description = ButtonEntityDescription(
        key="apply",
        translation_key="apply",
        name="Apply plan",
    )

    def __init__(self, coordinator: FoxESSAgileCoordinator,
                 entry: ConfigEntry) -> None:
        """Set the button up against the coordinator."""
        super().__init__(coordinator, entry, "apply")

    @property
    def available(self) -> bool:
        """Only offered when the integration is allowed to write.

        The dry run is a promise that nothing is written to the inverter for
        seven days.  A button that writes, sitting next to a note saying
        nothing is written, would break it.
        """
        if not self.coordinator.last_update_success:
            return False
        return self.coordinator.mode == MODE_AUTO

    async def async_press(self) -> None:
        """Write the plan to the inverter."""
        try:
            await self.coordinator.async_apply()
        except WriteError as exc:
            raise HomeAssistantError(
                f"the schedule was not written: {exc}") from exc


class FoxESSAgileRestoreBackupButton(FoxESSAgileEntity, ButtonEntity):
    """Put the schedule that was on the inverter before the last write back."""

    _entity_domain = "button"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:backup-restore"

    entity_description = ButtonEntityDescription(
        key="restore_backup",
        translation_key="restore_backup",
        name="Restore backup",
    )

    def __init__(self, coordinator: FoxESSAgileCoordinator,
                 entry: ConfigEntry) -> None:
        """Set the button up against the coordinator."""
        super().__init__(coordinator, entry, "restore_backup")

    async def async_press(self) -> None:
        """Put the saved schedule back."""
        if not await self.coordinator.async_restore():
            raise HomeAssistantError("there is no saved schedule to restore")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    """Set up the buttons from a config entry."""
    coordinator: FoxESSAgileCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        FoxESSAgilePlanNowButton(coordinator, entry),
        FoxESSAgileApplyButton(coordinator, entry),
        FoxESSAgileRestoreBackupButton(coordinator, entry),
    ])


__all__ = ["PLATFORMS", "FoxESSAgileApplyButton",
           "FoxESSAgilePlanNowButton", "FoxESSAgileRestoreBackupButton"]
