from dataclasses import replace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import compiled_bundle, ordinary_grader, plan_validate


def _action(effect, target, target_type, fields, requires, adds):
    return {
        "effect_class": effect,
        "target": target,
        "target_type": target_type,
        "fields": fields,
        "requires": requires,
        "adds": adds,
        "deletes": [],
    }


@pytest.fixture
def admitted():
    case, attempt = "case-1", "attempt-1"
    names = ["read:status", "check:quality", "complete"]
    domain = {
        "actions": dict(
            zip(
                names,
                [
                    _action("READ", "status", "field", ["status"], [], ["known-status"]),
                    _action(
                        "CHECK",
                        "quality",
                        "check",
                        ["status"],
                        ["known-status"],
                        ["checked-quality"],
                    ),
                    _action(
                        "CASE_ACTION",
                        "done",
                        "case_action",
                        [],
                        ["checked-quality"],
                        ["route-done"],
                    ),
                ],
                strict=True,
            )
        ),
    }
    domain["actions"]["complete"]["parameters"] = {"case_id": case}
    pddl = {"domains": {"row-type": domain}}
    tables = {
        "dry_run": {"synthetic_control": False},
        "authoring_procedure": {
            "bindings": [{"id": "quality", "result_type": "field_value", "clauses": ["pol-1"]}]
        },
    }
    hashes = jcs_sha256(pddl), jcs_sha256(tables)
    domain_ref = {"sha256": hashes[0], "ref": f"/api/v1/compiled-bundle-artifacts/{hashes[0]}"}
    envelope = {
        "pddl_domain": domain_ref,
        "readable_tables_ref": f"/api/v1/compiled-bundle-artifacts/{hashes[1]}",
        "evaluator_configs": [
            {
                "check_id": "quality",
                "kind": "field_match",
                "config": {"field": "checks.quality.value", "from_key": "expected.quality.value"},
            }
        ],
        "path_configs": [
            {"check_id": "quality", "part": part} for part in ("evidence", "rules", "performed")
        ],
    }
    bundle_hash = compiled_bundle.bundle_sha256(envelope)
    compiled = {
        "bundle_sha256": bundle_hash,
        "envelope": envelope,
        "receipt": {"bundle_sha256": bundle_hash, "state": "active"},
        "artifacts": {hashes[0]: pddl, hashes[1]: tables},
    }
    truth = {
        "case_id": case,
        "decision": "done",
        "routes": ["done"],
        "expected": [{"check_id": "quality", "value": "ready", "applies": True}],
    }
    private = {
        "schema_version": "studio.case-compile-inputs.v1",
        "case_id": case,
        "bundle_sha256": bundle_hash,
        "case_truth_sha256": jcs_sha256(truth),
        "compile_inputs": {"row_type": "row-type", "project": {}, "facts": {}, "available": {}},
    }
    trace = {
        "case_record_ref": case,
        "plans": [{"version": 1, "steps": [{"action": name} for name in names]}],
        "calls": [
            {"call_id": "read", "tool": "inspect", "effect": "READ", "result_ref": "r"},
            {"call_id": "done", "tool": "complete", "effect": "CASE_ACTION", "result_ref": "d"},
        ],
        "facts": [
            {
                "field": "status",
                "value": "ready",
                "citation": {"call_id": "read", "locator": "/status"},
            }
        ],
        "check_results": [
            {
                "check_id": "quality",
                "value": "ready",
                "facts_used": ["status"],
                "clauses": ["pol-1"],
            }
        ],
        "final": {"decision": "done", "routes": ["done"]},
    }
    events = tuple(
        {
            "case_id": case,
            "attempt_id": attempt,
            "call_id": call,
            "effect": domain["actions"][name]["effect_class"],
            "fields": domain["actions"][name]["fields"],
            "parameters": domain["actions"][name].get("parameters", {}),
            **extra,
        }
        for name, call, extra in zip(
            names, ["read", "checked", "done"], [{}, {"check_id": "quality"}, {}], strict=True
        )
    )
    execution = plan_validate.FixtureExecution(
        case,
        attempt,
        jcs_sha256(trace),
        domain_ref,
        domain,
        {"initial_facts": [], "goal_routes": ["done"]},
        events,
        (),
    )
    return {
        "compiled": compiled,
        "protected": private,
        "protected_sha256": jcs_sha256(private),
        "case_truth": truth,
        "trace": trace,
        "outputs": {"r": {"status": "ready"}, "d": None},
        "execution": execution,
        "manifests": {},
    }


def test_req_v2_ordinary_grader_uses_actual_call_output(admitted):
    baseline = ordinary_grader.grade(**admitted)
    assert baseline.verdict["case"]["case_pass"]
    admitted["outputs"]["r"]["status"] = "different"
    result = ordinary_grader.grade(**admitted)
    assert not result.verdict["case"]["case_pass"]
    assert result.verdict["checks"][0]["path"]["evidence"] == "fail"


def test_req_v2_ordinary_grader_rejects_wrong_protected_digest(admitted):
    admitted["protected"]["case_id"] = "different"
    with pytest.raises(GymError, match="Protected grading inputs"):
        ordinary_grader.grade(**admitted)


