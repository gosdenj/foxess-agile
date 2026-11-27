"""Stub of homeassistant.components.switch."""

from ...helpers.entity import Entity, EntityDescription, ToggleEntity


class SwitchEntityDescription(EntityDescription, frozen_or_thawed=True):
    """A class that describes switch entities."""


class SwitchEntity(ToggleEntity):
    """A stand-in for the real SwitchEntity."""

    entity_description: SwitchEntityDescription
