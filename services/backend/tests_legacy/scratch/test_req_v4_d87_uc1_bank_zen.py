"""Provider-free check using the canonical bank reader and the pinned ZEN container."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.encoders import jsonable_encoder
from jsonschema import Draft202012Validator

from anvil.rlgym.catalog import dataset_proof, rule_bank, rule_studio, rule_studio_zen
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content


def test_req_v4_d87_uc1_bank_case_and_examples_use_the_same_offline_decision(monkeypatch):
    port_text = os.environ.get("D87_SCRATCH_PG_PORT")
    if not port_text:
        pytest.skip("Run explicitly with a disposable adi-d87-scratch PostgreSQL container.")
    port = int(port_text)
    published_port = subprocess.check_output(
        ["docker", "port", "adi-d87-scratch", "5432/tcp"], text=True,
    ).strip()
    assert published_port == f"127.0.0.1:{port}" and port >= 49152

    # Use Studio's source readers in this test only. The Gym's product adapter
    # receives the same case projection via the existing registry API.
    from test_req_v4_rule_bank import decision
    from utility.environment_studio.compiler import builtin_catalog
    from utility.environment_studio.v4_build import compile_tools
    from utility.synthetic_bank import database, reads, schema, seed
    from utility.templates.v4_fit import fit_data, model_ref

    release = json.loads(Path(os.environ["D87_RELEASE_FIXTURE"]).read_text())
    template, = [row["compiled"]["template"] for row in release
                 if row["compiled"]["template"]["template"]["key"] == "aml-uc1"]
    template_schema = json.loads(Path(os.environ["D87_TEMPLATE_SCHEMA"]).read_text())
    Draft202012Validator(template_schema).validate(template)
    kind, = [row["name"] for row in template["case_kinds"]]
    ref = model_ref(template)
    assert ref == schema.MODEL_REF
    scope = fit_data(ref)["case_types"][kind]
    monkeypatch.setattr(database, "BUILD_PORT", port)
    studio_url = f"postgresql://postgres@127.0.0.1:{port}/{database.STUDIO_DATABASE}"
    database.initialize(studio_url, seed.SEED, seed.generate())

    case_id = "SYN-CASE-00000"
    with database.reader(studio_url) as bank:
        assert reads.suite_cases(bank, scope, after="", limit=1, revision=0, case_id=case_id)
        records = reads.case_records(bank, case_id)
        assert records["case"][0]["subject_party_id"] == records["alert"][0]["party_id"]
        payload = jsonable_encoder({"records": records, "profile": reads.case_profile(bank, records)})

    catalog = builtin_catalog(ref)
    environment = SimpleNamespace(
        model_ref=ref, key="d87-scratch", catalog_version=catalog["version"],
        operations=[tool for tool in catalog["tools"]
                    if tool.get("kind") == "read" and tool.get("entity") in {"case", "alert"}],
    )
    spec = compile_tools(environment, None).document
    shape = rule_bank.fact_shape(ref, spec)
    assert spec["input"]["record_type"] == "case"
    expected = {"accept": True}
    jdm = decision(expression="subject_party_id == alert[0].party_id")
    cases = [
        {"name": name, "input": {
            "subject_party_id": "made-up-subject", "case": {"subject_party_id": "made-up-subject"},
            "alert": [{"party_id": "made-up-subject" if matches else "made-up-other"}] if present else [],
        }, "expected": {"accept": matches}}
        for name, matches, present in [("same party", True, True), ("different party", False, True),
                                       ("no record", False, False)]
    ]
    assert rule_studio.binding_gap({"jdm": jdm, "examples": cases}, shape) is None
    fields, gaps = rule_bank.bindings(jdm, shape)
    assert not gaps
    manifest = rule_studio_zen.engine()
    engine = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "rlgym-local/verifier-gorules-zen:1.0.0"],
        text=True,
    ).strip()
    assert manifest["image"] == engine
    assert rule_studio_zen.check_vectors(manifest, jdm, cases)["passed"]

    block, _ = content.dataset_reset({"id": "scratch", "version": 1, "spec_sha256": jcs_sha256(spec)},
                                     spec, payload, case_id, 1, 0)
    case = block["case"]["body"]
    facts = dataset_proof._facts(dataset_proof._ordered(case["collections"], spec), case["subject"])
    answers, failed = dataset_proof._evaluate(
        ({"decision_sha256": jcs_sha256(jdm)}, jdm, manifest, fields, shape), {case_id: facts},
    )
    assert not failed
    assert answers[case_id]["answer"] == expected
    assert any(trace["row"] == 1 for trace in answers[case_id]["trace"])
    print(f"{kind}, {case_id}, offline ZEN row 1, {expected}")
