"""Stub of homeassistant.components.button."""

from ...helpers.entity import Entity, EntityDescription


class ButtonEntityDescription(EntityDescription, frozen_or_thawed=True):
    """A class that describes button entities."""


class ButtonEntity(Entity):
    """A stand-in for the real ButtonEntity."""

    entity_description: ButtonEntityDescription

    async def async_press(self) -> None:
        """Handle the button press."""