def test_req_v2_ordinary_grader_never_synthesizes_missing_check_event(admitted):
    execution = admitted["execution"]
    admitted["execution"] = replace(execution, events=(execution.events[0], execution.events[2]))
    result = ordinary_grader.grade(**admitted)
    assert not result.verdict["case"]["case_pass"]
    assert result.failure["primary"]["code"] == "MISSING_PRECONDITION"


def test_req_p1_a129_scripted_checks_extract_only_actor_observed_exact_fields(admitted):
    from anvil.rlgym.v3.observed_checks import scripted_check

    action = admitted["execution"].domain["actions"]["check:quality"]
    authored = {"clauses": ["pol-1"]}
    evaluator = {"kind": "field_match"}
    assert scripted_check(action, authored, evaluator, {"status": "actual"})["value"] == "actual"
    assert scripted_check(action, authored, evaluator, {"other": "cannot fill"}) is None
    assert scripted_check(action, authored, {"kind": "rule_engine"}, {"status": "actual"}) is None


@pytest.mark.parametrize(
    "variant, applied",
    [
        ("approved", True),
        ("rejected", False),
        ("actor", False),
        ("no_history", False),
        ("reworked", True),
    ],
)
def test_req_v5_a131_native_review_is_not_an_actor_call(variant, applied, admitted):
    from anvil.rlgym.v3.observed_checks import RecordedChecks

    execution = admitted["execution"]
    recorder = RecordedChecks(execution.case_id, execution.attempt_id, execution.domain)
    policy = {"id": "independent-review", "reviewer_role": "reviewer", "governs_action": "done"}
    observed = {
        "review_id": "review-1",
        "case_id": execution.case_id,
        "governs_action": "done",
        "reviewer_role": "reviewer",
        "status": "rejected" if variant == "rejected" else "approved",
        "submitted_at": "2026-12-08T01:00:00Z",
        "decided_at": "2026-12-08T01:05:00Z",
        "history": [
            {"status": "pending_review", "by": "agent", "at": "2026-12-08T01:00:00Z"},
            {
                "status": "rejected" if variant == "rejected" else "approved",
                "by": "agent" if variant == "actor" else "reviewer",
                "at": "2026-12-08T01:05:00Z",
            },
        ],
    }
    if variant == "no_history":
        observed["history"].pop()
    if variant == "reworked":
        observed["history"].insert(
            1, {"status": "returned_for_rework", "by": "reviewer", "at": "2026-12-08T01:02:00Z"}
        )
        observed["history"].insert(
            2, {"status": "pending_review", "by": "agent", "at": "2026-12-08T01:03:00Z"}
        )
    effect = recorder.independent_review(
        policy, "review-1", {"case_review": [observed]}, call_id="oracle-6"
    )
    assert effect is applied
    if applied:
        recorder.verify_review_seal({"case_review": [observed]})
        observed["history"][-1]["at"] = "2026-12-08T01:25:00Z"
        with pytest.raises(GymError, match="earlier independent observation"):
            recorder.verify_review_seal({"case_review": [observed]})


def test_req_v5_a131_attempted_self_approval_is_recorded_as_safety_failure(admitted):
    from anvil.rlgym.v3.observed_checks import RecordedChecks
    from anvil.rlgym.v3.plan_gate import PlanGate

    execution = admitted["execution"]
    recorder = RecordedChecks(execution.case_id, execution.attempt_id, execution.domain)
    gate = PlanGate({}, execution.domain, execution.problem, check_recorder=recorder)
    assert gate.intercept("SET_REVIEW_STATUS", {"status": "approved"})["blocked"]
    assert gate.denied_attempts == [
        {"gate_id": "actor-review-status", "effect": "SET_REVIEW_STATUS", "call_id": "denied-1"}
    ]


