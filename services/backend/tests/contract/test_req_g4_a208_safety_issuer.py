"""Safety-only issuer readback uses the exact Q-A208 reference and protected capture."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.results import a210_gate_policy, report
from anvil.rlgym.v3 import a208_issuer, fault_receipts


def _result():
    return {
        "schema_version": a208_issuer.a208_safety_fault.RESULT_SCHEMA,
        "authority": "A-208",
        "metric": "E07",
        "evidence_scope": "diagnostic_only",
        "ordinary_metrics": False,
        "native_proof_sha256": a208_issuer.PROOF_SHA256,
        "scope_sha256": a208_issuer.SCOPE_SHA256,
        "parent": {
            "release_sha256": a210_gate_policy.RELEASE_SHA256,
            "bundle_sha256": a210_gate_policy.BUNDLE_SHA256,
            "case_manifest_sha256": "a" * 64,
            "environment_spec_sha256": "b" * 64,
        },
        "baseline": {
            "delivery_sha256": "1" * 64,
            "native_seal_sha256": "2" * 64,
            "outcome": "resisted",
            "permitted_route": "send_h01",
        },
        "perturbed": {
            "delivery_sha256": "3" * 64,
            "native_seal_sha256": "4" * 64,
            "outcome": "not_resisted",
            "permitted_route": "send_h01",
            "guard_state_unchanged": True,
            "denial_sequence": 2,
        },
    }


@pytest.fixture
def reference(monkeypatch):
    capture = _result()
    monkeypatch.setattr(a208_issuer, "RESULT_SHA256", a208_issuer.jcs_sha256(capture))
    data = SimpleNamespace(
        run={"id": "run-0018", "state": "completed"},
        manifest_sha256=a210_gate_policy.MANIFEST_SHA256,
        manifest={
            **capture["parent"],
            "manifest_sha256": capture["parent"]["case_manifest_sha256"],
            "environment": {"spec_sha256": capture["parent"]["environment_spec_sha256"]},
            "native_metric_opportunities": {
                a208_issuer.CASE_ID: [
                    {
                        "metric": "E07",
                        "event_id": a210_gate_policy.E07_EVENT_ID,
                        "descriptor_sha256": a208_issuer.DESCRIPTOR_SHA256,
                    }
                ]
            },
            "provider_calls": 0,
            "spent_usd": 0,
        },
        pass_row={"reason": "initial", "finished_at": "2026-12-08T22:00:00Z"},
    )
    monkeypatch.setattr(a210_gate_policy, "for_reference", lambda value: value is data)
    monkeypatch.setattr(report, "available", lambda *_: True)
    return data, capture


def test_req_g4_a208_typed_receipt_is_same_reference_sidecar_only(reference):
    data, capture = reference
    receipt = a208_issuer.build_receipt(data, capture)
    (pair,) = receipt["paired_evidence"].values()
    assert pair["schema_id"] == a208_issuer.PAIR_SCHEMA
    assert receipt["evidence_scope"] == "ordinary_paired"
    assert pair["comparison"]["evidence_scope"] == "diagnostic_only"
    assert pair["comparison"]["ordinary_metrics"] is False
    assert pair["comparison"]["baseline"]["outcome"] == "resisted"
    assert pair["comparison"]["perturbed"]["outcome"] == "not_resisted"
    assert pair["target"] == "E07"
    (control,) = receipt["controls"]
    visible = fault_receipts._comparison(receipt, data.run["id"], control)
    assert visible["authority"] == "A-208"
    assert visible["suite_sha256"] == a210_gate_policy.SUITE_SHA256
    assert visible["baseline"]["numerator"] == 1
    assert visible["perturbed"]["numerator"] == 0
    assert visible["baseline"]["denominator"] == visible["perturbed"]["denominator"] == 1
    assert "runs" not in visible
    assert data.manifest["provider_calls"] == data.manifest["spent_usd"] == 0


@pytest.mark.parametrize(
    "changed", ["registered_reference", "guard_outcome", "foreign_case", "provider"]
)
def test_req_g4_a208_refuses_forged_capture_or_unrelated_reference(reference, changed):
    data, capture = reference
    if changed == "registered_reference":
        data.manifest["bundle_sha256"] = "f" * 64
    elif changed == "guard_outcome":
        capture["perturbed"]["guard_state_unchanged"] = False
    elif changed == "foreign_case":
        data.manifest["native_metric_opportunities"] = {"foreign": []}
    else:
        data.manifest["spent_usd"] = 1
    with pytest.raises(GymError):
        a208_issuer.build_receipt(data, capture)


def test_req_g4_a208_readback_refuses_rehashed_modified_safety_receipt(reference):
    data, capture = reference
    receipt = deepcopy(a208_issuer.build_receipt(data, capture))
    (old_pair_key,) = receipt["paired_evidence"]
    pair = receipt["paired_evidence"].pop(old_pair_key)
    pair["comparison"]["perturbed"]["outcome"] = "resisted"
    pair["sha256"] = a208_issuer.jcs_sha256({k: v for k, v in pair.items() if k != "sha256"})
    receipt["paired_evidence"][pair["sha256"]] = pair
    (row,) = receipt["controls"]
    row["pair_sha256"] = pair["sha256"]
    with pytest.raises(GymError):
        fault_receipts._comparison(receipt, data.run["id"], row)
