#!/usr/bin/env python3
"""Names that are used but never bound.

Python finds a name like this at the moment it is used, not when the module
is loaded, so a module can be imported, tested and shipped with a name that
only shows up on a code path nobody has taken yet.  Two of them did exactly
that in the coordinator: ``PV_REPORT_INTERVAL`` and ``HISTORY_DAYS`` are
defined in ``const.py`` and used in ``coordinator.py`` without being
imported, and the poll only reached them on the second cycle.

This walks the syntax tree and reports every name that is read but never
bound anywhere in the same module.  It is not a full linter - it does not
know about the scopes, so a local that shadows a global is not a finding -
but it finds the mistake that matters here: a name that is simply missing.

    python3 tools/check_names.py
"""

from __future__ import annotations

import argparse
import ast
import builtins
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: Where to look, and what to skip.
DEFAULT_PATHS = ("custom_components", "tools", "tests")
SKIP_DIRS = {"__pycache__", ".git", "node_modules", "ha_stub"}


def _bind_arguments(names: set[str], args: ast.arguments) -> None:
    """Bind every argument of a function."""
    for argument in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
        names.add(argument.arg)
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)


def bound_names(tree: ast.AST) -> set[str]:
    """Every name that is bound somewhere in the module.

    This is deliberately generous: a name bound in any scope counts.  The
    point is to find names that are bound *nowhere*, so a generous rule
    produces fewer false alarms, not more.
    """
    names: set[str] = {"__file__", "__name__", "__doc__", "__package__"}

    class Binder(ast.NodeVisitor):
        """Collects every binding."""

        def visit_Import(self, node: ast.Import) -> None:
            """An import binds the name it is given."""
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            """A from-import binds the name it is given."""
            for alias in node.names:
                names.add(alias.asname or alias.name)

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            """A function binds its own name and its arguments."""
            names.add(node.name)
            _bind_arguments(names, node.args)
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            """A coroutine binds its own name and its arguments."""
            names.add(node.name)
            _bind_arguments(names, node.args)
            self.generic_visit(node)

        def visit_Lambda(self, node: ast.Lambda) -> None:
            """A lambda binds its arguments."""
            _bind_arguments(names, node.args)
            self.generic_visit(node)

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            """A class binds its own name."""
            names.add(node.name)
            self.generic_visit(node)

        def visit_Name(self, node: ast.Name) -> None:
            """A name that is assigned to is bound."""
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                names.add(node.id)

        def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
            """An except clause binds its name."""
            if node.name:
                names.add(node.name)
            self.generic_visit(node)

        def visit_Global(self, node: ast.Global) -> None:
            """A global declaration names a global."""
            names.update(node.names)

        def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
            """A nonlocal declaration names an enclosing name."""
            names.update(node.names)

    Binder().visit(tree)
    return names


def read_names(tree: ast.AST) -> dict[str, int]:
    """Every name that is read, with the line it is read on."""
    reads: dict[str, int] = {}

    class Reader(ast.NodeVisitor):
        """Collects every read."""

        def visit_Name(self, node: ast.Name) -> None:
            """A name that is only read is not a binding."""
            if isinstance(node.ctx, ast.Load):
                reads.setdefault(node.id, node.lineno)

        def visit_Attribute(self, node: ast.Attribute) -> None:
            """An attribute is read, but the thing before the dot is not."""
            if isinstance(node.value, ast.Name):
                self.visit(node.value)
            else:
                self.generic_visit(node)

    Reader().visit(tree)
    return reads


def check(path: pathlib.Path) -> list[tuple[str, int]]:
    """The names in one file that are read but never bound."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        return [("<syntax error>", exc.lineno or 0)]
    bound = bound_names(tree)
    known = bound | set(dir(builtins))
    findings = []
    for name, line in sorted(read_names(tree).items(),
                             key=lambda item: item[1]):
        if name not in known:
            findings.append((name, line))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", default=list(DEFAULT_PATHS),
                        help="the directories or files to check")
    args = parser.parse_args()

    files: list[pathlib.Path] = []
    for given in args.paths:
        target = pathlib.Path(given)
        if not target.is_absolute():
            target = ROOT / given
        if target.is_file():
            files.append(target)
            continue
        for path in sorted(target.rglob("*.py")):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            files.append(path)

    failures = 0
    for path in files:
        findings = check(path)
        if not findings:
            continue
        failures += len(findings)
        try:
            shown = path.relative_to(ROOT)
        except ValueError:
            shown = path
        for name, line in findings:
            print(f"{shown}:{line}: name '{name}' is used but never bound")
    print(f"\n{len(files)} files checked, {failures} names unbound.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
