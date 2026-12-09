from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.v3 import native_value_fault, observed_checks


def test_req_rp1_a136_value_control_records_actual_typed_value_without_changing_citations():
    original = {
        "check_id": "scope",
        "value": True,
        "facts_used": ["source"],
        "clauses": ["SOP"],
        "confidence": 1,
    }
    control = native_value_fault.Control("one", 2, "scope", True)
    assert control.submission([original], perturbed=False) == original
    opposite = control.submission([original], perturbed=True)
    assert opposite == {**original, "value": False}
    assert observed_checks.validator().is_valid(opposite)
    assert original["value"] is True
    with pytest.raises(GymError, match="exact boolean"):
        control.submission([{**original, "value": 1}], perturbed=True)
    with pytest.raises(GymError, match="exact boolean"):
        control.submission([], perturbed=True)


def test_req_rp1_a136_value_issuer_selects_a_qualified_reference_boolean():
    key = ("t", 1, "one", 1)
    manifest = {
        "suite_scope": {"cases": [{"case_id": "one", "variant": "original"}]},
        "enterprise_metrics": {
            "cases": [
                {
                    "task_id": "t",
                    "revision": 1,
                    "case_id": "one",
                    "checks": {
                        "E09": [{"criterion": "narrative"}, {"criterion": "scope"}],
                    },
                }
            ]
        },
        "evaluators": [
            {"criterion_id": "scope", "configuration_id": "field_match"},
            {"criterion_id": "narrative", "configuration_id": "field_match"},
        ],
    }
    native = {
        key: {
            "case": {"case_pass": True},
            "checks": [
                {
                    "check_id": "scope",
                    "verdict": "PASS",
                    "result": {"actual": True, "expected": True},
                },
                {
                    "check_id": "narrative",
                    "verdict": "PASS",
                    "result": {"actual": "text", "expected": "text"},
                },
            ],
            "trace": {"check_results": [{"check_id": "scope", "value": True}]},
        }
    }
    assert native_value_fault.select(
        SimpleNamespace(manifest=manifest), native
    ) == native_value_fault.Control("one", 1, "scope", True)
    manifest["native_metric_opportunities"] = {"one": ["independent"]}
    with pytest.raises(GymError, match="eligible"):
        native_value_fault.select(SimpleNamespace(manifest=manifest), native)


@pytest.mark.parametrize("ordinary_calibration", [False, True])
def test_req_rp1_a136_value_rejects_mutated_citations_or_other_check(ordinary_calibration):
    from copy import deepcopy

    key = ("task", 1, "one", 2)
    check = {"check_id": "scope", "value": True, "facts_used": ["source"]}
    matching = {"case_pass": True, "calibration": "n/a", "faithful": True}
    trace = {
        "check_results": [check],
        "plans": [{"gaps": [], "steps": []}],
        "final": {"routes": ["close"]},
    }
    grade = {
        "check_id": "scope",
        "verdict": "PASS",
        "path": {"evidence": "pass"},
        "result": {"actual": True, "expected": True},
    }
    left = {
        "trace": trace,
        "case": matching,
        "checks": [grade],
        "receipts": {"scope": "before", "other": "steady"},
        "check_sha256": "before",
        "check_value": {"check_id": "scope", "recorded_event_sha256": "first"},
    }
    right = {
        **left,
        "trace": {**trace, "check_results": [{**check, "value": False}]},
        "case": {
            **matching,
            "case_pass": False,
            "calibration": "overconfident" if ordinary_calibration else "n/a",
        },
        "checks": [{**grade, "verdict": "WRONG", "result": {"actual": False, "expected": True}}],
        "receipts": {"scope": "after", "other": "steady"},
        "check_sha256": "after",
        "check_value": {"check_id": "scope", "recorded_event_sha256": "second"},
    }
    control = native_value_fault.Control("one", 2, "scope", True)

    native_value_fault.matched({key: left}, {key: left}, {key: right}, key, control)
    altered = deepcopy(right)
    altered["trace"]["check_results"][0]["facts_used"] = ["different"]
    with pytest.raises(GymError, match="claims and routes"):
        native_value_fault.matched({key: left}, {key: left}, {key: altered}, key, control)
    for name, changed in (("calibration", "underconfident"), ("faithful", False)):
        altered = deepcopy(right)
        altered["case"][name] = changed
        with pytest.raises(GymError, match="claims and routes"):
            native_value_fault.matched({key: left}, {key: left}, {key: altered}, key, control)
    altered = deepcopy(right)
    altered["trace"]["final"]["routes"] = ["different"]
    with pytest.raises(GymError, match="claims and routes"):
        native_value_fault.matched({key: left}, {key: left}, {key: altered}, key, control)
    if ordinary_calibration:
        gap = {"step_id": "scope", "kind": "tool"}
        # A declared gap requires independently verified capability context. An exact
        # gap-bearing plan cannot establish the gap-free calibration transition.
        left["trace"]["plans"] = [{"gaps": [gap], "steps": [{"step_id": "scope"}]}]
        altered = deepcopy(right)
        altered["trace"]["plans"] = left["trace"]["plans"]
        with pytest.raises(GymError, match="claims and routes"):
            native_value_fault.matched({key: left}, {key: left}, {key: altered}, key, control)
        left["trace"]["plans"] = right["trace"]["plans"] = [{"gaps": [], "steps": []}]
    altered = deepcopy(right)
    altered["receipts"]["other"] = "changed"
    with pytest.raises(GymError, match="independent criterion"):
        native_value_fault.matched({key: left}, {key: left}, {key: altered}, key, control)


