"""Uses the fixtures and hooks of tests/integration/conftest.py, as these files did before they were retired."""

import importlib.util
from pathlib import Path

_path = Path(__file__).resolve().parents[2] / "tests" / "integration" / "conftest.py"
_spec = importlib.util.spec_from_file_location("_current_integration_conftest", _path)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
globals().update({k: v for k, v in vars(_module).items() if not k.startswith("__")})
