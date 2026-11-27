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
