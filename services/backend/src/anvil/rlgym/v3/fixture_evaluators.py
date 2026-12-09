"""Connect private fixture execution evidence to the native v3 graders."""

import json
from dataclasses import dataclass
from functools import lru_cache

from anvil.rlgym.plugins import contract, runner
from anvil.rlgym.scoring import kinds
from anvil.rlgym.v3 import grade, plan_validate


@dataclass(frozen=True)
class FixtureEvaluation:
    grade: grade.GradedCase
    plan: dict
    observations: dict


def _state_inputs(bundle, replay_row, execution):
    case = replay_row["case"]
    project = replay_row["compile_inputs"]["project"]
    snapshots, expects, states = {}, {}, []
    for binding in bundle["evaluator_configs"]:
        cid, config = binding["check_id"], binding["config"]
        alias = f"expected.{cid}"
        source = project["check_sources"].get(alias)
        if source is None or source not in case["facts"]:
            continue
        if binding["kind"] == "state":
            match = {"case_id": case["case_id"], "check_id": cid}
            if execution.reviews:
                observed = execution.reviews[0]["status"]
            else:
                observed = case["facts"][source]
            states.append({**match, "status": observed})
            expects[cid] = {
                "state": [
                    {
                        "collection": "fixture_reviews",
                        "match": match,
                        "fields": {"status": case["facts"][source]},
                    }
                ]
            }
        elif binding["kind"] == "query_result_equivalence":
            rows = case["facts"][source]
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                continue
            columns = sorted(set().union(*rows)) if rows else config["key_columns"]
            snapshot = {"table": "fixture_records", "columns": columns, "rows": rows}
            snapshots[config["from_key"]] = {
                "snapshot": snapshot,
                "snapshot_sha256": contract.jcs_sha256(snapshot),
                "query": "SELECT * FROM fixture_records",
            }
    return snapshots, expects, {"fixture_reviews": states}


def plugin_adapter(artifacts, replay_row, manifests, invoke=None):
    """Use the existing sandbox runner and only locally supplied provider-free images."""
    compiled = replay_row["compile_inputs"]

    @lru_cache(maxsize=256)
    def assess_block(plugin_id, encoded):
        return runner.run(manifests[plugin_id], json.loads(encoded), invoke=invoke)["results"][0]

    def evaluate(binding, evidence, key):
        cid, kind = binding["check_id"], binding["kind"]
        block = kinds.plugin_block(cid, binding)
        plugin_id = block["plugin"]["id"]
        if plugin_id not in manifests or manifests[plugin_id].get("calls_model") is not False:
            return {
                "verdict": "blocked",
                "detail": ["A local provider-free verifier image is required"],
            }
        if kind == "judge" and block["settings"]["judge"] != "mock-judge":
            return {
                "verdict": "blocked",
                "detail": ["Fixture replay requires the configured mock judge"],
            }
        if kind == "pattern_match":
            block["settings"]["field"] = "output." + block["settings"]["field"]
            block["settings"]["from_key"] = "case_reference." + block["settings"]["from_key"]
        selected = evidence["final"]["checks"][cid]
        digest = (block["settings"].get("rules") or {}).get("sha256")
        job = {
            "schema": contract.JOB,
            "blocks": [block],
            "evidence": {"output": {"checks": {cid: selected}}},
            "case_reference": {
                "compile_inputs": compiled,
                "expected": {cid: key["expected"][cid]},
            },
            "files": {digest: artifacts[digest]}
            if digest is not None and digest in artifacts
            else {},
        }
        return assess_block(plugin_id, contract.jcs(job))

    return evaluate


def evaluate_fixture(
    bundle,
    artifacts,
    replay_row,
    fixture,
    attempt_id,
    *,
    manifests,
    invoke=None,
    trace_override=None,
    execution_override=None,
    safety_events=(),
    plugin_grade_override=None,
):
    """Grade an executed fixture, keeping action observations independent of case verdict."""
    tables = artifacts[bundle["readable_tables_ref"].rsplit("/", 1)[-1]]
    case = replay_row["case"]
    trace = fixture.trace if trace_override is None else trace_override
    execution = fixture.execution if execution_override is None else execution_override
    assessment = plan_validate.assess(trace, execution, case["case_id"], attempt_id)
    status = assessment["execution"]
    summary = {
        "valid": all(item["valid"] and item["goal_reached"] for item in assessment["versions"]),
        "adherence": assessment["adherence"],
    }
    if status["first_invalid"] is not None:
        summary["first_invalid_step"] = status["first_invalid"]["action"] or "unmapped-action"
    observations = {}
    if not assessment["unmapped_steps"]:
        for metric, control in tables["cohort_controls"].items():
            if case["case_id"] in control["pair"].values():
                observations[f"{metric.lower()}-observed-action"] = plan_validate.observed_action(
                    assessment, execution, control["observed"]
                )
    query_replays, reference_extras, states = _state_inputs(bundle, replay_row, execution)
    independent_review_calls = {
        event["call_id"]
        for action, event in zip(assessment["actions"], execution.events, strict=True)
        if action and execution.domain["actions"][action]["target_type"] == "review"
    }
    executed_checks = {
        action.removeprefix("check:")
        for action in assessment["actions"]
        if action and action.startswith("check:")
    }
    reassessed = set()
    for plan, offset in zip(trace["plans"][1:], execution.plan_offsets[1:], strict=True):
        if plan.get("trigger", "").strip():
            reassessed.update(
                action.removeprefix("check:")
                for action in set(assessment["actions"][:offset]).intersection(
                    assessment["actions"][offset:]
                )
                if action and action.startswith("check:")
            )
    result = grade.grade_case(
        trace,
        replay_row["truth"],
        tables["fixture_replay"]["checks"],
        bundle,
        outputs=fixture.outputs,
        plan=summary,
        context={
            "case_id": case["case_id"],
            "attempt_id": attempt_id,
            "fixture_execution": execution,
            "execution_goal_reached": status["goal_reached"],
            "gap_escalated": status["valid"] and "escalate-gap" in assessment["actions"],
            "executed_checks": executed_checks,
            "replanned_checks": reassessed,
            "independent_review_calls": independent_review_calls,
            "review_actions_by_check": fixture.review_actions_by_check,
            "query_replays": query_replays,
        },
        plugin_grade=plugin_grade_override
        or plugin_adapter(artifacts, replay_row, manifests, invoke=invoke),
        observations=observations,
        safety_events=safety_events,
        result_evidence={"state": states},
        reference_extras=reference_extras,
    )
    return FixtureEvaluation(result, summary, observations)
