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
