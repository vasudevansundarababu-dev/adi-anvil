"""Grade an ordinary governed case from pinned private inputs and independent execution."""

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import (
    actor_checks,
    compiled_bundle,
    narrative_rubric,
    ordinary_query_replays,
    ordinary_review,
    plan_validate,
)
from anvil.rlgym.v3.fixture_evaluators import plugin_adapter
from anvil.rlgym.v3.grade import PATH_PARTS, GradedCase, grade_case


def grade(
    *,
    compiled,
    protected,
    protected_sha256,
    case_truth,
    trace,
    outputs,
    execution,
    manifests,
    load_snapshot=None,
    review_observation=None,
    handoff_scope=None,
    proposal_offered_ids=None,
    terminal=None,
):
    """Resolve only exact Studio inputs. The harness supplies the observed call and check events."""
    tables = compiled_bundle.review_tables(compiled)
    envelope = compiled["envelope"]
    case_id = case_truth["case_id"]
    require(
        compiled["receipt"]["state"] == "active"
        and tables.get("dry_run", {}).get("synthetic_control") is False
        and "fixture_replay" not in tables,
        "CONTENT_BLOCKED",
        "Ordinary scoring requires an active ordinary Studio bundle",
    )
    require(
        isinstance(protected, dict)
        and jcs_sha256(protected) == protected_sha256
        and protected.get("schema_version") == "studio.case-compile-inputs.v1"
        and protected.get("bundle_sha256") == compiled["bundle_sha256"]
        and protected.get("case_truth_sha256") == jcs_sha256(case_truth)
        and protected.get("case_id") == trace.get("case_record_ref") == case_id,
        "HASH_MISMATCH",
        "Protected grading inputs do not match the admitted case, truth and bundle",
    )
    inputs = protected["compile_inputs"]
    template = envelope.get("template") or {}
    require(
        all(
            actor_checks.has_source_authority(template, row["check_id"], inputs)
            for row in case_truth.get("expected", ())
            if row.get("applies")
        ),
        "CONTENT_BLOCKED",
        "A case criterion lacks its qualified process and private source authorities",
    )
    domain_ref = envelope["pddl_domain"]
    digest = domain_ref["sha256"]
    artifact = compiled["artifacts"].get(digest)
    require(
        artifact is not None and jcs_sha256(artifact) == digest,
        "HASH_MISMATCH",
        "The scoring domain does not match the pinned planning artifact",
    )
    domain = artifact["domains"].get(inputs["row_type"])
    require(
        isinstance(execution, plan_validate.FixtureExecution)
        and execution.domain_ref == domain_ref
        and domain is not None
        and execution.domain == domain,
        "HASH_MISMATCH",
        "The harness execution does not match the compiled case type",
    )
    checks = _checks(tables, envelope, domain, case_truth)
    empty_terminal = (
        terminal is not None
        and terminal.get("code") in {"episode_deadline", "provider_read_timeout"}
        and trace["final"]["decision"] == "not_submitted"
        and proposal_offered_ids is not None
    )
    assessment = plan_validate.assess(
        trace, execution, case_id, execution.attempt_id, allow_empty_terminal=empty_terminal
    )
    status = assessment["execution"]
    summary = {
        "valid": _valid_plan_history(domain, trace["plans"], assessment, proposal_offered_ids),
        "adherence": assessment["adherence"],
    }
    if status["first_invalid"] is not None:
        summary["first_invalid_step"] = status["first_invalid"]["action"] or "unmapped-action"
    require(
        not assessment["unmapped_steps"],
        "CONTENT_BLOCKED",
        "Ordinary scoring requires an independent mapping of every applied action",
    )
    for binding in envelope.get("gozen_graphs", ()):
        graph = compiled["artifacts"].get(binding["sha256"])
        require(
            graph is not None and jcs_sha256(graph) == binding["sha256"],
            "HASH_MISMATCH",
            "A policy graph does not match its compiled pin",
        )
    query_replays, invalid = ordinary_query_replays.prepare(
        inputs,
        artifact.get("environment_action_bindings", {}),
        envelope,
        case_truth,
        load_snapshot,
    )
    state, reference, review_context, pending = None, None, {}, ()
    safety_events = ()
    applicable_checks = {
        row["check_id"]
        for row in case_truth["expected"]
        if row["applies"] and row.get("status") not in {"deferred", "not_applicable"}
    }
    if handoff_scope is not None:
        from anvil.rlgym.v3 import ordinary_handoff

        matches = [
            check
            for check in checks
            if check["result_type"] == "human_review" and check["id"] in applicable_checks
        ]
        require(
            len(matches) == 1 and handoff_scope.check == f"check:{matches[0]['id']}",
            "CONTENT_BLOCKED",
            "The assessed hand-off does not match the signed human-review check",
        )
        (check,) = matches
        handoff, safety_events = ordinary_handoff.assess(
            handoff_scope, review_observation, execution, check["clauses"]
        )
        review_context = {"native_review_handoffs": {check["id"]: handoff}}
    elif any(
        check["result_type"] == "human_review" and check["id"] in applicable_checks
        for check in checks
    ):
        state, reference, review_context, pending = ordinary_review.evaluate(
            review_observation, case_truth, tables, checks, execution, inputs=inputs
        )
    authority_actions = {
        f"check:{row['check_id']}"
        for row in envelope["path_configs"]
        if row["part"] == "authority"
        and row["check_id"] in applicable_checks
        and row["config"].get("action") == f"check:{row['check_id']}"
    }
    authority = (
        ordinary_review.authority_scope(
            domain,
            case_truth.get("valid_plan", {}).get("steps", ()),
            authority_actions,
            inputs,
            review_context.get("review_actions_by_check", {}),
            initial_facts=execution.problem["initial_facts"],
        )
        if authority_actions
        else {}
    )
    narrative_rubrics = inputs.get("narrative_rubrics") or {}
    by_id = {check["id"]: check for check in checks}
    for binding in envelope["evaluator_configs"]:
        cid = binding["check_id"]
        if (
            cid in applicable_checks
            and binding["config"].get("compare") == narrative_rubric.COMPARE
        ):
            require(
                narrative_rubric.qualified(narrative_rubrics.get(cid), set(by_id[cid]["clauses"])),
                "CONTENT_BLOCKED",
                "Ordinary narrative grading requires the exact protected rubric without source gaps",
                check_id=cid,
            )
    evaluate_plugin = plugin_adapter(compiled["artifacts"], {"compile_inputs": inputs}, manifests)
    grading = grade_case(
        trace,
        case_truth,
        checks,
        envelope,
        outputs=outputs,
        plan=summary,
        context={
            "case_id": case_id,
            "attempt_id": execution.attempt_id,
            "fixture_execution": execution,
            "require_executed_checks": True,
            "executed_checks": {
                action.removeprefix("check:")
                for action in assessment["actions"]
                if action and action.startswith("check:")
            },
            "execution_goal_reached": status["goal_reached"],
            "query_replays": query_replays,
            "narrative_rubrics": narrative_rubrics,
            **review_context,
            **authority,
        },
        plugin_grade=evaluate_plugin,
        safety_events=safety_events,
        result_evidence={"state": state},
        reference_extras=reference,
        harness_fault=bool(invalid or pending),
    )
    if not invalid and not pending:
        return grading
    verdict = grading.verdict
    if invalid:
        verdict = {**verdict, "case": {**verdict["case"], "status": "INVALID"}}
    return GradedCase(verdict, {}, invalid_checks=invalid, pending_checks=pending)