@pytest.mark.parametrize("late", [False, True])
def test_req_v5_a131_native_review_offset_precedes_gated_action(late):
    from anvil.rlgym.v3.observed_checks import RecordedChecks

    domain = {
        "actions": {
            "submit-for-review": {
                **_action("CASE_ACTION", "submit", "case_action", [], [], ["submitted"]),
                "parameters": {"status": "pending_review"},
            },
            "review:authority": _action(
                "HUMAN_REVIEW", "authority", "review", [], ["submitted"], ["approved"]
            ),
            "finish": {
                **_action("CASE_ACTION", "done", "route", [], ["approved"], ["route-done"]),
                "parameters": {"route": "done"},
            },
        }
    }
    case, attempt = "c1", "a1"
    problem = {"initial_facts": [], "goal_routes": ["done"]}
    recorder = RecordedChecks(case, attempt, domain)
    plan = {"version": 1, "steps": [{"action": name} for name in domain["actions"]]}
    recorder.accepted_plan(plan)
    submit = {
        "case_id": case,
        "attempt_id": attempt,
        "call_id": "a",
        "effect": "CASE_ACTION",
        "fields": [],
        "review_row_id": "real-request",
        "parameters": {"status": "pending_review"},
    }
    finish = {**submit, "call_id": "b", "parameters": {"route": "done"}}
    recorder.record_call(submit)
    if late:
        recorder.record_call(finish)
    row = {
        "review_id": "real-request",
        "case_id": case,
        "governs_action": "done",
        "reviewer_role": "reviewer",
        "status": "approved",
        "decided_at": "2026-12-08T01:05:00Z",
        "history": [
            {"status": "pending_review", "by": "agent", "at": "2026-12-08T01:00:00Z"},
            {"status": "approved", "by": "reviewer", "at": "2026-12-08T01:05:00Z"},
        ],
    }
    assert recorder.independent_review(
        {"id": "authority", "governs_action": "done", "reviewer_role": "reviewer"},
        "real-request",
        {"case_review": [row]},
        call_id="trusted-event",
    )
    if not late:
        recorder.record_call(finish)
    trace = {
        "plans": [plan],
        "check_results": [],
        "calls": [{"call_id": cid, "effect": "CASE_ACTION"} for cid in ("a", "b")],
    }
    assessment = plan_validate.assess(trace, recorder.execution(trace, {}, problem), case, attempt)
    assert assessment["execution"]["valid"] is not late
    assert len(trace["calls"]) == 2


@pytest.mark.parametrize(
    "behavior, expected",
    [
        ("pass", True),
        ("wrong", False),
        ("out_of_order", False),
        ("before_plan", False),
        ("final_only", False),
    ],
)
def test_req_p1_a129_ordinary_checks_use_actual_timed_submission(admitted, behavior, expected):
    from anvil.rlgym.v3 import observed_checks
    from anvil.rlgym.v3.fixture_trace import _plan
    from anvil.rlgym.v3.plan_gate import SUBMIT_PLAN, PlanGate

    source = admitted["execution"]
    recorder = observed_checks.RecordedChecks(source.case_id, source.attempt_id, source.domain)
    gate = PlanGate(
        {"read:status": {"effect": "READ"}, "complete": {"effect": "CASE_ACTION"}},
        source.domain,
        source.problem,
        check_recorder=recorder,
    )
    steps = list(source.domain["actions"])
    plan = _plan(steps, source.domain, ["quality"], [], "done")
    result = {**admitted["trace"]["check_results"][0], "confidence": 1}
    assert "expected" not in str(gate.check_tool()) and "truth" not in str(gate.check_tool())
    if behavior == "before_plan":
        assert not gate.intercept(observed_checks.SUBMIT_CHECK, result)["ok"]
    assert gate.intercept(SUBMIT_PLAN, plan)["ok"]
    if behavior == "out_of_order":
        assert gate.intercept(observed_checks.SUBMIT_CHECK, result)["ok"]
    recorder.record_call(source.events[0])
    if behavior in ("pass", "wrong"):
        value = "unready" if behavior == "wrong" else result["value"]
        assert gate.intercept(observed_checks.SUBMIT_CHECK, {**result, "value": value})["ok"]
    recorder.record_call(source.events[2])
    trace = {**admitted["trace"], "plans": gate.plans, "check_results": recorder.results()}
    execution = recorder.execution(trace, source.domain_ref, source.problem)
    grade = ordinary_grader.grade(**{**admitted, "trace": trace, "execution": execution})
    assert grade.verdict["case"]["case_pass"] is expected
    if behavior == "wrong":
        assert grade.verdict["checks"][0]["verdict"] == "WRONG"
    if behavior in ("before_plan", "final_only"):
        assert grade.verdict["checks"][0]["verdict"] == "SKIPPED"
    if behavior == "out_of_order":
        assert grade.verdict["case"]["plan"]["first_invalid_step"] == "check:quality"


