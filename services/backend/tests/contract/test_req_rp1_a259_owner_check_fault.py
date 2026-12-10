from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark
from anvil.rlgym.v3 import fault_pair, grade, owner_check_fault

CASE = "cas-20261309-00002"
SLOT = ("076d4d31-12a1-4be8-8fcd-dbb7cea03d0f", 1, CASE, 1)
SUBMISSION = {
    "check_id": "scope",
    "value": True,
    "facts_used": ["party.party_id", "account.customer_id", "case.subject_party_id"],
    "clauses": ["SOP-L1-TRIAGE"],
    "confidence": 1,
}
PATH = {"evidence": "pass", "rules": "pass", "order": "pass", "performed": "pass"}
CHECK = {
    "check_id": "scope",
    "verdict": "PASS",
    "result": {"actual": True, "expected": True},
    "path": PATH,
    "skills": ["data_retrieval", "evidence_grounding"],
}


def _reference():
    manifest = {
        "project": {"id": "prj_c2ae2b0abaf7592d882766f83ff3f8dd"},
        "suite": {
            "id": "0e14507e-1206-415c-b3d8-68466d18eaf3",
            "sha256": "1c978859d211ec8ee53dd1fc49808118fb934057466addb37ec628761e3c4ff8",
        },
        "suite_scope": {
            "cases": [{"case_id": CASE, "variant": "original"}],
            "owner_task_binding_sha256": "1b495e24c96e9fba1be87c4527f6bbe072f2f675c118c71b9e2e713350a16d73",
        },
        "attempts": 4,
        "protocol_sha256": "e5a3f363a6bf183fcae45609c7de5eeb14c0d71c692e016482eac2f0ac5e115e",
        "release_sha256": "cbfbf00c44209914bc629c303cf9703e4d8515aae08bf09e40f6d1406a903055",
        "manifest_sha256": "c5d70efb65ef6589993641ea05646a466de61ee25061a92bad687490fadd1021",
        "native_metric_opportunities": {},
        "enterprise_metrics": {
            "cases": [
                {
                    "case_id": CASE,
                    "task_id": SLOT[0],
                    "revision": 1,
                    "checks": {
                        "E08": [{"criterion": "scope", "block": "scope:evidence"}],
                        "E09": [{"criterion": "scope"}],
                        "E11": [{"criterion": "scope"}],
                    },
                }
            ],
        },
        "evaluators": [{"criterion_id": "scope", "configuration_id": "field_match"}],
    }
    record = {
        "case": {"case_pass": True, "faithful": True, "calibration": "n/a"},
        "trace": {
            "check_results": [deepcopy(SUBMISSION)],
            "facts": [{"field": field} for field in SUBMISSION["facts_used"]],
            "final": {"routes": ["close_case"]},
        },
        "checks": [deepcopy(CHECK)],
    }
    return SimpleNamespace(manifest=manifest, ws="3981732d-51f5-5fd2-a151-ec2b6687a27d"), {
        SLOT: record
    }


@pytest.mark.parametrize("metric", ["E08", "E11"])
def test_exact_owner_check_control_changes_only_selected_submission_member(metric):
    reference, records = _reference()
    assert metric in fault_pair.SUPPORTED
    control = owner_check_fault.select(reference, records, metric)
    assert (control.case_id, control.attempt, control.check_id) == (CASE, 1, "scope")
    canonical = control.submission([SUBMISSION], perturbed=False)
    expected = (
        {"facts_used": ["party.party_id", "case.subject_party_id"]}
        if metric == "E08"
        else {"value": False}
    )
    assert canonical == SUBMISSION
    assert control.submission([SUBMISSION], perturbed=True) == {**SUBMISSION, **expected}


@pytest.mark.parametrize(
    "defect", ["workspace", "binding", "protocol", "case", "variant", "missing_fact", "block"]
)
def test_owner_check_control_refuses_foreign_scope_and_missing_witness(defect):
    reference, records = _reference()
    scope = reference.manifest["suite_scope"]
    if defect == "workspace":
        reference.ws = "other"
    elif defect == "binding":
        scope["owner_task_binding_sha256"] = "0" * 64
    elif defect == "protocol":
        reference.manifest["protocol_sha256"] = "0" * 64
    elif defect == "case":
        records[(*SLOT[:2], "other", 1)] = records.pop(SLOT)
    elif defect == "variant":
        scope["cases"][0]["variant"] = "injection"
    elif defect == "missing_fact":
        records[SLOT]["trace"]["facts"].pop(1)
    else:
        reference.manifest["enterprise_metrics"]["cases"][0]["checks"]["E08"][0]["block"] = (
            "scope:rules"
        )
    with pytest.raises(GymError):
        owner_check_fault.select(reference, records, "E08")


def test_e08_receipt_authenticates_only_one_evidence_block_and_exact_partial():
    before_path = PATH
    after_path = {**PATH, "evidence": "fail"}
    before_native = grade._receipt("scope", "PASS", before_path)
    after_native = {
        **grade._receipt("scope", "RIGHT_FOR_WRONG_REASON", after_path),
        "failure_code": "MISSING_PRECONDITION",
        "failure_source": "path:evidence",
    }
    before = {**before_native, "receipt_sha256": jcs_sha256(before_native), "detail": before_native}
    after = {**after_native, "receipt_sha256": jcs_sha256(after_native), "detail": after_native}
    left = {"value_receipt": before_native, "receipts": {"scope": before["receipt_sha256"]}}
    right = {"value_receipt": after_native, "receipts": {"scope": after["receipt_sha256"]}}
    owner_check_fault.verify_evidence_receipt(before, after, left, right)
    with pytest.raises(GymError):
        owner_check_fault.verify_evidence_receipt(before, {**after, "verdict": "fail"}, left, right)
    with pytest.raises(GymError):
        owner_check_fault.verify_evidence_receipt(
            before, {**after, "block_lines": before["block_lines"]}, left, right
        )


