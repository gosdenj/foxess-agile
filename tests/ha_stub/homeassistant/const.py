"""Stub of homeassistant.const."""

from enum import StrEnum

PERCENTAGE = "%"


class UnitOfEnergy(StrEnum):
    """Energy units."""

    KILO_WATT_HOUR = "kWh"


class UnitOfPower(StrEnum):
    """Power units."""

    KILO_WATT = "kW"


class EntityCategory(StrEnum):
    """Entity categories."""

    CONFIG = "config"
    DIAGNOSTIC = "diagnostic"


class STATE_UNKNOWN:
    """Placeholder."""
