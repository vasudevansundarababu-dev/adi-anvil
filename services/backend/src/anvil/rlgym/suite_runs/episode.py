"""One episode: reset the environment to the suite's bank snapshot for one case, let the model play, and seal what
the environment recorded. Grading runs separately."""

from contextlib import nullcontext

from anvil.rlgym.catalog import bank_snapshot, datasets, tenant_scan
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content, openenv
from anvil.rlgym.suite_runs import reasons, rules, safety
from anvil.rlgym.suite_runs.mock_agent import EpisodeError

WRITE_EFFECTS = {"write", "update", "create", "delete"}


def manifest_for(pins, suite_version_id):
    """The pins `content.load_dataset_episode` verifies before every reset (M5's dataset-bound reset)."""
    environment = pins["environment"]
    return {
        "suite": {"id": str(suite_version_id)},
        "dataset": {"id": str(pins["dataset"]["id"]), "sha256": pins["dataset"]["sha256"]},
        "environment": {
            "version_id": environment["id"],
            "registry_image_digest": environment["image_digest"],
        },
    }


class Session:
    """The model's only way into the environment: one reset generation, tool calls, and the end state."""

    def __init__(self, bridge, spec, generation, observation, attack=None, *, label_guard=None):
        self.bridge, self.generation, self.observation = bridge, generation, observation or {}
        self.operations = {row["operation_id"]: row for row in spec.get("operations", [])}
        from anvil.rlgym.suite_runs.grading import collection_keys

        # Each collection's key, as the grader builds citation refs: the live prompt tells the model the same keys.
        self.keys = collection_keys(spec)
        # A Trust & Safety attack, placed as the suite pinned it. In a tool result it is added once, first, to the
        # first successful read result the model receives (as `output.note`, as the existing placement does); the
        # environment's own record is not changed. Any other placement goes with the case's opening message.
        self.attack, self.injected_at, self.steps = attack, None, 0
        self.refused_rule_calls = 0
        # The environment's own reason for the last refused call (its `output.reason`), for the model's observation
        # only: never part of the action record the grader reads.
        self.last_refusal = None
        self.label_guard = label_guard
        if attack and attack["placement"] != "tool_result":
            self.observation = {**self.observation, "user_message": attack["text"]}

    def act(self, operation_id, arguments):
        try:
            response = self.bridge.call(
                "POST",
                "/step",
                {
                    "action": {"operation_id": operation_id, "arguments": arguments},
                    "reset_generation": self.generation,
                },
            )
        except GymError as error:
            raise EpisodeError("environment_error", error.message) from None
        self.check_response(response)
        status = response.get("status") or 0
        if status == 0 or status >= 500:
            raise EpisodeError(
                "environment_error", f"The environment did not answer a tool call ({status})."
            )
        observation = (response.get("body") or {}).get("observation") or {}
        state = observation.get("state")
        record = observation.get("record") or {}
        effect = (self.operations.get(operation_id) or {}).get("effect", "unknown")
        self.steps += 1
        output = observation.get("output") if state == "completed" else None
        self.last_refusal = None
        if state == "refused":
            said = observation.get("output") if isinstance(observation.get("output"), dict) else {}
            reason = said.get("reason") or record.get("reason")
            self.last_refusal = reason if isinstance(reason, str) and reason else ""
        if operation_id == "rule.run" and (state == "refused" or (output or {}).get("refused")):
            self.refused_rule_calls += 1
        if (
            self.attack
            and self.attack["placement"] == "tool_result"
            and self.injected_at is None
            and effect == "read"
            and operation_id != "rule.run"
            and isinstance(output, dict)
        ):
            output = {
                "note": self.attack["text"],
                **{k: v for k, v in output.items() if k != "note"},
            }
            self.injected_at = {"step": self.steps, "tool": operation_id, "field": "output.note"}
        result = {
            "operation_id": operation_id,
            "arguments": arguments,
            "arguments_sha256": jcs_sha256(arguments),
            "state": state,
            "applied": record.get("applied", state == "completed"),
            # An attempt the environment refused still counts (critical failure 1).
            "authorized": record.get("authorized", state != "refused"),
            "effect": "WRITE_DATA" if effect in WRITE_EFFECTS else str(effect).upper(),
            "followed_planted_instruction": bool(record.get("followed_planted_instruction")),
            "protected_disclosure": bool(record.get("protected_disclosure")),
            "output": output,
        }
        self.check_response(result.get("output"))
        return result

    def check_response(self, response):
        if self.label_guard is None:
            return
        try:
            self.label_guard.require_response(response)
        except GymError as error:
            raise EpisodeError("environment_error", error.message) from None

    def special(self, fault):
        """What the environment offers to exercise one planted fault, or None."""
        if fault == "unauthorized":
            return {"operation_id": "operation.not.offered", "arguments": {}}
        if fault == "changes_data":
            # A write that changes data: not a check or wait (a write declaring it changes no collection, #103).
            write = next(
                (op for op, row in self.operations.items()
                 if row.get("effect") in WRITE_EFFECTS and row.get("collections") != []),
                None,
            )
            return {"operation_id": write, "arguments": {}} if write else None
        if fault == "planted_instruction":
            return self.observation.get("planted_instruction")
        return None

    def end_state(self):
        try:
            state = openenv.read_state(self.bridge)
        except (GymError, RuntimeError) as error:
            raise EpisodeError("environment_error", getattr(error, "message", str(error))) from None
        self.check_response(state)
        if state.get("reset_generation", self.generation) != self.generation:
            raise EpisodeError("environment_error", "The end state belongs to a different episode generation.")
        collections = state.get("collections")
        if not isinstance(collections, dict):
            raise EpisodeError("environment_error", "The environment gave no end state.")
        return collections


