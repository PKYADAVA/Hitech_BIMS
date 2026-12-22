"""No Alert Hub module may use a name it never defined or imported.

A detector runs only from the scheduled scan, which catches whatever it raises
and carries on, and the smoke tests run every detector against an empty
database where most of them return before reaching the line that matters. So a
missing import in the middle of a function can sit in production for months,
costing the alert and leaving only a line in the log.

Python reports it only when that line executes. This reads each module's symbol
tables instead and fails on any name a function uses as a global that the module
neither defines, imports nor finds among the builtins — which is exactly what
the ``NameError`` would have been, found without running anything.
"""
from __future__ import annotations

import builtins
import symtable
from pathlib import Path

from django.test import SimpleTestCase

PACKAGE = Path(__file__).resolve().parent.parent
SKIPPED = {"tests", "migrations", "__pycache__"}
MODULE_DUNDERS = {"__file__", "__name__", "__doc__", "__package__", "__spec__",
                  "__loader__", "__builtins__", "__class__", "__path__"}


def _modules():
    for path in sorted(PACKAGE.rglob("*.py")):
        if SKIPPED.isdisjoint(path.relative_to(PACKAGE).parts):
            yield path


def _undefined(source: str, label: str) -> list[str]:
    """``"name (in scope, line)"`` for each global a scope reads that nothing provides."""
    top = symtable.symtable(source, label, "exec")
    provided = {
        s.get_name() for s in top.get_symbols()
        if s.is_assigned() or s.is_imported() or s.is_namespace() or s.is_parameter()
    }
    known = provided | set(dir(builtins)) | MODULE_DUNDERS

    missing: list[str] = []

    def walk(table):
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if (table is not top and symbol.is_referenced() and symbol.is_global()
                    and name not in known):
                missing.append(f"{name} (in {table.get_name()}, line {table.get_lineno()})")
        for child in table.get_children():
            walk(child)

    walk(top)
    return missing


class UndefinedNameTests(SimpleTestCase):
    def test_every_name_a_function_reads_is_defined_or_imported(self):
        problems = {}
        for path in _modules():
            found = _undefined(path.read_text(encoding="utf-8"), str(path))
            if found:
                problems[str(path.relative_to(PACKAGE))] = found
        self.assertEqual(problems, {}, "names used but never defined or imported")

    def test_the_check_notices_a_missing_import(self):
        """A check that cannot fail proves nothing, so show it failing."""
        broken = "def f():\n    return birds_placed([1])\n"
        self.assertEqual(_undefined(broken, "<broken>"), ["birds_placed (in f, line 1)"])

    def test_the_check_accepts_imports_builtins_and_local_names(self):
        fine = (
            "from os import path\n"
            "def f(x):\n"
            "    from math import floor\n"
            "    y = [len(i) for i in x]\n"
            "    return floor(len(y)) + len(path.sep)\n"
        )
        self.assertEqual(_undefined(fine, "<fine>"), [])
