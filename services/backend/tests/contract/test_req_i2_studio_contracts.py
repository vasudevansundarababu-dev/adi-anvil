import json
import re
from hashlib import sha256
from pathlib import Path, PurePosixPath

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable

VENDOR = Path(__file__).resolve().parents[4] / "contracts/studio-v3"
STUDIO_COMMIT = "16f8884d743e816a73789b4b2e080bab065a8201"
MANIFEST_SHA256 = "f4357c6eb3b60e5ecbdf93b379d2cad2afc4abb0c90124f453019ab76ca172dd"
PROFILE_SHA256 = "b956cb835dd40b60792cda353de6943718ff3ce20c4d23eb3f7e383b0de6741c"
SUITES = ("aml-uc1", "aml-uc2", "aml-uc3", "aml-uc4", "kyc-k1", "kyc-k2", "kyc-k3", "kyc-k4")
FIXTURES = {
    "template.json": "template.v3",
    "plan.ok.json": "plan.v1",
    "plan.invalid-order.json": "plan.v1",
    "trace.pass.json": "trace.v1",
    "trace.right-for-wrong-reason.json": "trace.v1",
    "verdict.pass.expected.json": "verdict.v1",
    "verdict.rfwr.expected.json": "verdict.v1",
}
NEGATIVES = (
    "check-missing-id.json",
    "check-unknown-result.json",
    "template-forbidden-tool.json",
    "trace-unknown-effect.json",
)


def manifest_entries(data):
    entries = {}
    for line in data.decode("ascii").splitlines():
        found = re.fullmatch(r"([0-9a-f]{64})  ((?:schemas/|fixtures/v3/)[A-Za-z0-9._/-]+)", line)
        assert found, f"Invalid Studio manifest entry: {line}"
        digest, name = found.groups()
        path = PurePosixPath(name)
        assert name == path.as_posix() and not path.is_absolute() and ".." not in path.parts
        assert name not in entries, f"Duplicate Studio manifest entry: {name}"
        entries[name] = digest
    assert entries, "Studio manifest is empty"
    return entries


def pointer(path):
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in path)


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture(scope="module")
def canonical_bytes():
    data = (VENDOR / "SHA256SUMS").read_bytes()
    assert sha256(data).hexdigest() == MANIFEST_SHA256, f"Studio receipt changed at {STUDIO_COMMIT}"
    entries = manifest_entries(data)
    all_files = sorted(path for path in VENDOR.rglob("*") if path.is_file())
    assert all(
        not path.is_symlink() and path.resolve().is_relative_to(VENDOR) for path in all_files
    )
    names = {path.relative_to(VENDOR).as_posix() for path in all_files}
    assert names == {*entries, "SHA256SUMS"}
    assert len(entries) == 85
    for name, digest in entries.items():
        assert sha256((VENDOR / name).read_bytes()).hexdigest() == digest, name
    return entries


@pytest.fixture(scope="module")
def schema_registry(canonical_bytes):
    documents = {
        Path(name).name.removesuffix(".schema.json"): read(VENDOR / name)
        for name in canonical_bytes
        if name.startswith("schemas/")
    }
    ids = {document["$id"] for document in documents.values()}
    assert len(ids) == len(documents)
    for document in documents.values():
        Draft202012Validator.check_schema(document)
    # No retrieval callback: references must resolve from the pinned local registry.
    registry = Registry().with_resources(
        (document["$id"], Resource.from_contents(document)) for document in documents.values()
    )
    return documents, registry


@pytest.fixture(scope="module")
def validator(schema_registry):
    documents, registry = schema_registry
    return lambda name: Draft202012Validator(
        documents[name], registry=registry, format_checker=FormatChecker()
    )


def test_req_i2_vendored_bytes_match_studio_and_profile_pin(canonical_bytes):
    assert sum(name.startswith("schemas/") for name in canonical_bytes) == 16
    assert canonical_bytes["schemas/rlgym.enterprise-metrics.v1.schema.json"] == PROFILE_SHA256


def test_req_i2_all_schema_references_resolve_offline(schema_registry):
    documents, registry = schema_registry

    def references(value, path=()):
        if isinstance(value, dict):
            for key, child in value.items():
                position = (*path, key)
                if key in ("$ref", "$dynamicRef", "$recursiveRef"):
                    yield pointer(position), child
                else:
                    yield from references(child, position)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from references(child, (*path, index))

    missing = []
    for name, document in documents.items():
        resolver = registry.resolver(document["$id"])
        for path, ref in references(document):
            try:
                resolver.lookup(ref)
            except Unresolvable:
                missing.append(f"{name}{path} → {ref}")
    assert not missing, "\n".join(missing)