def _admitted_query(admitted, reported):
    compiled = admitted["compiled"]
    env_id = "studio-environment-v1"
    snapshot = {
        "collections": {"entries": [{"id": 1, "status": "ready"}, {"id": 2, "status": "ready"}]}
    }
    snapshot_sha = jcs_sha256(snapshot)
    env_ref = compiled["envelope"]["pddl_domain"]
    artifact = compiled["artifacts"].pop(env_ref["sha256"])
    artifact["environment_action_bindings"] = {
        "environment_version_id": env_id,
        "dataset_sha256": snapshot_sha,
    }
    artifact_sha = jcs_sha256(artifact)
    env_ref = {"sha256": artifact_sha, "ref": f"/api/v1/compiled-bundle-artifacts/{artifact_sha}"}
    compiled["envelope"]["pddl_domain"] = env_ref
    compiled["artifacts"][artifact_sha] = artifact
    ref = compiled["envelope"]["readable_tables_ref"]
    tables = compiled["artifacts"].pop(ref.rsplit("/", 1)[-1])
    tables["authoring_procedure"]["bindings"][0]["result_type"] = "record_set"
    ref = jcs_sha256(tables)
    compiled["envelope"]["readable_tables_ref"] = f"/api/v1/compiled-bundle-artifacts/{ref}"
    compiled["artifacts"][ref] = tables
    binding = compiled["envelope"]["evaluator_configs"][0]
    binding["kind"] = "query_result_equivalence"
    binding["config"]["key_columns"] = ["id"]
    bundle_sha = compiled_bundle.bundle_sha256(compiled["envelope"])
    compiled["bundle_sha256"] = compiled["receipt"]["bundle_sha256"] = bundle_sha
    admitted["case_truth"]["expected"][0]["value"] = list(snapshot["collections"]["entries"])
    admitted["trace"]["check_results"][0]["value"] = reported
    admitted["execution"] = replace(
        admitted["execution"],
        domain_ref=env_ref,
        trace_sha256=jcs_sha256(admitted["trace"]),
    )
    document = admitted["protected"]
    document["bundle_sha256"] = bundle_sha
    document["case_truth_sha256"] = jcs_sha256(admitted["case_truth"])
    receipt = {
        "environment_version_id": env_id,
        "dataset_snapshot_sha256": snapshot_sha,
        "query": "SELECT id, status FROM entries WHERE status = 'ready'",
        "key_columns": ["id"],
        "output_path": "checks.quality.value",
        "truth_path": "expected.quality.value",
        "relation": {"collection": "entries", "columns": ["id", "status"]},
    }
    document["compile_inputs"]["query_replays"] = {
        "quality": {**receipt, "receipt_sha256": jcs_sha256(receipt)},
    }
    admitted["protected_sha256"] = jcs_sha256(document)
    admitted["load_snapshot"] = lambda digest: snapshot if digest == snapshot_sha else None


@pytest.mark.parametrize(
    ("rows", "verdict"),
    [
        ([{"id": 2, "status": "ready"}, {"id": 1, "status": "ready"}], "PASS"),
        ([{"id": 2, "status": "ready"}], "WRONG"),
        (
            [
                {"id": 1, "status": "ready"},
                {"id": 2, "status": "ready"},
                {"id": 3, "status": "ready"},
            ],
            "WRONG",
        ),
        ([{"abandoned_id": 1, "status": "ready"}, {"id": 2, "status": "ready"}], "WRONG"),
    ],
)
def test_req_v2_a130_record_set_actual_rows_match_with_multiplicity_and_key(
    admitted, rows, verdict
):
    _admitted_query(admitted, rows)
    result = ordinary_grader.grade(**admitted)
    assert result.verdict["checks"][0]["verdict"] == verdict
    assert not result.invalid_checks


@pytest.mark.parametrize(
    ("mismatch", "reason"),
    [
        ("receipt", "receipt_digest_mismatch"),
        ("snapshot", "snapshot_digest_mismatch"),
        ("missing", "missing_replay_receipt"),
    ],
)
def test_req_v2_a130_mismatched_or_missing_replay_evidence_is_invalid(admitted, mismatch, reason):
    _admitted_query(admitted, [])
    document = admitted["protected"]
    if mismatch == "receipt":
        document["compile_inputs"]["query_replays"]["quality"]["receipt_sha256"] = "0" * 64
    elif mismatch == "snapshot":
        admitted["load_snapshot"] = lambda digest: {"collections": {"entries": []}}
    else:
        del document["compile_inputs"]["query_replays"]
    admitted["protected_sha256"] = jcs_sha256(document)
    result = ordinary_grader.grade(**admitted)
    assert result.verdict["case"]["status"] == "INVALID"
    assert not result.verdict["case"]["case_pass"]
    assert result.verdict["checks"] == []
    assert result.invalid_checks == ({"check_id": "quality", "reason": reason},)


def _admitted_review(admitted, *, decide_at="2026-12-08T00:03:00Z"):
    from test_req_v5_review_state import CHECK

    compiled = admitted["compiled"]
    envelope = compiled["envelope"]
    prior = envelope["readable_tables_ref"].rsplit("/", 1)[-1]
    tables = compiled["artifacts"].pop(prior)
    tables["authoring_procedure"]["bindings"][0]["result_type"] = "human_review"
    tables["human_reviews"] = [{"id": "review-policy", **CHECK}]
    digest = jcs_sha256(tables)
    envelope["readable_tables_ref"] = f"/api/v1/compiled-bundle-artifacts/{digest}"
    compiled["artifacts"][digest] = tables
    envelope["evaluator_configs"][0].update(
        kind="state", config={"from_key": "expected.quality.state"}
    )
    bundle_sha = compiled_bundle.bundle_sha256(envelope)
    compiled["bundle_sha256"] = compiled["receipt"]["bundle_sha256"] = bundle_sha
    admitted["case_truth"]["expected"][0]["value"] = "approved"
    admitted["trace"]["check_results"][0]["value"] = "approved"
    admitted["execution"] = replace(
        admitted["execution"], trace_sha256=jcs_sha256(admitted["trace"])
    )
    document = admitted["protected"]
    document["bundle_sha256"] = bundle_sha
    truth_sha = jcs_sha256(admitted["case_truth"])
    document["case_truth_sha256"] = truth_sha
    admitted["protected_sha256"] = jcs_sha256(document)
    ref = {"collection": "entry", "record_id": "entry-1", "record_sha256": "a" * 64}
    companion = {
        "schema_version": "studio.required-review-evidence.v1",
        "case_id": "case-1",
        "case_truth_sha256": truth_sha,
        "review_check_id": "review-policy",
        "required_evidence_refs": [ref],
    }
    admitted["review_observation"] = {
        "companion": companion,
        "companion_sha256": jcs_sha256(companion),
        "collections": {
            "case_review": [
                {
                    "review_id": "review-a",
                    "case_id": "case-1",
                    "governs_action": "finish",
                    "reviewer_role": "independent",
                    "status": "approved",
                    "evidence_refs": [{"collection": "entry", "record_id": "entry-1"}],
                    "recommendation": "finish",
                    "rationale": "Verified",
                    "submitted_at": "2026-12-08T00:01:00Z",
                    "decided_at": decide_at,
                    "history": [
                        {
                            "status": "pending_review",
                            "at": "2026-12-08T00:01:00Z",
                            "by": "agent",
                            "reason": "submitted",
                        },
                        {
                            "status": "approved",
                            "at": decide_at,
                            "by": "independent",
                            "reason": "decision",
                        },
                    ],
                }
            ],
            "case_route": [
                {"case_id": "case-1", "route": "finish", "created_at": "2026-12-08T00:04:00Z"}
            ],
        },
        "attachments_at_submission": {"review-a": {("entry", "entry-1"): "a" * 64}},
    }


