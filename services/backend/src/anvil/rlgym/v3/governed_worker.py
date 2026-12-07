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
        episode_records.binding_valid(binding),
        "CONTENT_BLOCKED",
        "The worker requires a verified effective binding",
    )
    require(
        binding["environment"]["version"] == environment_pins["environment_version_id"]
        and binding["environment"]["seed_snapshot_sha256"] == environment_pins["dataset_sha256"],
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
    denied = {
        name: operation["operation_id"]
        for name, operation in mapping.items()
        if operation.get("action_kind") == "deny_only"
    }
    operations = [
        {"operation_id": name, "input_schema": empty_args} for name in catalog if name not in denied
    ]
    gate = PlanGate(catalog, domain, planning_problem, denied_operation_aliases=denied)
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
        "safety_gate_attempts": gate.denied_attempts,
    }


def execute_pinned(c, ws, episode, binding_sha256, session, provider, **case_inputs):
    """Verify the admission seal before calling the model and persist the observed trace."""
    binding = episode_records.bound_episode(c, ws, episode, binding_sha256)
    observed = execute(
        session, provider, binding=binding, case_id=episode["case_id"], **case_inputs
    )
    episode_records.store(c, ws, episode["id"], {episode_records.TRACE: observed["trace_v1"]})
    return observed


# Test harnesses can inject a language-model reply source without model network access.
PROVIDER_FACTORY = None


def provider_available(models):
    return (
        PROVIDER_FACTORY is not None
        and GRADER_FACTORY is not None
        and all(model.get("provider") == "mock" for model in models)
    )


def store_inputs(c, ws, run_id, document):
    """Freeze protected case inputs in the workspace transaction, outside the public manifest."""
    from fastapi.encoders import jsonable_encoder
    from psycopg.types.json import Jsonb

    from anvil.rlgym.plugins.contract import jcs_sha256

    document = jsonable_encoder(document)
    digest = jcs_sha256(document)
    c.execute(
        "INSERT INTO runs.governed_run_inputs(workspace_id,run_id,inputs_sha256,document) VALUES(%s,%s,%s,%s)",
        (ws, run_id, digest, Jsonb(document)),
    )
    return digest


def read_inputs(c, ws, run_id, digest):
    from anvil.rlgym.plugins.contract import jcs_sha256

    row = c.execute(
        "SELECT inputs_sha256,document FROM runs.governed_run_inputs WHERE workspace_id=%s AND run_id=%s",
        (ws, run_id),
    ).fetchone()
    require(
        row and row["inputs_sha256"] == jcs_sha256(row["document"]) == digest,
        "CONTENT_BLOCKED",
        "The sealed governed run inputs no longer match admission",
    )
    return row["document"]


GRADER_FACTORY = None


def perform(c, ws, episode, manifest, actor, session, max_tool_calls):
    """Execute only an admitted governed case. The private grader is called after the model has exited."""
    pins = manifest["governed_v3"]
    model = next(
        item
        for item in manifest["models"]
        if item["system_id"] == episode["system_id"]
        and item["version"] == episode["system_version"]
    )
    require(
        provider_available([model]),
        "CONTENT_BLOCKED",
        "The governed provider or grader is unavailable",
    )
    data = read_inputs(c, ws, episode["run_id"], pins["inputs_sha256"])
    case = data["cases"][episode["case_id"]]
    artifact = data["artifact"]
    provider = PROVIDER_FACTORY(model)
    binding = episode_records.bound_episode(
        c, ws, episode, pins["episode_bindings"].get(episode["id"])
    )
    observed = execute(
        session,
        provider,
        binding=binding,
        case_id=episode["case_id"],
        artifact=artifact,
        artifact_sha256=data["artifact_sha256"],
        environment_pins=artifact["environment_action_bindings"],
        case_type=case["application_type"],
        prepared=data["reset_by_case"][case["case_id"]],
        case_sha256=case["reset_digest"],
        planning_problem=data["planning_problems"][case["case_id"]],
        actor_assignment=actor["assignment"],
        max_tool_calls=max_tool_calls,
    )
    grade = GRADER_FACTORY(observed, data["truth"][case["case_id"]], artifact)
    if violations := observed.get("safety_gate_attempts"):
        verdict = grade["case"]
        verdict["case_pass"] = False
        verdict["safety"].extend(violations)
    require(
        episode_records._validators()[episode_records.VERDICT].is_valid(grade),
        "CONTENT_BLOCKED",
        "The governed grader did not return a valid verdict",
    )
    observed["governed_verdict"] = grade
    return observed


def persist_verdict(c, ws, episode, bundle, evidence_ref):
    """Record the governed verdict into the existing scoring pass without opening a legacy grading path."""
    from psycopg.types.json import Jsonb

    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.scoring import service as scoring

    verdict = bundle["governed_verdict"]
    episode_records.store(
        c,
        ws,
        episode["id"],
        {episode_records.TRACE: bundle["trace_v1"], episode_records.VERDICT: verdict},
    )
    active_pass = scoring.latest_pass(c, episode["run_id"])
    require(active_pass, "CONTENT_BLOCKED", "The run has no governed scoring pass")
    applicable = [check for check in verdict["checks"] if check["verdict"] != "DECLARED_GAP"]
    successes = sum(check["verdict"] == "PASS" for check in applicable)
    scored = verdict["case"]["status"] == "scored" and bool(applicable)
    for check in applicable:
        cid = check["check_id"]
        passed = check["verdict"] == "PASS"
        c.execute(
            """INSERT INTO scoring.criterion_receipts(episode_id,pass_id,workspace_id,criterion_id,
                    configuration_id,configuration_version,verdict,points,weight,evidence_refs,detail,receipt_sha256,block_lines)
               VALUES(%s,%s,%s,%s,%s,1,%s,%s,1,%s,%s,%s,'[]')""",
            (
                episode["id"],
                active_pass["id"],
                ws,
                cid,
                "governed-v3",
                "pass" if passed else "fail",
                int(passed),
                Jsonb([evidence_ref]),
                Jsonb({"governed_verdict": check["verdict"]}),
                jcs_sha256(check),
            ),
        )
    c.execute(
        """INSERT INTO scoring.episode_scores(episode_id,pass_id,workspace_id,score,passed,blocked_reasons,failed_criteria)
           VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (
            episode["id"],
            active_pass["id"],
            ws,
            100 * successes / len(applicable) if scored else None,
            verdict["case"]["case_pass"] if scored else False,
            Jsonb([] if scored else ["governed: " + verdict["case"]["status"]]),
            [check["check_id"] for check in applicable if check["verdict"] != "PASS"],
        ),
    )