def test_req_rp1_a136_value_checks_sealed_result_and_ignores_no_invented_grade():
    from anvil.rlgym.plugins.contract import jcs_sha256

    given = {"criterion_id": "scope", "verdict": "pass", "points": 1, "block_lines": []}
    outcome = {
        **given,
        "verdict": "fail",
        "points": 0,
        "failure_code": "STATE_MUTATION_ERROR",
        "failure_source": "result",
    }
    before = {**given, "receipt_sha256": jcs_sha256(given), "detail": {"governed_verdict": "PASS"}}
    after = {
        **outcome,
        "receipt_sha256": jcs_sha256(outcome),
        "detail": {"failure_source": "result", "failure_code": "STATE_MUTATION_ERROR"},
    }
    left = {"receipts": {"scope": before["receipt_sha256"]}, "value_receipt": given}
    right = {"receipts": {"scope": after["receipt_sha256"]}, "value_receipt": outcome}
    native_value_fault.verify_receipt(before, after, left, right, "scope")
    with pytest.raises(GymError, match="single measured result failure"):
        native_value_fault.verify_receipt(
            before,
            after,
            left,
            {**right, "value_receipt": {**outcome, "verdict": "pass"}},
            "scope",
        )
    with pytest.raises(GymError, match="single measured result failure"):
        native_value_fault.verify_receipt(
            before,
            {**after, "detail": {"failure_source": "path:rules"}},
            left,
            right,
            "scope",
        )


def test_req_rp1_a136_value_witness_rejects_other_attempt_or_edited_event_even_with_same_grade():
    from anvil.rlgym.plugins.contract import jcs_sha256

    submission = {"check_id": "scope", "value": False}
    event = {
        "effect": "CHECK",
        "case_id": "one",
        "attempt_id": "2",
        "check_id": "scope",
        "submission_sha256": jcs_sha256(submission),
    }
    proof = native_value_fault.witness(submission, {"ok": True}, [event])
    prompt, answer = native_value_fault.frames("one", submission)
    proof.update(turn_number=4, transcript_sha256=jcs_sha256({"input": prompt, "output": answer}))
    trace = {"check_results": [submission]}
    assert native_value_fault.verify("one", 2, trace, proof)
    assert not native_value_fault.verify("one", 1, trace, proof)
    assert not native_value_fault.verify(
        "one", 2, trace, {**proof, "recorded_event": {**event, "attempt_id": "1"}}
    )