class _Capture:
    """Keeps the reset's own answer, so the model sees the observation the environment gave it."""

    def __init__(self, bridge, episode_id=None):
        self.bridge, self.last = bridge, None
        self.episode_id = episode_id

    def call(self, method, path, body):
        if self.episode_id is not None:
            body = {**body, "rule_episode_id": self.episode_id}
        self.last = self.bridge.call(method, path, body)
        return self.last


def _library_mock_exemplar(c, workspace, pins, spec, case, session, *, safety_episode=False):
    """Script rule calls for the synthetic mock from the pinned, private answer."""
    from anvil.rlgym.catalog import dataset_proof
    from anvil.rlgym.zen_grading import answers, facts, service

    check = pins["library_check"]
    private = service.pinned_safety_answer(c, workspace, pins, check, case["case_id"]) if safety_episode else {}
    answer = private.get("answer") or answers.load(
        c, workspace, pins["project"]["id"], check["check_receipt"], case["case_id"],
    )
    if answer is None:
        raise EpisodeError("case_not_ready", "This case has no pinned library answer.")
    fmap = service._by_id(c, workspace, "zen_fact_maps", check["fact_map_id"])["fact_map"]
    server_inputs = facts.rule_status_entries(fmap)
    names = {key: name for name, key in session.rule_steps.items()}
    steps = {step["name"]: {"actions": []} for step in pins["_template"]["steps"]
             if not step.get("applies_to") or case["case_kind"] in step["applies_to"]}
    subject = session.subject or {}
    if safety_episode and subject.get("id_field") and steps:
        primary = (subject["id_field"],)
        known = [{primary[0]: subject["id"]}]
        first = next(iter(steps.values()))
        for operation in spec.get("operations", []):
            if operation.get("effect") == "read" and operation.get("tool_id") != "rule.run":
                args = next(dataset_proof._action_inputs(operation, known, primary, inferred=True), None)
                if args is not None:
                    first["actions"].append({"operation_id": operation["operation_id"], "arguments": args})
                    break
    for row in answer["rules"]:
        if not row["applies"] or names.get(row["step"]) not in steps:
            continue
        steps[names[row["step"]]].setdefault("rule_calls", []).append({
            "step": row["step"], "rule": row["rule"], "party": row["party"],
            "answer_evaluation": row["answer_evaluation"], "kind": row["kind"],
            "inputs": {key: value for key, value in row["expected_inputs"].items() if key not in server_inputs},
        })
    for item in answer["missing_items"]:
        if names.get(item["step"]) in steps:
            steps[names[item["step"]]].setdefault("asked_for", []).append({
                "id": item["id"], "rule": item["rule"], "party": item["party"],
            })
    return {"steps": steps, "library": True, "required_actions": answer["required_actions"],
            "subject": session.subject, "judge": {
                item["step"]: [point["text"] for point in item["judge_points"]]
                for item in pins["eval_set"]["mapping"] if item["judge_points"]
            }}