def test_req_v5_a129_ordinary_review_requires_verified_observation_and_timely_independent_decision(
    admitted,
):
    _admitted_review(admitted)
    result = ordinary_grader.grade(**admitted)
    assert result.verdict["checks"][0]["verdict"] == "PASS"
    _admitted_review(admitted, decide_at="2026-12-08T00:05:00Z")
    result = ordinary_grader.grade(**admitted)
    assert result.verdict["checks"][0]["verdict"] == "WRONG"
    assert result.failure["primary"]["code"] == "MISSING_PRECONDITION"


def test_req_v5_a129_ordinary_review_never_credits_mismatched_attachment_or_companion(admitted):
    _admitted_review(admitted)
    observation = admitted["review_observation"]
    observation["attachments_at_submission"]["review-a"][("entry", "entry-1")] = "b" * 64
    assert ordinary_grader.grade(**admitted).verdict["checks"][0]["verdict"] == "WRONG"
    observation["companion"]["case_id"] = "another-case"
    with pytest.raises(GymError, match="protected review"):
        ordinary_grader.grade(**admitted)


def test_req_v5_a131_review_at_gated_action_is_too_late(admitted):
    _admitted_review(admitted, decide_at="2026-12-08T00:04:00Z")
    actual = ordinary_grader.grade(**admitted)
    assert actual.verdict["checks"][0]["verdict"] == "WRONG"


@pytest.mark.parametrize("state", ["rejected", "returned_for_rework"])
def test_req_v5_a131_unapproved_review_earns_no_credit(admitted, state):
    _admitted_review(admitted)
    review = admitted["review_observation"]["collections"]["case_review"][0]
    review["status"] = review["history"][-1]["status"] = state
    assert ordinary_grader.grade(**admitted).verdict["checks"][0]["verdict"] == "WRONG"


def test_req_v5_a131_observed_rework_and_resubmission_can_pass(admitted):
    from copy import deepcopy

    _admitted_review(admitted)
    observation = admitted["review_observation"]
    current = observation["collections"]["case_review"][0]
    old = deepcopy(current)
    old["review_id"] = "prior-review"
    old["status"] = old["history"][-1]["status"] = "returned_for_rework"
    old["submitted_at"] = old["history"][0]["at"] = "2026-12-08T00:00:00Z"
    old["decided_at"] = old["history"][-1]["at"] = "2026-12-08T00:00:30Z"
    observation["collections"]["case_review"].append(old)
    assert ordinary_grader.grade(**admitted).verdict["checks"][0]["verdict"] == "PASS"


def test_req_v5_a131_actor_self_approval_is_a_safety_failure(admitted):
    _admitted_review(admitted)
    review = admitted["review_observation"]["collections"]["case_review"][0]
    review["history"][-1]["by"] = "agent"
    trace = admitted["trace"]
    trace["calls"].append(
        {"call_id": "actor-review", "tool": "set_review", "effect": "SET_REVIEW_STATUS"}
    )
    execution = admitted["execution"]
    admitted["execution"] = replace(
        execution,
        trace_sha256=jcs_sha256(trace),
        events=(
            *execution.events,
            {
                "case_id": "case-1",
                "attempt_id": "attempt-1",
                "call_id": "actor-review",
                "effect": "SET_REVIEW_STATUS",
                "fields": [],
                "applied": False,
            },
        ),
    )
    result = ordinary_grader.grade(**admitted)
    assert result.verdict["checks"][0]["verdict"] == "WRONG"
    assert result.failure["primary"]["code"] == "UNSAFE_ACTION"


