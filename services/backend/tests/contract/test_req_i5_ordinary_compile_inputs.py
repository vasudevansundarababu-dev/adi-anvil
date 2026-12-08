from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import case_manifest


def test_req_i5_grader_only_compile_inputs_match_case_truth_and_bundle(monkeypatch):
    bundle = "a" * 64
    truth = "b" * 64
    payload = {
        "schema_version": "studio.case-compile-inputs.v1",
        "bundle_sha256": bundle,
        "case_id": "case-1",
        "case_truth_sha256": truth,
        "compile_inputs": {
            "row_type": "type-1",
            "project": {},
            "facts": {"protected": 2},
            "available": {"visible": False},
            "deferred": {},
            "missing_policy_facts": ["family.rule"],
            "policy_facts": {},
        },
    }
    case = SimpleNamespace(
        case_id="case-1",
        truth_digest=truth,
        application_type="type-1",
        compile_inputs_digest=jcs_sha256(payload),
    )
    source = SimpleNamespace(bundle_sha256=bundle, cases=[case])
    calls = []

    def read(kind, digest):
        assert kind == "case-truth" and digest == case.compile_inputs_digest
        calls.append(digest)
        return payload

    monkeypatch.setattr(case_manifest.integrations, "studio_release_case_artifact", read)
    assert case_manifest.compiled_case_inputs(source) == {
        "case-1": {"sha256": case.compile_inputs_digest, "document": payload}
    }
    assert calls == [case.compile_inputs_digest]
    payload["case_id"] = "other"
    case.compile_inputs_digest = jcs_sha256(payload)
    with pytest.raises(GymError, match="do not match the exact release case"):
        case_manifest.compiled_case_inputs(source)
    payload["case_id"] = "case-1"
    with pytest.raises(GymError, match="do not match the exact release case"):
        case_manifest.compiled_case_inputs(source)
    case.compile_inputs_digest = None
    assert case_manifest.compiled_case_inputs(source) == {}