def test_req_i2_compiled_bundle_nonempty_release_gate(validator):
    digest = "a" * 64
    issue = {
        "code": "FIXTURE_GATE",
        "path": "/template/key",
        "blocking": True,
        "owner": "Anvil",
        "message": "Synthetic release gate finding",
        "action": "Review the fixture",
    }
    bundle = {
        "template": {"key": "fixture", "version": 1, "sha256": digest},
        "compiler_version": 1,
        "gozen_graphs": [],
        "pddl_domain": {"sha256": digest, "ref": "fixture-domain"},
        "evaluator_configs": [],
        "path_configs": [],
        "reference_plans": [],
        "metric_protocol_ref": {"sha256": digest},
        "readable_tables_ref": "fixture-tables",
        "release_gate_results": [issue],
    }
    compiled = validator("compiled-bundle.v1")
    compiled.validate(bundle)
    issue["owner"] = "invalid-owner"
    errors = {
        (pointer(error.absolute_path), error.validator) for error in compiled.iter_errors(bundle)
    }
    assert errors == {("/release_gate_results/0/owner", "enum")}


def test_req_i2_req_t1_req_t2_req_t3_fixture_inventory(canonical_bytes, validator):
    expected = {
        f"fixtures/v3/{suite}/{name}" for suite in SUITES for name in (*FIXTURES, "README.md")
    }
    expected.update(f"fixtures/v3/invalid/{name}" for name in (*NEGATIVES, "expected.json"))
    assert {name for name in canonical_bytes if name.startswith("fixtures/")} == expected
    result_types = set()
    for suite in SUITES:
        folder = VENDOR / "fixtures/v3" / suite
        template = read(folder / "template.json")
        procedure = template["procedure"]
        checks = procedure["common"]["checks"] + [
            check for group in procedure["application_types"] for check in group["checks"]
        ]
        assert 6 <= len(checks) <= 12
        assert "Source:" in (folder / "README.md").read_text()
        result_types.update(check["result_type"] for check in checks)
    assert result_types == set(validator("check.v1").schema["properties"]["result_type"]["enum"])


@pytest.mark.parametrize("suite", SUITES)
@pytest.mark.parametrize(("filename", "schema"), FIXTURES.items())
def test_req_i2_positive_fixture_schema(validator, suite, filename, schema):
    validator(schema).validate(read(VENDOR / "fixtures/v3" / suite / filename))


@pytest.mark.parametrize("filename", NEGATIVES)
def test_req_i2_exact_negative_schema_pointer(validator, filename):
    folder = VENDOR / "fixtures/v3/invalid"
    expected = read(folder / "expected.json")
    assert set(expected) == set(NEGATIVES)
    spec = expected[filename]
    errors = validator(spec["schema"]).iter_errors(read(folder / filename))
    assert {(pointer(error.absolute_path), error.validator) for error in errors} == {
        (spec["pointer"], spec["keyword"])
    }


@pytest.mark.parametrize("suite", SUITES)
def test_req_i2_req_p2_fixture_workflow_controls(canonical_bytes, suite):
    folder = VENDOR / "fixtures/v3" / suite

    def valid_order(plan):
        steps = plan["steps"]
        ids = [step["step_id"] for step in steps]
        return len(ids) == len(set(ids)) and all(
            set(step["depends_on"]) <= set(ids[:position]) for position, step in enumerate(steps)
        )

    def missing_citations(trace):
        calls = {call["call_id"] for call in trace["calls"]}
        return sum(fact["citation"]["call_id"] not in calls for fact in trace["facts"])

    assert valid_order(read(folder / "plan.ok.json"))
    assert not valid_order(read(folder / "plan.invalid-order.json"))
    assert missing_citations(read(folder / "trace.pass.json")) == 0
    assert missing_citations(read(folder / "trace.right-for-wrong-reason.json")) == 1
    assert read(folder / "verdict.pass.expected.json")["case"]["case_pass"] is True
    failure = read(folder / "verdict.rfwr.expected.json")
    assert failure["case"]["case_pass"] is False
    assert sum(check["verdict"] == "RIGHT_FOR_WRONG_REASON" for check in failure["checks"]) == 1


def test_req_i2_harness_rejects_duplicate_or_traversing_manifest_paths():
    entry = "a" * 64 + "  schemas/example.schema.json\n"
    with pytest.raises(AssertionError, match="Duplicate"):
        manifest_entries((entry * 2).encode())
    with pytest.raises(AssertionError):
        manifest_entries(("a" * 64 + "  fixtures/v3/../outside.json\n").encode())
    assert pointer(("field/a~b", 0)) == "/field~1a~0b/0"
