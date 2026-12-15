"""D-079 and the "JSON not valid" internal error (26 Nov 2026).

The owner clicked Re-score on run-0248. The re-score (6 live Gemini calls, ~70 s) finished and committed, but the dev
proxy cut the request at its 30 s default and answered a plain-text 500; the client ran JSON.parse on it and showed
"... is not valid JSON". These tests pin: the client never surfaces a raw parse error (node tests of api.ts), the proxy
outlasts the longest action, every write goes through the client so the shell's activity bar shows busy → done/error,
and only non-action checks are quiet."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
WEB = ROOT / "apps/web"
RLGYM = WEB / "src/components/rlgym"


@pytest.mark.skipif(
    not shutil.which("node"), reason="node is not installed: api.ts client tests not run"
)
def test_the_client_tests_pass():
    out = subprocess.run(
        ["node", "--test", "--test-timeout=30000", "tests/api.test.mts", "tests/actions.test.mts"],
        cwd=WEB,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-2000:]
    assert re.search(r"ℹ fail 0", out.stdout)


def test_the_proxy_outlasts_the_longest_action():
    cfg = (WEB / "next.config.ts").read_text()
    m = re.search(r"proxyTimeout:\s*([\d_]+)", cfg)
    assert m and int(m.group(1).replace("_", "")) >= 600_000


def test_the_shell_shows_every_action():
    shell = (RLGYM / "RLGym.tsx").read_text()
    assert "<ActivityBar />" in shell
    bar = (RLGYM / "Activity.tsx").read_text()
    for needed in ("onActivity", "disabled = true", "aria-busy", "linkFor", "x.error?.message"):
        assert needed in bar


def test_no_component_writes_around_the_client():
    """A write with a raw fetch would skip the busy state and the readable errors."""
    for f in RLGYM.glob("*.tsx"):
        src = f.read_text()
        for m in re.finditer(r"fetch\(([^)]*)\)", src):
            window = src[m.start() : m.start() + 300]
            assert not re.search(r"method:\s*'(POST|PUT|PATCH|DELETE)'", window), (
                f"{f.name}: raw write fetch"
            )
        assert ".then((r) => r.json())" not in src, (
            f"{f.name}: parses a response without the client"
        )


QUIET = {
    ("Runs.tsx", "admission-check"),  # recomputed as the form changes; not a click
    ("OwnerRun.tsx", "admission-check"),  # the owner form also recomputes admission
    ("RLGym.tsx", "auth/logout"),  # the page navigates away
    ("CustomCode.tsx", "notebook/run"),  # runs a cell and shows output in place; saves nothing
}


def test_only_checks_are_quiet():
    found = set()
    for f in RLGYM.glob("*.tsx"):
        for m in re.finditer(r"\bsend(?:<[^>\n]+>)?\(([^;]*?)quiet: true", f.read_text(), re.S):
            hit = next((q for name, q in QUIET if name == f.name and q in m.group(1)), None)
            assert hit, f"{f.name}: unexpected quiet write: {m.group(1)[:120]}"
            found.add((f.name, hit))
    assert found == QUIET
