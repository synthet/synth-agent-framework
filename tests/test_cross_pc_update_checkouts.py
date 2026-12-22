"""Runs the cross-pc-update-checkouts helper's tests from tests/, so CI covers them."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / ".claude/skills/cross-pc-update-checkouts/scripts/test_update_checkouts.py"
_spec = importlib.util.spec_from_file_location("cross_pc_update_checkouts_tests", PATH)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

globals().update({
    f"TestUpdateCheckouts{name}": case for name, case in vars(_mod).items()
    if isinstance(case, type) and issubclass(case, unittest.TestCase) and case.__module__ == _mod.__name__
    and any(n.startswith("test") for n in vars(case))
})