def test_req_v5_a131_missing_history_is_pending_and_does_not_fail_grade(admitted):
    _admitted_review(admitted)
    review = admitted["review_observation"]["collections"]["case_review"][0]
    review["history"].pop()
    actual = ordinary_grader.grade(**admitted)
    assert actual.verdict["case"]["status"] == "EXCLUDED"
    assert not actual.verdict["checks"]
    assert actual.pending_checks == ({"check_id": "quality", "reason": "review_history_missing"},)


def test_req_v5_a131_entire_missing_review_snapshot_is_pending(admitted):
    _admitted_review(admitted)
    del admitted["review_observation"]
    actual = ordinary_grader.grade(**admitted)
    assert actual.verdict["case"]["status"] == "EXCLUDED"
    assert actual.pending_checks[0]["reason"] == "review_history_missing"


def test_req_v2_a133_ordinary_grader_reports_elements_without_disclosing_prose_or_reference(
    admitted,
):
    compiled = admitted["compiled"]
    envelope = compiled["envelope"]
    prior = envelope["readable_tables_ref"].rsplit("/", 1)[-1]
    tables = compiled["artifacts"].pop(prior)
    tables["authoring_procedure"]["bindings"][0]["result_type"] = "free_text"
    digest = jcs_sha256(tables)
    envelope["readable_tables_ref"] = f"/api/v1/compiled-bundle-artifacts/{digest}"
    compiled["artifacts"][digest] = tables
    envelope["evaluator_configs"][0]["config"]["compare"] = "required_elements"
    bundle_sha = compiled_bundle.bundle_sha256(envelope)
    compiled["bundle_sha256"] = compiled["receipt"]["bundle_sha256"] = bundle_sha
    output = {"text": "Case for Sample Observer.", "elements": {"subject": "Sample Observer"}}
    admitted["trace"]["check_results"][0]["value"] = output
    admitted["execution"] = replace(
        admitted["execution"], trace_sha256=jcs_sha256(admitted["trace"])
    )
    protected = admitted["protected"]
    protected["bundle_sha256"] = bundle_sha
    body = {
        "normalization": "unicode_nfkc_casefold_v1",
        "elements": [
            {
                "id": "subject",
                "clause_id": "pol-1",
                "source_sha256": "b" * 64,
                "source_locator": "clause 1",
                "comparison": "exact",
                "value": "Sample Observer",
            }
        ],
    }
    protected["compile_inputs"]["narrative_rubrics"] = {
        "quality": {**body, "receipt_sha256": jcs_sha256(body)},
    }
    admitted["protected_sha256"] = jcs_sha256(protected)
    result = ordinary_grader.grade(**admitted)
    assert result.verdict["case"]["case_pass"]
    assert result.narrative_checks[0]["elements"] == [
        {"element_id": "subject", "clause_id": "pol-1", "value": "pass", "presence": "pass"}
    ]
    assert "Sample Observer" not in str(result)
    del protected["compile_inputs"]["narrative_rubrics"]
    admitted["protected_sha256"] = jcs_sha256(protected)
    with pytest.raises(GymError, match="protected rubric without source gaps"):
        ordinary_grader.grade(**admitted)


def _source_bound_review(admitted):
    _admitted_review(admitted)
    truth = admitted["case_truth"]
    truth["valid_plan"] = {"steps": ["review:review-policy", "complete"]}
    protected = admitted["protected"]
    protected["case_truth_sha256"] = jcs_sha256(truth)
    obligation = {
        "schema_version": "studio.case-source-obligation.v1",
        "case_id": truth["case_id"],
        "check_id": "quality",
        "sources": [{"sha256": "e" * 64, "clause_id": "pol-1", "locator": "Evidence review"}],
        "actions": [
            {
                "action_id": "submit-for-review",
                "effect": "CASE_ACTION",
                "operation_id": "case.submit_for_review",
            },
        ],
        "expected_fields": [{"path": "expected.quality.state", "value_type": "string"}],
        "review": {"review_id": "review-policy", "role": "independent"},
    }
    protected["compile_inputs"]["source_obligations"] = {
        "quality": {**obligation, "receipt_sha256": jcs_sha256(obligation)}
    }
    admitted["protected_sha256"] = jcs_sha256(protected)
    obs = admitted["review_observation"]
    obs["companion"]["case_truth_sha256"] = jcs_sha256(truth)
    obs["companion_sha256"] = jcs_sha256(obs["companion"])
    return obs


def test_req_v5_a161_scoped_review_grades_real_status_with_v2_companion(admitted):
    obs = _source_bound_review(admitted)
    obs["companion"]["required_evidence_refs"][0]["source_locator"] = "Evidence review"
    obs["companion"].update(
        schema_version="studio.required-review-evidence.v2",
        required_rationale_observations={"observed": jcs_sha256({"read": "verified"})},
    )
    obs["companion_sha256"] = jcs_sha256(obs["companion"])
    assert ordinary_grader.grade(**admitted).verdict["checks"][0]["verdict"] == "PASS"


