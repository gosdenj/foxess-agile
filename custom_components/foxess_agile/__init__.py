"""The FoxESS Agile scheduler.

A Home Assistant integration that schedules a FoxESS inverter against Octopus
Energy prices: it reads the published rates, works out what the battery should
be doing in each half hour, and writes that to the inverter's Mode Scheduler.

It does not write to the inverter until it has been in a dry run for seven
days, and it keeps a 30 % reserve for power cuts.
"""

from __future__ import annotations

import functools
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN, MODE_AUTO, MODE_DRY_RUN, MODE_SUGGEST, PLATFORMS
from .coordinator import FoxESSAgileCoordinator
from .writer import WriteError

_LOGGER = logging.getLogger(__name__)

SET_MODE_SCHEMA = vol.Schema({
    vol.Required("mode"): vol.In([MODE_SUGGEST, MODE_DRY_RUN, MODE_AUTO]),
})

#: The keys in a config entry that are the integration's own bookkeeping
#: rather than its settings.  The coordinator writes them as it works, so a
#: change to one of them is not a reason to tear the entry down and set it
#: up again.
BOOKKEEPING_KEYS = ("mode", "dry_run_started")


def _settings_of(data: dict[str, Any]) -> dict[str, Any]:
    """The settings in a config entry's data, without the bookkeeping."""
    return {key: value for key, value in dict(data or {}).items()
            if key not in BOOKKEEPING_KEYS}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set the integration up from a config entry."""
    coordinator = FoxESSAgileCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    entry.async_on_unload(entry.add_update_listener(functools.partial(
        _async_update_listener, settings=_settings_of(entry.data))))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry,
                                 settings: dict[str, Any]) -> None:
    """Reload when the settings change.

    The mode, and the day the dry run started, are the integration's own
    bookkeeping: the coordinator writes them as it works.  Reloading the
    entry for them would take the entities down and bring them back up
    every few minutes, for nothing.
    """
    if _settings_of(entry.data) == settings:
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded


def _register_services(hass: HomeAssistant) -> None:
    """The services the card and automations use."""
    if hass.services.has_service(DOMAIN, "plan_now"):
        return

    def _coordinator(call: ServiceCall) -> FoxESSAgileCoordinator:
        entry_id = call.data.get("entry_id")
        entries = hass.data.get(DOMAIN, {})
        if entry_id and entry_id in entries:
            return entries[entry_id]
        for coordinator in entries.values():
            return coordinator
        raise HomeAssistantError("no FoxESS Agile entry is set up")

    async def async_plan_now(call: ServiceCall) -> None:
        """Work out a plan without writing it."""
        await _coordinator(call).async_plan_now()

    async def async_apply_plan(call: ServiceCall) -> None:
        """Write the plan that is on screen."""
        try:
            await _coordinator(call).async_apply()
        except WriteError as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def async_restore_backup(call: ServiceCall) -> None:
        """Put the previous schedule back."""
        if not await _coordinator(call).async_restore():
            raise HomeAssistantError("there is no saved schedule to restore")

    async def async_set_mode(call: ServiceCall) -> None:
        """Change the mode."""
        await _coordinator(call).async_set_mode(call.data["mode"])

    hass.services.async_register(DOMAIN, "plan_now", async_plan_now)
    hass.services.async_register(DOMAIN, "apply_plan", async_apply_plan)
    hass.services.async_register(DOMAIN, "restore_backup", async_restore_backup)
    hass.services.async_register(DOMAIN, "set_mode", async_set_mode,
                                 schema=SET_MODE_SCHEMA)
