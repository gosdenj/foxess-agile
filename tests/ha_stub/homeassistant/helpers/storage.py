"""Stub of homeassistant.helpers.storage."""


class Store:
    """A stand-in for the real Store."""

    def __init__(self, hass, version, key, *args, **kwargs):
        self.hass = hass
        self.version = version
        self.key = key

    async def async_load(self):
        """Load nothing."""
        return None

    async def async_save(self, data):
        """Save nothing."""
        return None
