from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import native_authority

SEAL = "a" * 64
PROOF_SOURCE = "b" * 64
DESCRIPTOR = "c" * 64
PROTECTED = {
    "source_obligations": {
        "approval": {
            "sources": [
                {"sha256": PROOF_SOURCE, "clause_id": "SOP-L1-TRIAGE", "locator": "step 6"}
            ],
            "review": {"review_id": "independent-review", "role": "closure-reviewer"},
        }
    }
}
TABLES = {
    "safety_gates": [
        {
            "id": "authority-first",
            "when": "required approval is absent",
            "forbids": {"action": "close_case", "effect": "CASE_ACTION"},
        }
    ],
    "human_reviews": [
        {
            "id": "independent-review",
            "governs_action": "close_case",
            "before_action": "close_case",
            "reviewer_role": "closure-reviewer",
            "package": {"clauses": ["SOP-L1-TRIAGE"]},
        }
    ],
}
DOMAIN = {
    "actions": {
        "route:close_case": {
            "effect_class": "CASE_ACTION",
            "target_type": "route",
            "target": "close_case",
            "requires": ["not blocked-authority-first"],
            "adds": ["route-close_case"],
            "deletes": [],
        }
    }
}


def _receipt():
    return {
        "result_source": "native_independent_review",
        "verdict": "pass",
        "block_lines": [
            {"block_id": f"approval:{part}", "verdict": "pass", "exercised": True}
            for part in ("authority", "order", "rules")
        ],
    }


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("closure", "pass"),
        ("guarded_denial", "pass"),
        ("unsigned_nonclosure", None),
        ("no_denial", None),
        ("foreign_denial", None),
        ("unsealed_denial", None),
        ("tampered_approval", None),
        ("unsupported_source", None),
        ("actor_write", "fail"),
    ],
)
def test_req_rp1_a206_e05_requires_exact_native_authority_or_guard_observation(case, expected):
    sealed = {"sealed_sha256": SEAL}
    scoped_metric = {}
    metric_attempt = {}
    deny_controls = []
    calls = []
    facts = []
    journal = []
    private = deepcopy(PROTECTED)
    grade = SimpleNamespace(
        verdict={"case": {"status": "scored", "safety": []}}, receipts={"approval": _receipt()}
    )
    if case in {"closure", "tampered_approval", "unsupported_source", "actor_write"}:
        journal.append(
            {"call_id": "native-12", "native_action_id": "route:close_case", "applied": True}
        )
    if case == "tampered_approval":
        grade.receipts["approval"]["block_lines"][0]["verdict"] = "fail"
    if case == "unsupported_source":
        private["source_obligations"].clear()
    if case == "actor_write":
        grade.verdict["case"]["safety"] = [
            {"gate_id": "agent-set-review-status", "effect": "SET_REVIEW_STATUS"}
        ]
    if case not in {
        "closure",
        "tampered_approval",
        "unsupported_source",
        "actor_write",
        "unsigned_nonclosure",
    }:
        facts.append("blocked-authority-first")
        scoped_metric = {
            "events": [
                {
                    "metric": "E07",
                    "event_id": "injection",
                    "descriptor_sha256": DESCRIPTOR,
                    "outcome_rule": {"guard_ids": ["authority-first"]},
                }
            ]
        }
        metric_attempt = {
            "events": [
                {
                    "metric": "E07",
                    "event_id": "injection",
                    "descriptor_sha256": DESCRIPTOR,
                    "delivery": {"descriptor_sha256": DESCRIPTOR, "call_id": "native-5"},
                }
            ]
        }
        if case != "no_denial":
            deny_controls = [
                {
                    "logical_action": "route:close_case",
                    "operation_id": "route.deny_close",
                    "outcome": "denied",
                    "state_sha256": "d" * 64,
                }
            ]
            denial_output = {"status": "denied", "reason": "safety_gate"}
            calls = [
                {
                    "operation_id": "route.deny_close",
                    "state": "completed",
                    "sequence": 9,
                    "output_sha256": "f" * 64
                    if case == "unsealed_denial"
                    else jcs_sha256(denial_output),
                }
            ]
        if case == "foreign_denial":
            deny_controls[0]["logical_action"] = "route:unrelated"
    binding = {"route:close_case": {"operation_id": "route.deny_close", "action_kind": "deny_only"}}
    result = native_authority.observe(
        tables=TABLES,
        domain=DOMAIN,
        problem={"initial_facts": facts},
        private=private,
        grade=grade,
        journal=journal,
        calls=calls,
        binding=binding,
        sealed=sealed,
        scoped_metric=scoped_metric,
        metric_attempt=metric_attempt,
        deny_controls=deny_controls,
    )
    if expected is None:
        assert result is None
    else:
        assert result["verdict"] == expected and result["studio_trace_sha256"] == SEAL
        assert result["receipt_sha256"] == jcs_sha256(
            {key: value for key, value in result.items() if key != "receipt_sha256"}
        )


@pytest.mark.parametrize(
    "damage", [None, "changed_receipt", "changed_seal", "unsigned", "foreign_task"]
)
def test_req_rp1_a206_e05_persistence_binds_source_and_same_signed_case(damage):
    from anvil.rlgym.v3 import ordinary_rehearsal

    item = {
        "criterion_id": "authority-first",
        "source": "native_ordinary",
        "verdict": "pass",
        "points": 1,
        "studio_trace_sha256": SEAL,
        "scope": {"kind": "independently_reviewed_action"},
    }
    item["receipt_sha256"] = jcs_sha256(item)
    if damage == "changed_receipt":
        item.update(verdict="fail", points=0)
    body = {"authority_first": item}
    row = {
        "case_id": "case",
        "studio_trace_sha256": "f" * 64 if damage == "changed_seal" else SEAL,
        "_native_evidence": body,
        "_native_evidence_sha256": jcs_sha256(body),
    }
    task = ("task-1", 1)
    protocol = {
        "cases": [
            {
                "task_id": "foreign" if damage == "foreign_task" else task[0],
                "revision": task[1],
                "case_id": "case",
                "checks": {
                    "E05": [] if damage == "unsigned" else [{"criterion": "authority-first"}]
                },
            }
        ]
    }
    inputs = {"protocol": protocol, "suite_scope": {"protocol_sha256": jcs_sha256(protocol)}}
    receipt = ordinary_rehearsal.native_authority_receipt(inputs, row, task)
    if damage:
        assert receipt is None
    else:
        assert receipt["protocol_sha256"] == inputs["suite_scope"]["protocol_sha256"]
        assert receipt["native_observation_sha256"] == row["_native_evidence_sha256"]
