"""Run the release-scoped bank check with Studio's actual reader and offline ZEN."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.encoders import jsonable_encoder
from jsonschema import Draft202012Validator

from anvil.rlgym import integrations
from anvil.rlgym.catalog import (
    dataset_proof,
    rule_bank,
    rule_bank_check,
    rule_studio,
    rule_studio_zen,
)
from anvil.rlgym.plugins.contract import jcs_sha256


def test_req_v4_d88_uc1_scope_rule_blocks_and_a_varying_rule_passes_on_real_cases(monkeypatch):
    port = os.environ.get("D88_SCRATCH_PG_PORT")
    if not port:
        pytest.skip("Run explicitly with a disposable adi-d88-scratch PostgreSQL container.")
    assert int(port) >= 49152
    assert subprocess.check_output(
        ["docker", "port", "adi-d88-scratch", "5432/tcp"], text=True,
    ).strip() == f"127.0.0.1:{port}"

    from test_req_v4_rule_bank import decision
    from test_req_v4_rule_bank_values import scope_draft
    from utility.environment_studio.compiler import builtin_catalog
    from utility.environment_studio.v4_build import compile_tools
    from utility.synthetic_bank import database, reads, schema, seed
    from utility.templates.v4_fit import fit_data, model_ref

    releases = json.loads(Path(os.environ["D88_RELEASE_FIXTURE"]).read_text())
    template, = [row["compiled"]["template"] for row in releases
                 if row["compiled"]["template"]["template"]["key"] == "aml-uc1"]
    Draft202012Validator(json.loads(Path(os.environ["D88_TEMPLATE_SCHEMA"]).read_text())).validate(template)
    kind, = [row["name"] for row in template["case_kinds"]]
    ref = model_ref(template)
    assert ref == schema.MODEL_REF
    scope = fit_data(ref)["case_types"][kind]
    monkeypatch.setattr(database, "BUILD_PORT", int(port))
    url = f"postgresql://postgres@127.0.0.1:{port}/{database.STUDIO_DATABASE}"
    database.initialize(url, seed.SEED, seed.generate())

    catalog = builtin_catalog(ref)
    environment = SimpleNamespace(
        model_ref=ref, key="d88-scratch", catalog_version=catalog["version"],
        operations=[tool for tool in catalog["tools"]
                    if tool.get("kind") == "read" and tool.get("entity") in {"case", "alert"}],
    )
    spec = compile_tools(environment, None).document
    env = {"id": "scratch", "version": 1, "spec_sha256": jcs_sha256(spec)}
    shape = rule_bank.fact_shape(ref, spec)
    release = str(uuid4())
    export = jcs_sha256(template)
    pin = {"export_sha256": export, "template": {"release_id": release}}
    monkeypatch.setattr(rule_studio.environment_readiness, "dataset_environment", lambda *_args, **_kw: (env, []))
    monkeypatch.setattr(dataset_proof, "environment_spec", lambda *_: spec)

    def registry(path, *, params):
        root = f"/v4/publications/{release}/cases"
        assert params["case_kind"] == kind
        with database.reader(url) as bank:
            revision = reads.case_revision(bank)
            assert params.get("revision", revision) == revision
            if path == root:
                rows = reads.suite_cases(bank, scope, after=params["after"], limit=101, revision=revision)
                return {"revision": revision, "model_ref": ref, "cases": rows[:100],
                        "next_after": rows[99]["case_id"] if len(rows) > 100 else None}
            case_id = path.removeprefix(root + "/")
            assert reads.suite_cases(bank, scope, after="", limit=1, revision=revision, case_id=case_id)
            rows = reads.case_records(bank, case_id)
            payload = jsonable_encoder({"records": rows, "profile": reads.case_profile(bank, rows)})
            return {**payload, "revision": revision, "case_id": case_id, "sha256": jcs_sha256(payload)}

    monkeypatch.setattr(integrations, "registry_get", registry)
    ctx = SimpleNamespace(c=None, ws=uuid4())
    snapshot = rule_bank_check.read(ctx, pin, [kind])
    _, facts, _ = snapshot
    assert len(facts) >= rule_bank_check.SAMPLE_SIZE
    assert rule_bank_check.value_sets(shape, facts)["case.entity_id"]["values"] == ["SYN-BANK_ENTITY-00000"]
    assert rule_bank_check.value_sets(shape, facts)["case.owner_role"]["count"] == 0
    manifest = rule_studio_zen.engine()
    assert manifest["image"] == subprocess.check_output([
        "docker", "image", "inspect", "--format", "{{.Id}}", "rlgym-local/verifier-gorules-zen:1.0.0",
    ], text=True).strip()

    bad = scope_draft("NB-US")
    prior = {"id": uuid4(), "approved_by": "Original reviewer", "draft": bad,
             "receipt": {"passed": True, "engine": manifest["image"]}}
    row = {"reference": "scope", "case_kinds": [kind], "source": {"text_sha256": "scope-sha"}}
    monkeypatch.setattr(rule_studio.eval_readiness, "_project", lambda *_: pin)
    monkeypatch.setattr(rule_studio, "source_rows", lambda *_: (export, [row]))
    monkeypatch.setattr(rule_studio, "_latest", lambda *_: prior)
    monkeypatch.setattr(rule_studio, "_active", lambda *_: None)
    monkeypatch.setattr(rule_studio, "bank_shape", lambda *_: shape)
    monkeypatch.setattr(rule_bank_check, "read", lambda *_, **__: snapshot)
    state, = rule_studio.status(ctx, "project")["rules"]
    assert state["status"] == "Blocked" and prior["approved_by"] == "Original reviewer"
    assert state["gap"].startswith('This value never occurs in the bank: "NB-US"')
    assert state["real_bank"]["run"] == 30

    jdm = decision(expression="alert[0].score >= 55")
    examples = [
        {"name": str(score), "input": {"alert": [{"score": score}]}, "expected": {"accept": score >= 55}}
        for score in [54, 55, 56]
    ]
    assert rule_studio_zen.check_vectors(manifest, jdm, examples)["passed"]
    real = rule_bank_check.check(manifest, jdm, shape, snapshot)
    assert real["passed"] and real["run"] == 30
    assert {row["result"] for row in real["outputs"]} == {'{"accept":true}', '{"accept":false}'}
    print(f"{kind}: {len(facts)} canonical bank cases, {real['run']} checked in pinned offline ZEN")
    print(state["gap"])
    print(real["outputs"])
