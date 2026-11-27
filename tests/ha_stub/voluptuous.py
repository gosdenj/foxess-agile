"""A tiny stand-in for voluptuous."""


class Schema:
    """A schema that does nothing."""

    def __init__(self, schema, extra=None):
        self.schema = schema

    def __call__(self, data):
        return data


class Marker:
    """A marker in a schema."""

    def __init__(self, schema, default=None, description=None):
        self.schema = schema
        self.default = default


def Required(schema, default=None, description=None):
    """A required key."""
    return Marker(schema, default, description)


def Optional(schema, default=None, description=None):
    """An optional key."""
    return Marker(schema, default, description)


def In(container, msg=None):
    """A value from a container."""
    def check(value):
        if value not in container:
            raise ValueError(f"{value} not in {container}")
        return value
    return check


def Coerce(type_):
    """A value of a type."""
    return type_
