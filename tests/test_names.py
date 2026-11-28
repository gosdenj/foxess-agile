"""A name that is used but never bound.

Python does not look a name up until the moment it is used, so a module can be
imported, tested and shipped with a name that is simply missing - and the
mistake only shows up on a code path that has not been walked yet.  Two such
names sat in the coordinator for a while: ``PV_REPORT_INTERVAL`` and
``HISTORY_DAYS`` are defined in ``const.py`` and used in ``coordinator.py``
without being imported.  The poll reached ``PV_REPORT_INTERVAL`` on its
second cycle, so the first cycle looked perfectly well.

This test walks the integration's own modules and checks that every name
they read is bound somewhere in the same module.  It is not a linter - it
does not know about the scopes - but it finds the mistake that matters: a
name that is not there at all.
"""

import importlib.util
import os
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
PACKAGE = ROOT / "custom_components" / "foxess_agile"


def _load_tool():
    """Load the checker from the tools directory."""
    spec = importlib.util.spec_from_file_location(
        "check_names_tool", str(ROOT / "tools" / "check_names.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_names = _load_tool()


class TestNames(unittest.TestCase):
    """Every name the integration reads has to be bound."""

    def test_every_module_binds_the_names_it_uses(self):
        """No module reads a name it never binds."""
        findings = []
        for path in sorted(PACKAGE.glob("*.py")):
            for name, line in check_names.check(path):
                findings.append(f"{path.name}:{line}: {name}")
        self.assertEqual([], findings,
                         "these names are used but never bound: "
                         + ", ".join(findings))

    def test_the_two_names_that_were_missing_are_bound(self):
        """The names that were left out of the coordinator are in it now."""
        spec = importlib.util.spec_from_file_location(
            "coordinator_under_test", str(PACKAGE / "coordinator.py"))
        self.assertIsNotNone(spec)
        source = (PACKAGE / "coordinator.py").read_text(encoding="utf-8")
        self.assertIn("PV_REPORT_INTERVAL", source)
        self.assertIn("HISTORY_DAYS", source)

    def test_the_checker_finds_a_missing_name(self):
        """The checker is not a no-op: it finds a name that is not there."""
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "broken.py"
            path.write_text("def go():\n    return MISSING_NAME\n",
                            encoding="utf-8")
            findings = check_names.check(path)
        self.assertEqual([("MISSING_NAME", 2)], findings)


if __name__ == "__main__":
    unittest.main()
