"""Stub of homeassistant.config_entries."""


class ConfigEntry:
    """A stand-in for a config entry."""

    def __init__(self, entry_id="entry1", title="FoxESS Agile", data=None,
                 options=None, version=1):
        self.entry_id = entry_id
        self.title = title
        self.data = data or {}
        self.options = options or {}
        self.version = version
        self.update_listeners = []
        self._on_unload = []

    def add_update_listener(self, listener):
        """Listen for the entry being updated."""
        self.update_listeners.append(listener)
        return lambda: self.update_listeners.remove(listener)

    def async_on_unload(self, func):
        """Remember something to undo when the entry is unloaded."""
        self._on_unload.append(func)
        return func
