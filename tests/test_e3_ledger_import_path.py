"""Regression guard for E3 test import path.

Ensures E3 modules are importable using repository runtime convention:
PYTHONPATH=src with top-level package imports (no `src.` prefix).
"""

from e3_ledger import persist, query


def test_e3_modules_importable_via_pythonpath_src():
    assert persist is not None
    assert query is not None
