"""REQ-B4 baseline inventory. Run with the locked backend Python environment."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
API_SOURCE = "services/backend/src/anvil/api.py"
TABLE = re.compile(
    r"^\s*CREATE TABLE\s+(?:IF NOT EXISTS\s+)?([\w.\"]+)", re.MULTILINE | re.IGNORECASE
)


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise RuntimeError("Snapshot inspection cannot connect to services")


def route_manifest():
    from anvil.api import app

    operations = set()
    for route in app.routes:
        # FastAPI's locked version lazily includes routers with effective paths.
        resolved = (
            route.effective_route_contexts()
            if hasattr(route, "effective_route_contexts")
            else [route]
        )
        for entry in resolved:
            operations.update(
                (method, entry.path) for method in getattr(entry, "methods", None) or ()
            )
    line = next(
        number
        for number, text in enumerate((ROOT / API_SOURCE).read_text().splitlines(), 1)
        if text.startswith("app = FastAPI(")
    )
    return {
        "source": f"{API_SOURCE}:{line}",
        "routes": [
            {"method": method, "path": path} for method, path in sorted(operations)
        ],
    }


def tables():
    files = (ROOT / "services/backend/migrations").glob("*.sql")
    return sorted({name for file in files for name in TABLE.findall(file.read_text())})


def tests():
    backend = ROOT / "services/backend"
    ids = []
    groups = sorted(path for path in (backend / "tests").glob("*") if path.is_dir())
    # Unit and integration suites reuse names, so collect each suite in its own process.
    for group in groups:
        if not any(group.rglob("test_*.py")):
            continue
        selected = group.relative_to(backend).as_posix()
        result = subprocess.run(
            [
                sys.executable,
                "-BI",
                str(Path(__file__).resolve()),
                "--collect-group",
                selected,
            ],
            cwd=backend,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            tail = "\n".join(result.stdout.splitlines()[-30:])
            raise SystemExit(
                f"{selected}: collection exited {result.returncode}\n{tail}\n{result.stderr}"
            )
        ids.extend(
            line
            for line in result.stdout.splitlines()
            if line.startswith("tests/") and "::" in line
        )
    if len(ids) != len(set(ids)) or not ids:
        raise SystemExit("Pytest did not return a unique, nonempty list of test IDs")
    return sorted(ids)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--routes-only", action="store_true")
    parser.add_argument("--collect-group", help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    sys.addaudithook(offline)
    if args.collect_group:
        import pytest

        raise SystemExit(
            pytest.main(
                ["--collect-only", "-q", "-p", "no:cacheprovider", args.collect_group]
            )
        )
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="anvil-baseline-") as scratch:
        root = Path(scratch)
        for name in (
            "apps",
            "services",
            "contracts",
            "fixtures",
            "scripts",
            "docs",
            "tests",
        ):
            (root / name).symlink_to(ROOT / name, target_is_directory=True)
        (root / ".local").mkdir()
        # Two historical integration modules load this fixture during collection.
        (root / ".local/demo-identities.json").write_text("{}\n")
        os.environ.clear()
        os.environ.update(
            ANVIL_ROOT=scratch,
            ANVIL_ENV="local",
            WEB_ORIGIN="http://127.0.0.1:3202",
            ANVIL_LIVE_PROVIDERS_ENABLED="false",
            ANVIL_REAL_EMAIL_ENABLED="false",
            PATH=scratch,
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        )
        manifest = route_manifest()
        (output / "routes.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(f"{len(manifest['routes'])} HTTP method/path pairs")
        if not args.routes_only:
            rows, ids = tables(), tests()
            (output / "tables.txt").write_text("\n".join(rows) + "\n")
            (output / "tests.txt").write_text("\n".join(ids) + "\n")
            print(f"{len(rows)} SQL table names")
            print(f"{len(ids)} pytest test IDs collected, zero executed")


if __name__ == "__main__":
    main()
