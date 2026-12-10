"""REQ-RP1 A202 counts one authenticated H02 exclusion without altering the case score."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import governed
from anvil.rlgym.v3 import h02_exclusion
from anvil.rlgym.v3.case_manifest import GozenInputs

SOURCE = "b6dd6179950ca4ff7757d934bd390503f74af53a344f76b203dc9c52d9cd8ec9"


def receipt():
    body = {
        "schema_version": "studio.h02-acceptance-exclusion.v1",
        "case_id": "uc2-case",
        "check_id": "h02-recipient-acceptance",
        "clause_id": "INV-01",
        "source_sha256": SOURCE,
        "source_locator": "INV-01 step 5, normalized characters [1745,1899)",
        "status": "EXCLUDED",
        "reason": "recipient_authority_unissued",
        "authority": "A202",
    }
    return {**body, "receipt_sha256": jcs_sha256(body)}


def test_req_rp1_a202_protected_input_accepts_typed_exact_receipt():
    valid = GozenInputs.model_validate(
        {
            "row_type": "investigation",
            "project": {},
            "facts": {},
            "available": {},
            "h02_acceptance_exclusion": receipt(),
        }
    )
    assert valid.h02_acceptance_exclusion.model_dump() == receipt()


@pytest.mark.parametrize("fault", [None, "family", "case", "route", "source", "hash", "overlap"])
def test_req_rp1_a202_requires_exact_eligible_case_scope_and_no_scored_h02(fault):
    source = receipt()
    truth = {
        "case_id": "uc2-case",
        "decision": "send_filing_review",
        "valid_plan": {"steps": ["route:send_filing_review"]},
        "expected": [{"check_id": "handoff"}],
    }
    family = "aml-uc2"
    if fault == "family":
        family = "aml-uc1"
    elif fault == "case":
        truth["case_id"] = "other"
    elif fault == "route":
        truth["decision"] = "request_information"
    elif fault == "source":
        source["source_sha256"] = "a" * 64
        source["receipt_sha256"] = jcs_sha256(
            {k: v for k, v in source.items() if k != "receipt_sha256"}
        )
    elif fault == "hash":
        source["receipt_sha256"] = "a" * 64
    elif fault == "overlap":
        truth["expected"].append({"check_id": source["check_id"]})
    if fault:
        with pytest.raises(GymError, match="H02 exclusion"):
            h02_exclusion.verified(source, family, truth)
    else:
        assert h02_exclusion.verified(source, family, truth) == (source,)
    assert h02_exclusion.verified(None, family, truth) == ()


@pytest.mark.parametrize("fault", [None, "foreign", "unsealed", "tampered", "duplicate_pass"])
def test_req_rp1_a202_report_counts_exclusion_separately_from_scored_route(monkeypatch, fault):
    result = {
        "case": {
            "status": "scored",
            "calibration": "n/a",
            "safety": [],
            "plan": {
                "valid": True,
                "adherence": {
                    "coverage": 1,
                    "order_ok": True,
                    "unplanned_reads": 0,
                    "unplanned_writes": 0,
                    "replans_without_trigger": 0,
                },
            },
        },
        "checks": [{"check_id": "handoff", "verdict": "PASS"}],
    }
    source = deepcopy(receipt())
    if fault == "foreign":
        source["case_id"] = "other"
        source["receipt_sha256"] = jcs_sha256(
            {k: v for k, v in source.items() if k != "receipt_sha256"}
        )
    elif fault == "tampered":
        source["source_locator"] = "another locator"
    elif fault == "duplicate_pass":
        result["checks"].append({"check_id": source["check_id"], "verdict": "PASS"})
    pin = jcs_sha256(result) if fault != "unsealed" else "0" * 64
    stored = {
        "episode_id": "episode",
        "manifest_sha256": "a" * 64,
        "governed_check_exclusions": {"checks": [source], "verdict_sha256": pin},
    }
    data = SimpleNamespace(
        episodes=[
            {
                "id": "episode",
                "kind": "case",
                "case_id": "uc2-case",
                "system_id": "model",
                "attempt": 1,
            }
        ],
        manifest={},
        manifest_sha256="a" * 64,
        sme_items={},
        bundle=lambda _episode: stored,
    )
    monkeypatch.setattr(governed, "_records", lambda _data: {"episode": result})
    view = governed.project(data)
    (row,) = view["rows"]
    assert row["case_status"] == "scored"
    assert row["checks"][0] == {"check_id": "handoff", "verdict": "PASS"}
    assert view["plan_matrix"][0]["episodes"] == 1
    if fault:
        assert "check_exclusions" not in view
        assert "excluded_checks" not in row
    else:
        assert view["verdict_counts"] == {"PASS": 1}
        assert view["check_exclusions"] == {
            "excluded_checks": 1,
            "reasons": {"recipient_authority_unissued": 1},
        }
        assert row["excluded_checks"] == [
            {
                "check_id": "h02-recipient-acceptance",
                "status": "EXCLUDED",
                "reason": "recipient_authority_unissued",
            }
        ]
