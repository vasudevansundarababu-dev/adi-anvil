"""C6 guards for existing Gym source and the isolated build configuration."""

import ast
import hashlib
import json
import os
import re
import shlex
import subprocess
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
import yaml
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import case_manifest

ROOT = Path(__file__).resolve().parents[4]
DATA = json.loads(Path(__file__).with_name("c6-principles.json").read_text())
NAMES = re.compile(
    r"(?<![a-z0-9])(?:"
    + "|".join(re.escape(name).replace(r"\-", r"[-_ ]?") for name in DATA["use_case_names"])
    + r")(?![0-9])",
    re.IGNORECASE,
)
SOURCE_ROOTS = {"apps", "services", "infra", "scripts", "contracts", ".agents"}
SOURCE_SUFFIXES = {
    ".conf",
    ".css",
    ".env",
    ".example",
    ".js",
    ".cjs",
    ".json",
    ".mjs",
    ".properties",
    ".py",
    ".sh",
    ".sql",
    ".toml",
    ".ts",
    ".tsx",
    ".yaml",
    ".yml",
}
BROWSER_COMMAND = re.compile(
    r"\b(?:playwright|cypress|selenium|puppeteer|chromedriver|chromium|google-chrome|"
    r"firefox|browserstack|saucelabs)\b|\b(?:test:e2e|test:browser)\b",
    re.IGNORECASE,
)
PACKAGE_SCRIPT = re.compile(r"\b(?:pnpm|npm|yarn)\s+(?:run\s+)?([\w:-]+)")
ENDPOINT_KEY = re.compile(r"(?:^|_)(?:URL|URI|DSN|ISSUER|ORIGIN|PORT|DATABASE|DBNAME|DB)$")
LIBPQ_ENDPOINT_KEYS = {"PGPORT", "PGDATABASE", "PGHOST", "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"}
PILOT_PORTS = set(DATA["pilot_endpoints"]["ports"])
DB_NAMES = set(DATA["pilot_endpoints"]["databases"])


def occurrences(path, lines):
    found = Counter()
    for line in lines:
        fingerprint = hashlib.sha256(line.strip().encode()).hexdigest()[:20]
        for match in NAMES.finditer(line):
            found[(path, match[0].casefold(), fingerprint)] += 1
    return found


def new_names(observed, recorded):
    extra = observed - recorded
    assert not extra, (
        "New template names in product paths (file, spelling, line fingerprint): "
        + repr(sorted(extra.items()))
    )


def product_files():
    files = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT
    ).decode()
    for filename in sorted(set(files.split("\0")) - {""}):
        path = Path(filename)
        if path.parts[0] not in SOURCE_ROOTS and filename not in {".env.example", "package.json"}:
            continue
        if {"tests", "tests_legacy", "test", "fixtures", "node_modules", ".local", ".secrets"} & set(path.parts):
            continue
        if path.name == ".env" or (ROOT / path).is_symlink() or not (ROOT / path).is_file():
            continue
        if (
            path.suffix in SOURCE_SUFFIXES
            or path.name.endswith("Dockerfile")
            or (path.parts[0] == ".agents" and path.suffix == ".md")
        ):
            yield path


def test_c6_a01_no_new_product_use_case_names():
    observed = Counter()
    for path in product_files():
        observed.update(
            occurrences(path.as_posix(), [str(path), *(ROOT / path).read_text().splitlines()])
        )
    recorded = Counter({tuple(key): count for *key, count in DATA["allowed_occurrences"]})
    new_names(observed, recorded)


class CaseDataInRelease(AssertionError):
    """The real Gym reader exposed changed case data under one template bundle identity."""


def require_case_independence(before, after):
    if before != after:
        raise CaseDataInRelease(
            "Adding a case changed Gym's release-bound case roster or protected compile inputs."
        )


