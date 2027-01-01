"""Retired tests (owner, 1 Jan 2027): they cover older templates and environments; only the current template and the ones being
authored now are current. They are kept, not deleted, and they never run in the default `pytest tests`.
Run them with `pytest tests_legacy`. See TEST-AUDIT.md at the repository root.

Each file sits at the same depth as before (tests/<dir>/x.py -> tests_legacy/<dir>/x.py), so `Path(__file__).parents`
still resolves. The original folders stay importable, since many of these files import helpers from current tests."""

import sys
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1] / "tests"
for _name in ("unit", "contract", "integration", "e017", "e021"):
    if str(_TESTS / _name) not in sys.path:
        sys.path.append(str(_TESTS / _name))
