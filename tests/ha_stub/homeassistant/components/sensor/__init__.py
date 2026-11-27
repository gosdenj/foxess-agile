"""Stub of homeassistant.components.sensor."""

from __future__ import annotations

from enum import StrEnum

from ...helpers.entity import Entity, EntityDescription


class SensorDeviceClass(StrEnum):
    """Device classes."""

    BATTERY = "battery"
    ENERGY = "energy"


class SensorStateClass(StrEnum):
    """State classes."""

    MEASUREMENT = "measurement"
    TOTAL = "total"


class SensorEntityDescription(EntityDescription, frozen_or_thawed=True):
    """A class that describes sensor entities."""

    device_class: SensorDeviceClass | None = None
    native_unit_of_measurement: str | None = None
    state_class: SensorStateClass | str | None = None
    suggested_display_precision: int | None = None
    suggested_unit_of_measurement: str | None = None
    unit_of_measurement: None = None


class SensorEntity(Entity):
    """A stand-in for the real SensorEntity."""

    entity_description: SensorEntityDescription

    @property
    def native_value(self) -> Any:
        """Return the value of the sensor."""
        return None

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit of the sensor."""
        if hasattr(self, "_attr_native_unit_of_measurement"):
            return self._attr_native_unit_of_measurement
        if hasattr(self, "entity_description"):
            return self.entity_description.native_unit_of_measurement
        return None