def compiled_consumption(monkeypatch, case_ids):
    # Supply synthetic authenticated-peer responses. The real Gym loader validates the entire
    # manifest and each compile-input digest; no Studio compiler runs in this repository.
    release, bundle = "a" * 64, "b" * 64
    dataset = {
        "alias": "synthetic-dataset",
        "version": len(case_ids),
        "sha256": str(len(case_ids)) * 64,
    }
    documents = {}
    rows = []
    for case_id in case_ids:
        truth = jcs_sha256({"case_id": case_id, "expected": "sample"})
        inputs = {
            "schema_version": "studio.case-compile-inputs.v1",
            "bundle_sha256": bundle,
            "case_id": case_id,
            "case_truth_sha256": truth,
            "compile_inputs": {
                "row_type": "sample",
                "project": {},
                "facts": {"case_signal": case_id},
                "available": {},
            },
        }
        digest = jcs_sha256(inputs)
        documents[digest] = inputs
        rows.append(
            {
                "case_id": case_id,
                "coverage_row_id": "sample",
                "seed_id": case_id,
                "split": "eval",
                "variant": "original",
                "application_type": "sample",
                "reset_digest": "d" * 64,
                "planning_problem_digest": "e" * 64,
                "truth_digest": truth,
                "compile_inputs_digest": digest,
            }
        )
    document = {
        "schema_version": "adi.case-manifest.v1",
        "release_sha256": release,
        "bundle_sha256": bundle,
        "canonical_model": {"ref": "sample", "sha256": "f" * 64, "status": "approved"},
        "dataset": dataset,
        "coverage_verification_sha256": "0" * 64,
        "coverage_approval_id": "sample",
        "cases": rows,
    }

    def manifest_response(requested):
        assert requested == release
        return document, jcs_sha256(document)

    def compile_response(kind, digest):
        assert kind == "case-truth"
        return documents[digest]

    monkeypatch.setattr(case_manifest.integrations, "studio_case_manifest", manifest_response)
    monkeypatch.setattr(
        case_manifest.integrations, "studio_release_case_artifact", compile_response
    )
    manifest, _ = case_manifest.load(release, bundle_digest=bundle, dataset=dataset)
    return manifest.dataset, manifest.cases, case_manifest.compiled_case_inputs(manifest)


@pytest.mark.xfail(
    strict=True,
    raises=CaseDataInRelease,
    reason="S2/S5/S10: Gym still consumes Studio's release-bound dataset, cases and compiler inputs.",
)
def test_c6_a02_gym_compiled_reader_does_not_change_when_cases_are_added(monkeypatch):
    require_case_independence(
        compiled_consumption(monkeypatch, ["baseline"]),
        compiled_consumption(monkeypatch, ["baseline", "added"]),
    )


