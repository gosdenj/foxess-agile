"""Stub of homeassistant.core."""


class ConfigEntries:
    """A stand-in for Home Assistant's config entry manager.

    Only the part the integration uses: changing an entry's data.  The real
    method is a callback and does not need awaiting, and neither does this.
    """

    def __init__(self):
        self.updates: list[dict] = []

    def async_update_entry(self, entry, *, data=None, options=None, **kwargs):
        """Change an entry, as Home Assistant does."""
        if data is not None:
            entry.data = dict(data)
        if options is not None:
            entry.options = dict(options)
        self.updates.append(dict(data or {}))
        return True


class HomeAssistant:
    """A stand-in for the real thing."""

    def __init__(self):
        self.data = {}
        self.config_entries = ConfigEntries()


class ServiceCall:
    """A stand-in for a service call."""

    def __init__(self, data=None):
        self.data = data or {}


def callback(func):
    """Mark a function as a callback."""
    return func