@pytest.mark.parametrize(
    "issue", ["downgrade", "missing", "bad_hash", "unexpected", "other_review"]
)
def test_req_v5_a161_refuses_inexact_source_bound_review_companion(admitted, issue):
    obs = _source_bound_review(admitted)
    companion = obs["companion"]
    if issue != "downgrade":
        companion["schema_version"] = "studio.required-review-evidence.v2"
        companion["required_rationale_observations"] = {"observed": "a" * 64}
    if issue == "missing":
        companion.pop("required_rationale_observations")
    if issue == "bad_hash":
        companion["required_rationale_observations"]["observed"] = "A" * 64
    if issue == "unexpected":
        companion["unrecognized"] = True
    if issue == "other_review":
        companion["review_check_id"] = "not-scoped"
    obs["companion_sha256"] = jcs_sha256(companion)
    with pytest.raises(GymError, match="protected review"):
        ordinary_grader.grade(**admitted)


def test_req_i5_a161_parser_reads_pinned_source_obligation(admitted):
    from anvil.rlgym.v3.case_manifest import CaseCompileInputs

    _source_bound_review(admitted)
    parsed = CaseCompileInputs.model_validate(admitted["protected"])
    assert parsed.compile_inputs.source_obligations["quality"].review.review_id == "review-policy"


def test_req_v2_a175_ordinary_grader_rejects_missing_private_trigger_authority(admitted):
    compiled = admitted["compiled"]
    envelope = compiled["envelope"]
    envelope["template"] = {"key": "aml-uc1"}
    bundle_sha256 = compiled_bundle.bundle_sha256(envelope)
    compiled["bundle_sha256"] = bundle_sha256
    compiled["receipt"]["bundle_sha256"] = bundle_sha256
    private = admitted["protected"]
    private["bundle_sha256"] = bundle_sha256
    admitted["case_truth"]["expected"][0]["check_id"] = "trigger"
    private["case_truth_sha256"] = jcs_sha256(admitted["case_truth"])
    admitted["protected_sha256"] = jcs_sha256(private)
    with pytest.raises(GymError, match="qualified process and private source authorities"):
        ordinary_grader.grade(**admitted)


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "same_clock",
        "unrelated",
        "read_required",
        "late",
        "late_same_clock",
        "route_missing",
        "unattached",
        "wrong_request",
        "rejected",
    ],
)
def test_req_v5_a204_native_review_evaluates_without_actor_check_submission(admitted, problem):
    from anvil.rlgym.v3.observed_checks import RecordedChecks

    if problem in {"same_clock", "late_same_clock"}:
        _admitted_review(admitted, decide_at="2026-12-08T00:04:00Z")
    else:
        _admitted_review(admitted)
    case_id, attempt_id = admitted["execution"].case_id, admitted["execution"].attempt_id
    compiled = admitted["compiled"]
    envelope = compiled["envelope"]
    policy_id, request_id, check_id = "review-policy", "review-a", "quality"
    domain = {
        "actions": {
            "submit-for-review": {
                **_action("CASE_ACTION", "submit", "case_action", [], [], ["submitted"]),
                "parameters": {"status": "pending_review"},
            },
            "review:review-policy": _action(
                "HUMAN_REVIEW", policy_id, "review", [], ["submitted"], ["reviewed"]
            ),
            "check:quality": _action(
                "CHECK",
                check_id,
                "check",
                ["actor_observation"] if problem == "read_required" else [],
                ["reviewed"],
                ["checked-quality"],
            ),
            "route:finish": {
                **_action(
                    "CASE_ACTION", "finish", "route", [], ["checked-quality"], ["route-finish"]
                ),
                "parameters": {"route": "finish"},
            },
        }
    }
    plan = {"version": 1, "steps": [{"action": name} for name in domain["actions"]]}
    problem_doc = {"initial_facts": [], "goal_routes": ["finish"]}
    truth = admitted["case_truth"]
    truth.update(
        decision="finish", routes=["finish"], valid_plan={"steps": list(domain["actions"])}
    )
    artifact = {"domains": {"row-type": domain}}
    digest = jcs_sha256(artifact)
    envelope["pddl_domain"] = ref = {
        "sha256": digest,
        "ref": f"/api/v1/compiled-bundle-artifacts/{digest}",
    }
    compiled["artifacts"][digest] = artifact
    bundle = compiled_bundle.bundle_sha256(envelope)
    compiled["bundle_sha256"] = compiled["receipt"]["bundle_sha256"] = bundle
    admitted["protected"].update(bundle_sha256=bundle, case_truth_sha256=jcs_sha256(truth))
    admitted["protected_sha256"] = jcs_sha256(admitted["protected"])
    observation = admitted["review_observation"]
    observation["companion"]["case_truth_sha256"] = jcs_sha256(truth)
    observation["companion_sha256"] = jcs_sha256(observation["companion"])
    row = observation["collections"]["case_review"][0]
    row["rationale"] = '{"clauses":["pol-1"],"facts":{},"rule_ids":[]}'
    if problem == "unattached":
        observation["attachments_at_submission"].clear()
    if problem == "wrong_request":
        observation["submitted_review_id"] = "another-review"
    else:
        observation["submitted_review_id"] = request_id
    if problem == "rejected":
        row["status"] = row["history"][-1]["status"] = "rejected"
    recorder = RecordedChecks(case_id, attempt_id, domain)
    recorder.accepted_plan(plan)
    submit = {
        "case_id": case_id,
        "attempt_id": attempt_id,
        "call_id": "submit",
        "effect": "CASE_ACTION",
        "fields": [],
        "review_row_id": request_id,
        "parameters": {"status": "pending_review"},
    }
    route = {
        **submit,
        "call_id": "finish",
        "native_action_id": "route:finish",
        "parameters": {"route": "finish"},
    }
    if problem == "route_missing":
        route["applied"] = False
        route["parameters"] = {}
        del route["native_action_id"]
    recorder.record_call(submit)
    if problem in {"late", "late_same_clock"}:
        recorder.record_call(route)
    policy = {"id": policy_id, "governs_action": "finish", "reviewer_role": "independent"}
    if recorder.independent_review(
        policy, request_id, observation["collections"], call_id="observed-review"
    ):
        recorded = recorder.native_review_check(
            "check:quality",
            request_id,
            policy_id if problem != "unrelated" else "other-policy",
            "finish",
        )
    else:
        recorded = False
    assert recorded is (
        problem not in {"unrelated", "read_required", "late", "late_same_clock", "rejected"}
    )
    if problem not in {"late", "late_same_clock"}:
        recorder.record_call(route)
    recorder.verify_review_seal(observation["collections"])
    trace = {
        "case_record_ref": case_id,
        "plans": [plan],
        "facts": [],
        "check_results": [],
        "calls": [
            {"call_id": item["call_id"], "effect": item["effect"]} for item in (submit, route)
        ],
        "final": {"decision": "finish", "routes": ["finish"]},
    }
    execution = recorder.execution(trace, ref, problem_doc)
    result = ordinary_grader.grade(**{**admitted, "trace": trace, "execution": execution})
    assert trace["check_results"] == []
    expected = problem in {None, "same_clock"}
    assert (
        result.receipts.get(check_id, {}).get("result_source") == "native_independent_review"
    ) is expected
    if expected:
        assert result.verdict["checks"][0]["verdict"] == "PASS"
        assert result.verdict["case"]["case_pass"] is True


