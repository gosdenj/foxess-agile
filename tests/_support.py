"""Loading the integration's modules without importing Home Assistant.

``custom_components/foxess_agile/__init__.py`` imports Home Assistant, so the
package itself is never imported by the tests.  A stub package stands in for
it and the modules are loaded from their files with importlib; their relative
imports (``from .const import ...``) then resolve against that stub.

The modules that talk to Home Assistant - ``config_flow`` and ``coordinator`` -
are not loaded at all: the tests only cover the pure ones.
"""

import importlib.util
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "foxess_agile"


def load_module(name):
    """Load one module of the integration, by name.

    ``load_module("planner")`` returns the planner module.  Loading the same
    name twice gives the same module back, so every test file that wants the
    planner shares one copy of it.
    """
    package = sys.modules.get("foxess_agile")
    if package is None:
        package = types.ModuleType("foxess_agile")
        package.__path__ = [str(PACKAGE)]
        sys.modules["foxess_agile"] = package
    key = f"foxess_agile.{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, PACKAGE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module