def legacy_issuer():
    # Read the non-secret string from native bootstrap without invoking it or loading .env.
    tree = ast.parse((ROOT / "scripts/local.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "OIDC_ISSUER":
                    return ast.literal_eval(value)
    raise AssertionError("Gym bootstrap issuer changed; confirm the new launcher default.")


def endpoint_settings(path):
    """Extract connection findings without handing raw settings to pytest."""
    findings = {}
    for line in path.read_text().splitlines():
        key, separator, value = line.strip().removeprefix("export ").partition("=")
        key = key.strip()
        if (
            not separator
            or not (ENDPOINT_KEY.search(key) or key in LIBPQ_ENDPOINT_KEYS)
            or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key)
        ):
            continue
        try:
            fields = shlex.split(value, comments=True)
        except ValueError:
            findings[key] = ["has an invalid endpoint setting"]
            continue
        if fields:
            findings[key] = inspect_endpoint(key, " ".join(fields))
    return findings


def inspect_endpoint(key, value):
    if "$" in value or "`" in value:
        return ["contains an unresolved endpoint"]
    if key in {"PGSERVICE", "PGSERVICEFILE"}:
        return ["uses an unresolved PostgreSQL service configuration"]
    if key.endswith("_PORT") or key == "PGPORT":
        if not re.fullmatch(r"[0-9]{1,5}", value) or not 0 < int(value) <= 65535:
            return ["has an invalid port"]
        ports, databases = {str(int(value))}, set()
    elif "://" in value:
        try:
            parsed = urlsplit(value)
            ports = {str(parsed.port)}
            databases = {unquote(parsed.path).strip("/"), unquote(parsed.hostname or "")}
            if parsed.scheme.startswith("postgres"):
                conn = conninfo_to_dict(value)
                ports.update(conn.get("port", "").split(","))
                databases.add(conn.get("dbname", ""))
        except (ValueError, ProgrammingError):
            return ["has an invalid endpoint"]
    elif "=" in value and key.endswith(("_DSN", "_DATABASE_URL")):
        try:
            conn = conninfo_to_dict(value)
        except ProgrammingError:
            return ["has an invalid PostgreSQL endpoint"]
        ports, databases = set(conn.get("port", "").split(",")), {conn.get("dbname", "")}
    elif key.endswith(("_URL", "_URI", "_DSN", "_ISSUER", "_ORIGIN")):
        return ["has an invalid or unsupported endpoint"]
    else:
        ports, databases = set(), {value}
    findings = [f"uses pilot port {port}" for port in sorted(ports & PILOT_PORTS)]
    if databases & DB_NAMES:
        findings.append("names a pilot database")
    return findings


def check_build_endpoints(findings, default_issuer):
    problems = [
        f"{key} {problem}" for key, details in sorted(findings.items()) for problem in details
    ]
    if "OIDC_ISSUER" not in findings:
        problems.extend(
            f"OIDC_ISSUER {problem} (bootstrap default; build has no override)"
            for problem in inspect_endpoint("OIDC_ISSUER", default_issuer)
        )
    assert not problems, "\n".join(problems)


def test_c6_a08_external_build_config_does_not_name_pilot_endpoints():
    path = Path(os.environ.get("ANVIL_C6_BUILD_CONFIG", ROOT.parent / "gym.env"))
    assert path.is_file(), "Set ANVIL_C6_BUILD_CONFIG to the separately retained Gym build env."
    settings = endpoint_settings(path)
    assert {"DATABASE_URL", "MIGRATION_DATABASE_URL", "WORKER_DATABASE_URL"} <= settings.keys()
    check_build_endpoints(settings, legacy_issuer())


def runs_browser(command, scripts, seen=frozenset()):
    if BROWSER_COMMAND.search(command):
        return True
    calls = {name for name in PACKAGE_SCRIPT.findall(command) if name in scripts} - seen
    return any(runs_browser(scripts[name], scripts, seen | {name}) for name in calls)


def check_workflow(path, document, scripts):
    failures = []
    for name, job in document.get("jobs", {}).items():
        for index, step in enumerate(job.get("steps", ()), start=1):
            if runs_browser(step.get("run", "") or step.get("uses", ""), scripts):
                failures.append(f"{path} job {name} step {index}")
    return failures


def require_browser_free(failures):
    assert not failures, (
        "Browser work is present, including manually dispatched jobs: " + ", ".join(failures)
    )


def test_c6_a10_no_workflow_job_runs_a_browser():
    scripts = json.loads((ROOT / "package.json").read_text())["scripts"]
    failures = []
    for path in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
        failures.extend(
            check_workflow(path.relative_to(ROOT), yaml.safe_load(path.read_text()), scripts)
        )
    require_browser_free(failures)


def test_c6_a01_clean_and_planted_repeated_name():
    path = "services/example.py"
    recorded = occurrences(path, ["label = 'aml-uc1'"])
    new_names(occurrences(path, ["label = 'aml-uc1'", "label = 'generic'"]), recorded)
    with pytest.raises(AssertionError, match="New template names"):
        new_names(occurrences(path, ["label = 'aml-uc1'"] * 2), recorded)
    with pytest.raises(AssertionError, match="New template names"):
        new_names(occurrences("apps/new.py", ["label = 'KYC_K4'"]), recorded)


def test_c6_a02_clean_and_planted_case_are_seen_by_the_real_reader(monkeypatch):
    before = compiled_consumption(monkeypatch, ["baseline"])
    require_case_independence(before, compiled_consumption(monkeypatch, ["baseline"]))
    after = compiled_consumption(monkeypatch, ["baseline", "added"])
    assert [row.case_id for row in after[1]] == ["baseline", "added"]
    assert set(after[2]) == {"baseline", "added"}
    with pytest.raises(CaseDataInRelease):
        require_case_independence(before, after)


def test_c6_a08_clean_and_planted_endpoints(tmp_path):
    cfg = tmp_path / "build.env"
    safe = "DATABASE_URL=postgresql://127.0.0.1:55443/adi_gym_v3_build\nOIDC_ISSUER=http://127.0.0.1:19181/realms/build\n"
    cfg.write_text(safe)
    check_build_endpoints(endpoint_settings(cfg), legacy_issuer())
    cfg.write_text(
        safe
        + "WORKER_DATABASE_URL=postgresql://dummy:never-report@127.0.0.1:55443/adi_gym_v3_pilot\n"
    )
    findings = endpoint_settings(cfg)
    assert "never-report" not in repr(findings)
    with pytest.raises(AssertionError, match="WORKER_DATABASE_URL names a pilot database"):
        check_build_endpoints(findings, legacy_issuer())
    cfg.write_text(safe.replace(":19181", ":8180"))
    with pytest.raises(AssertionError, match="OIDC_ISSUER uses pilot port 8180"):
        check_build_endpoints(endpoint_settings(cfg), legacy_issuer())
    cfg.write_text(safe + "PGPORT=8180\n")
    with pytest.raises(AssertionError, match="PGPORT uses pilot port 8180"):
        check_build_endpoints(endpoint_settings(cfg), legacy_issuer())
    cfg.write_text(safe.splitlines()[0] + "\n")
    with pytest.raises(AssertionError, match="bootstrap default"):
        check_build_endpoints(endpoint_settings(cfg), legacy_issuer())


def test_c6_a10_clean_and_planted_manual_indirect_browser_job():
    clean = {"jobs": {"unit": {"steps": [{"run": "pnpm test:unit"}]}}}
    scripts = {"test:unit": "pytest tests/unit", "browser-check": "pnpm exec playwright test"}
    require_browser_free(check_workflow("clean.yml", clean, scripts))
    planted = {
        "on": "workflow_dispatch",
        "jobs": {"manual": {"steps": [{"run": "pnpm browser-check"}]}},
    }
    with pytest.raises(AssertionError, match="planted.yml job manual step 1"):
        require_browser_free(check_workflow("planted.yml", planted, scripts))