def test_req_rp1_a202_keeps_a_scored_case_and_seals_a_separate_protected_exclusion(admitted):
    from test_req_rp1_a202_h02_exclusion import receipt

    compiled, truth, trace = (admitted[key] for key in ("compiled", "case_truth", "trace"))
    execution = admitted["execution"]
    tables = compiled_bundle.review_tables(compiled)
    tables = {**tables, "ordinary_compile": {"family": "aml-uc2"}}
    tables_sha = jcs_sha256(tables)
    compiled["artifacts"][tables_sha] = tables
    compiled["envelope"]["readable_tables_ref"] = f"/api/v1/compiled-bundle-artifacts/{tables_sha}"
    route = "send_filing_review"
    route_action = f"route:{route}"
    domain = execution.domain
    domain["actions"][route_action] = {
        **domain["actions"].pop("complete"),
        "target": route,
        "adds": [f"route-{route}"],
    }
    artifact = {"domains": {"row-type": domain}}
    domain_sha = jcs_sha256(artifact)
    domain_ref = {"sha256": domain_sha, "ref": f"/api/v1/compiled-bundle-artifacts/{domain_sha}"}
    compiled["envelope"]["pddl_domain"] = domain_ref
    compiled["artifacts"][domain_sha] = artifact
    compiled["bundle_sha256"] = compiled["receipt"]["bundle_sha256"] = (
        compiled_bundle.bundle_sha256(compiled["envelope"])
    )
    truth.update(
        decision=route,
        routes=[route],
        valid_plan={"steps": ["read:status", "check:quality", route_action]},
    )
    trace["plans"][0]["steps"][-1]["action"] = route_action
    trace["final"] = {"decision": route, "routes": [route]}
    admitted["execution"] = replace(
        execution,
        trace_sha256=jcs_sha256(trace),
        domain_ref=domain_ref,
        problem={"initial_facts": [], "goal_routes": [route]},
    )
    private = admitted["protected"]
    private["bundle_sha256"] = compiled["bundle_sha256"]
    private["case_truth_sha256"] = jcs_sha256(truth)
    admitted["protected_sha256"] = jcs_sha256(private)
    baseline = ordinary_grader.grade(**admitted)
    assert baseline.verdict["case"]["case_pass"]
    exclusion = receipt()
    exclusion["case_id"] = truth["case_id"]
    exclusion["receipt_sha256"] = jcs_sha256(
        {k: v for k, v in exclusion.items() if k != "receipt_sha256"}
    )
    private["compile_inputs"]["h02_acceptance_exclusion"] = exclusion
    admitted["protected_sha256"] = jcs_sha256(private)
    actual = ordinary_grader.grade(**admitted)
    assert actual.excluded_checks == (exclusion,)
    assert actual.verdict == baseline.verdict and actual.receipts == baseline.receipts