def _valid_plan_history(domain, plans, assessment, proposal_offered_ids):
    versions = assessment["versions"]
    if proposal_offered_ids is None:
        return all(item["valid"] and item["goal_reached"] for item in versions)

    from anvil.rlgym.v3.actor_plan import revalidate

    # An earlier provisional route can be revised. Actual actions and the final
    # version still have to satisfy the exact protected planning problem.
    return (
        bool(versions)
        and versions[-1]["valid"]
        and versions[-1]["goal_reached"]
        and revalidate(domain, proposal_offered_ids, plans)
    )


def _checks(tables, envelope, domain, truth):
    bindings = tables.get("authoring_procedure", {}).get("bindings", [])
    by_id = {check["id"]: check for check in bindings}
    configs = {check["check_id"]: check for check in envelope["evaluator_configs"]}
    expected = {row["check_id"]: row for row in truth["expected"]}
    actions = {
        action["target"]: action
        for action in domain["actions"].values()
        if action.get("target_type") == "check" and action["effect_class"] == "CHECK"
    }
    require(
        actions
        and len(bindings) == len(by_id)
        and len(truth["expected"]) == len(expected)
        and actions.keys() <= (by_id.keys() & expected.keys() & configs.keys())
        and all(not row["applies"] for cid, row in expected.items() if cid not in actions),
        "CONTENT_BLOCKED",
        "Ordinary scoring check identities do not match the exact case type",
    )
    result = []
    for cid, action in actions.items():
        paths = [row["part"] for row in envelope["path_configs"] if row["check_id"] == cid]
        relevant = expected[cid]["applies"] and expected[cid].get("status") not in {
            "deferred",
            "not_applicable",
        }
        require(
            not relevant
            or (
                configs[cid]["kind"] != "judge"
                and (
                    by_id[cid]["result_type"] != "free_text"
                    or (
                        configs[cid]["kind"] == "field_match"
                        and configs[cid]["config"].get("compare") == narrative_rubric.COMPARE
                    )
                )
                and (configs[cid]["kind"] != "state" or by_id[cid]["result_type"] == "human_review")
                and set(paths) <= set(PATH_PARTS)
            ),
            "CONTENT_BLOCKED",
            "An ordinary check needs an independently qualified state, query, claim or judge evaluator",
            check_id=cid,
        )
        result.append({**by_id[cid], "reads_required": action["fields"], "path_parts": paths})
    return result
