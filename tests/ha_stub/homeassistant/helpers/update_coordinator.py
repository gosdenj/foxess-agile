"""Stub of homeassistant.helpers.update_coordinator."""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from .entity import Entity

_DataT = TypeVar("_DataT")


class DataUpdateCoordinator(Generic[_DataT]):
    """A stand-in for the real coordinator."""

    def __init__(self, hass=None, logger=None, name=None, update_interval=None):
        self.hass = hass
        self.logger = logger
        self.name = name
        self.update_interval = update_interval
        self.data: Any = None


class CoordinatorEntity(Entity, Generic[_DataT]):
    """A stand-in for the real CoordinatorEntity."""

    _attr_should_poll = False

    def __init__(self, coordinator: DataUpdateCoordinator[_DataT], context: Any = None):
        self.coordinator = coordinator
        self.coordinator_context = context

    @property
    def data(self) -> Any:
        """Return the coordinator's data."""
        return self.coordinator.data

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
