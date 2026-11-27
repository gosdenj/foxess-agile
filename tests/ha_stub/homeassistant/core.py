"""Stub of homeassistant.core."""


class HomeAssistant:
    """A stand-in for the real thing."""

    def __init__(self):
        self.data = {}


class ServiceCall:
    """A stand-in for a service call."""

    def __init__(self, data=None):
        self.data = data or {}


def callback(func):
    """Mark a function as a callback."""
    return func