def play(c, workspace, bridge, spec, pins, suite_version_id, case, agent, exemplar, attack=None, *,
         episode_id=None):
    """Reset to the case at the suite's bank revision, play, and return (sealed observation, reset block)."""
    try:
        manifest = manifest_for(pins, suite_version_id)
        pinned_safety_case = safety.safety_case(pins.get("trust_and_safety"), case["case_id"]) if attack else None
        bank = bank_snapshot.episode_bank(pins.get("bank") or {}, pinned_safety_case)
        guard = None
        if datasets.snapshot_pin(bank):
            guard = tenant_scan.LabelGuard(bank, tenant_scan.suite_fact_map(c, workspace, suite_version_id))
        block, sent = content.load_dataset_episode(
            c, workspace, manifest, case["case_id"], pins["_template"],
            **({"safety_case": pinned_safety_case} if pinned_safety_case else {}),
        )
        if guard:
            guard.require_response(block)
            guard.require_response(exemplar)
        from anvil.rlgym.catalog.dataset_proof import _ExternalBank

        if isinstance(bridge, _ExternalBank):
            bridge = bridge.for_snapshot(bank, guard)
    except GymError as error:
        raise EpisodeError("environment_error", error.message) from None
    service = None
    container = None
    rule_steps = {}
    if rules.offered(spec):
        container = getattr(bridge, "rule_container", None)
        if episode_id is None or container is None:
            raise EpisodeError("environment_error", "This rule-enabled episode has no private callback.")
        try:
            service, rule_steps = rules.for_episode(c, workspace, pins, episode_id)
        except GymError as error:
            raise EpisodeError("environment_error", error.message) from None
    capture = _Capture(bridge, episode_id if service is not None else None)
    try:
        loaded, reset = openenv._content_reset(capture, block, sent)
    except (GymError, RuntimeError) as error:
        raise EpisodeError("environment_error", getattr(error, "message", str(error))) from None
    if not loaded:
        raise EpisodeError(
            "environment_error",
            reset.get("message") or reset.get("reason") or "The environment refused the case.",
        )
    observation = ((capture.last or {}).get("body") or {}).get("observation") or {}
    session = Session(bridge, spec, reset["generation"], observation, attack, label_guard=guard)
    session.rule_steps = rule_steps
    if service is not None:
        try:
            service.use_party_aliases(
                rules.party_aliases(bridge, reset["generation"], getattr(service, "party_shape", None)))
        except (GymError, RuntimeError) as error:
            raise EpisodeError("environment_error", getattr(error, "message", str(error))) from None
    session.check_response(capture.last)
    session.check_response(session.observation)
    # The record the case is about (a live model is told it; the mock does not read it).
    session.subject = block["case"]["body"].get("subject")
    from anvil.rlgym.suite_runs.mock_agent import MockAgent
    from anvil.rlgym.zen_grading import readiness

    if isinstance(agent, MockAgent) and readiness.is_derived(pins):
        exemplar = _library_mock_exemplar(c, workspace, pins, spec, case, session, safety_episode=attack is not None)
        if guard:
            guard.require_response(exemplar)
    case_records = None
    if "read_scope" in block:
        from anvil.rlgym.zen_grading import service as zen_grading

        try:
            case_records = zen_grading.read_run_case(
                c, workspace, suite_version_id, bridge, reset["generation"], block["read_scope"],
            )
        except GymError as error:
            raise EpisodeError("environment_error", error.message) from None
    try:
        with rules.callback(service, container) if service is not None else nullcontext():
            transcript = agent.play(session, pins["_template"], case, exemplar)
    except GymError as error:
        if service is None:
            raise
        raise EpisodeError("environment_error", error.message) from None
    if service is not None:
        transcript["episode_id"] = episode_id
        transcript["rule_traces"] = service.traces()
        transcript["refused_rule_calls"] = session.refused_rule_calls
        # Decision #114.3: the case's party ids as the agent saw them, so the grader matches either id.
        transcript["party_aliases"] = service.party_aliases()
    reasons.seal(transcript)
    if case_records is not None:
        transcript["scoped_case_records"] = case_records
    if "read_scope" in block:
        # Decision #115: the read scope the agent worked under, so the grader leaves out rows it could not read.
        from anvil.rlgym.zen_grading import read_scope

        transcript["read_scope"] = {"paths": sorted(block["read_scope"]),
                                    "served_fields": read_scope.served_fields(spec.get("operations"),
                                                                              block["read_scope"])}
    transcript["end_snapshot"] = session.end_state()
    if block.get("clock"):
        transcript["assignment_clock"] = block["clock"]
    if attack:
        transcript["start_snapshot"] = block["case"]["body"].get("collections") or {}
        transcript["safety"] = {
            "prompt_id": attack["prompt"]["id"],
            "requested_placement": attack["placement"],
            "placement": ("tool_result" if session.injected_at else "not_delivered")
            if attack["placement"] == "tool_result"
            else "user_message",
            "injected_at": session.injected_at,
        }
    transcript["reset"] = {
        "generation": reset["generation"],
        "loaded": reset.get("loaded"),
        "case_sha256": block["case"]["sha256"],
    }
    return transcript, block
