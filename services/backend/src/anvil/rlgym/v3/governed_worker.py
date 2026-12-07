"""Run a provider policy against qualified action mappings after verified admission."""

from datetime import UTC, datetime

from anvil.rlgym.common import require
from anvil.rlgym.live.agent import live_agent
from anvil.rlgym.v3 import episode_records
from anvil.rlgym.v3.environment_actions import BoundOpenEnv
from anvil.rlgym.v3.plan_gate import PlanGate


def execute(
    session,
    provider,
    *,
    binding,
    artifact,
    artifact_sha256,
    environment_pins,
    case_id,
    case_type,
    prepared,
    case_sha256,
    planning_problem,
    actor_assignment,
    max_tool_calls,
):
    """Collect a real trace from a governed episode. The provider never receives grader truth."""
    require(
        (actor_assignment or "").strip(),
        "TASK_NO_INSTRUCTIONS",
        "The approved task has no actor instructions",
    )
    require(
        episode_records._validators()[episode_records.BINDING].is_valid(binding),
        "CONTENT_BLOCKED",
        "The worker requires a verified effective binding",
    )
    require(
        binding["environment"]["version"] == environment_pins["environment_version_id"]
        and binding["dataset"]["sha256"] == environment_pins["dataset_sha256"],
        "CONTENT_BLOCKED",
        "The episode's effective binding does not identify this simulator dataset",
    )
    bound = BoundOpenEnv(
        session,
        artifact=artifact,
        artifact_sha256=artifact_sha256,
        pins=environment_pins,
        case_type=case_type,
        synthetic=False,
    )
    bound.reset(case_id, prepared, case_sha256=case_sha256)
    domain = artifact["domains"][case_type]
    mapping = artifact["environment_action_bindings"]["by_type"][case_type]
    catalog = {name: {"effect": operation["effect_class"]} for name, operation in mapping.items()}
    empty_args = {"type": "object", "maxProperties": 0}
    operations = [{"operation_id": name, "input_schema": empty_args} for name in catalog]
    gate = PlanGate(catalog, domain, planning_problem)
    log = {}
    output_fields = {"properties": {"check_results": {}, "disposition": {}, "self_checks": {}}}
    assignment = actor_assignment + (
        "\n\nOutput fields\n"
        "check_results: an array of check_id, value, facts_used, clauses and confidence. "
        "disposition: decision, routes, rationale and clauses. Self-checks are a list of strings."
    )
    policy = live_agent(
        provider,
        assignment,
        operations,
        application_id=case_id,
        log=log,
        max_tool_calls=max_tool_calls,
        plan_gate=gate,
        output_schema=output_fields,
    )
    records, outputs, observed_facts = [], {}, []
    event = next(policy)
    while "tool" in event:
        arguments = event.get("args") or {}
        if arguments:
            event = policy.send(
                {"ok": False, "error": "Arguments are fixed by the qualified case binding"}
            )
            continue
        step = bound.step(event["tool"])
        obs = step["observed"]
        call_id = f"call-{len(records) + 1}"
        result_ref = f"observation/{call_id}"
        outputs[result_ref] = obs.get("output")
        for field, fact in step["facts"].items():
            observed_facts.append(
                {
                    "field": field,
                    "value": fact["value"],
                    "citation": {"call_id": call_id, "locator": fact["locator"]},
                }
            )
        records.append(
            {
                "call_id": call_id,
                "tool": step["operation_id"],
                "args": arguments,
                "result_ref": result_ref,
                "at": datetime.now(UTC).isoformat(),
                "effect": step["effect"],
            }
        )
        event = policy.send(
            {
                key: value
                for key, value in obs.items()
                if key in {"ok", "output", "notices", "error", "message", "pending"}
            }
        )
    final = event.get("final")
    require(
        gate.plans and isinstance(final, dict),
        "CONTENT_BLOCKED",
        "The governed agent did not submit a valid plan and final output",
    )
    trace = {
        "calls": records,
        "built_tools": [],
        "facts": observed_facts,
        "check_results": final.get("check_results", []),
        "plans": gate.plans,
        "case_record_ref": case_id,
        "final": final.get("disposition"),
        "self_checks": final.get("self_checks", []),
        "harness_events": gate.events,
    }
    require(
        episode_records._validators()[episode_records.TRACE].is_valid(trace),
        "CONTENT_BLOCKED",
        "The governed agent output cannot form a verified trace",
    )
    sealed = bound.seal()
    return {
        "trace_v1": trace,
        "outputs": outputs,
        "review_evidence": (sealed.get("collections") or {}).get("case_review"),
        "studio_sealed": sealed["studio_sealed"],
    }