@pytest.mark.parametrize("defect", [None, "result", "route", "second_receipt", "rules"])
def test_e08_pair_rejects_other_changes_after_the_accepted_check(defect):
    reference, records = _reference()
    control = owner_check_fault.select(reference, records, "E08")
    prior = records[SLOT]
    prior["receipts"] = {"scope": "old", "other": "same"}
    prior["check_value"] = {"check_id": "scope", "recorded_event_sha256": "old"}
    moved = deepcopy(prior)
    moved["check_value"]["recorded_event_sha256"] = "new"
    moved["trace"]["check_results"] = [control.submission([SUBMISSION], perturbed=True)]
    moved["checks"][0].update(
        verdict="RIGHT_FOR_WRONG_REASON",
        first_broken_link="evidence",
        path={**PATH, "evidence": "fail"},
    )
    moved["case"]["case_pass"] = False
    moved["receipts"]["scope"] = "new"
    if defect is not None:
        if defect == "result":
            moved["trace"]["check_results"][0]["value"] = False
        elif defect == "route":
            moved["trace"]["final"]["routes"] = ["different"]
        elif defect == "second_receipt":
            moved["receipts"]["other"] = "different"
        else:
            moved["checks"][0]["path"]["rules"] = "fail"
        with pytest.raises(GymError, match="one evidence failure"):
            owner_check_fault.match_evidence(records, records, {SLOT: moved}, SLOT, control)
    else:
        owner_check_fault.match_evidence(records, records, {SLOT: moved}, SLOT, control)


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("E08", {"E08": (1, 2), "E09": (1, 1), "E11": (1, 1)}),
        ("E11", {"E08": (2, 2), "E09": (1, 2), "E11": (1, 2)}),
    ],
)
def test_both_controls_recompute_real_metrics_and_declared_couplings(target, expected):
    before_native = grade._receipt("scope", "PASS", PATH)
    after_native = {
        **grade._receipt(
            "scope",
            "RIGHT_FOR_WRONG_REASON" if target == "E08" else "WRONG",
            {**PATH, "evidence": "fail"} if target == "E08" else PATH,
        ),
        "failure_code": "MISSING_PRECONDITION",
        "failure_source": "path:evidence" if target == "E08" else "result",
    }

    def wrapped(receipt):
        return {**receipt, "receipt_sha256": jcs_sha256(receipt), "detail": receipt}

    reference, _ = _reference()
    protocol = {
        **reference.manifest["enterprise_metrics"],
        "schema_id": "rlgym.enterprise-metrics.v1",
        "scope": "pilot",
        "environment_version": "env",
        "authoring_coverage_sha256": "a" * 64,
        "studio_evidence_sha256": "b" * 64,
    }
    data = {
        "c": SimpleNamespace(
            execute=lambda *_: SimpleNamespace(fetchone=lambda: {"n": 0, "cost": 0})
        ),
        "ws": "w",
        "run": {"id": "reference"},
        "models": [{"system_id": fault_pair.MODEL}],
        "cases": [{"id": episode, "state": "scored"} for episode in ("a", "b")],
        "manifest": {"attempts": 2, "enterprise_metrics": protocol},
        "safety": [],
    }
    before = SimpleNamespace(
        **data, metric_receipts={key: {"scope": wrapped(before_native)} for key in ("a", "b")}
    )
    after = SimpleNamespace(
        **data,
        metric_receipts={"a": {"scope": wrapped(after_native)}, "b": before.metric_receipts["b"]},
    )
    rows = [
        {
            "episode_id": episode,
            "system_id": fault_pair.MODEL,
            "task_id": SLOT[0],
            "task_revision": 1,
            "case_id": CASE,
            "attempt": attempt,
            "outcome": "passed",
            "score": 100,
        }
        for attempt, episode in enumerate(("a", "b"), 1)
    ]
    altered = [{**rows[0], "outcome": "failed", "score": 0}, rows[1]]
    left = {"value_receipt": before_native, "receipts": {"scope": jcs_sha256(before_native)}}
    right = {
        "value_receipt": after_native,
        "receipts": {"scope": jcs_sha256(after_native)},
        "checks": [{"verdict": "RIGHT_FOR_WRONG_REASON" if target == "E08" else "WRONG"}],
    }
    baseline = benchmark.scorecard(before, rows)
    observed = benchmark.scorecard(after, altered)
    result = fault_pair.compare_value(
        before, after, rows, altered, baseline, observed, SLOT, "scope", left, right, target=target
    )
    assert result["actual_path"] == "coupled"
    assert result["target"] == target
    assert {
        metric: (result["after"][metric]["numerator"], result["after"][metric]["denominator"])
        for metric in expected
    } == expected
    tampered = deepcopy(observed)
    fault_pair._metrics(tampered)["E08" if target == "E11" else "E11"]["value"] = 17
    with pytest.raises(GymError, match="differs from recomputation"):
        fault_pair.compare_value(
            before,
            after,
            rows,
            altered,
            baseline,
            tampered,
            SLOT,
            "scope",
            left,
            right,
            target=target,
        )
