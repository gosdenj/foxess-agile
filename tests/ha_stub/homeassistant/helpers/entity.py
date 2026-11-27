"""Stub of homeassistant.helpers.entity, faithful about naming."""

from __future__ import annotations

from functools import cached_property
from typing import Any, Mapping

from ..util.frozen_dataclass_compat import FrozenOrThawed
from .typing import UNDEFINED, UndefinedType


class EntityDescription(metaclass=FrozenOrThawed, frozen_or_thawed=True):
    """A class that describes Home Assistant entities."""

    key: str
    device_class: str | None = None
    entity_category: str | None = None
    entity_registry_enabled_default: bool = True
    entity_registry_visible_default: bool = True
    force_update: bool = False
    icon: str | None = None
    has_entity_name: bool = False
    name: str | UndefinedType | None = UNDEFINED
    translation_key: str | None = None
    translation_placeholders: Mapping[str, str] | None = None
    unit_of_measurement: str | None = None


class Entity:
    """A stand-in for the real Entity."""

    _attr_has_entity_name: bool
    _attr_name: str | None
    _attr_translation_key: str | None
    _attr_unique_id: str | None = None
    _attr_extra_state_attributes: dict[str, Any]
    entity_id: str | None = None
    platform: str | None = None
    platform_translations: dict[str, str] = {}

    @property
    def unique_id(self) -> str | None:
        """Return the unique id."""
        return self._attr_unique_id

    @property
    def has_entity_name(self) -> bool:
        """Return if the entity has a name of its own."""
        if hasattr(self, "_attr_has_entity_name"):
            return self._attr_has_entity_name
        if hasattr(self, "entity_description"):
            return self.entity_description.has_entity_name
        return False

    @property
    def translation_key(self) -> str | None:
        """Return the translation key."""
        if hasattr(self, "_attr_translation_key"):
            return self._attr_translation_key
        if hasattr(self, "entity_description"):
            return self.entity_description.translation_key
        return None

    @property
    def _name_translation_key(self) -> str | None:
        """Return the translation key for the entity name."""
        if self.translation_key is None:
            return None
        return (f"component.foxess_agile.entity.{self.platform}"
                f".{self.translation_key}.name")

    def _name_internal(self, device_class_name, platform_translations):
        """Return the name of the entity, the way Home Assistant works it out."""
        if hasattr(self, "_attr_name"):
            return self._attr_name
        if (
            self.has_entity_name
            and (name_translation_key := self._name_translation_key)
            and (name := platform_translations.get(name_translation_key))
        ):
            return name
        if hasattr(self, "entity_description"):
            return self.entity_description.name
        return None

    @cached_property
    def name(self):
        """Return the name of the entity."""
        return self._name_internal(None, self.platform_translations)

    @cached_property
    def entity_category(self):
        """Return the entity category."""
        if hasattr(self, "_attr_entity_category"):
            return self._attr_entity_category
        if hasattr(self, "entity_description"):
            return self.entity_description.entity_category
        return None

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the entity specific state attributes."""
        if hasattr(self, "_attr_extra_state_attributes"):
            return self._attr_extra_state_attributes
        return None

    def async_write_ha_state(self) -> None:
        """Write the state - a no-op in the stub."""


class ToggleEntity(Entity):
    """A stand-in for the real ToggleEntity."""

    _attr_is_on: bool | None = None

    @cached_property
    def is_on(self) -> bool | None:
        """Return if the toggle is on."""
        return self._attr_is_on

    @property
    def state(self):
        """Return the state."""
        if (is_on := self.is_on) is None:
            return None
        return "on" if is_on else "off"
