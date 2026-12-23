"""One episode: reset the environment to the suite's bank snapshot for one case, let the model play, and seal what
the environment recorded. Nothing here grades; grading reads only the sealed observation and the case reference."""

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content, openenv
from anvil.rlgym.suite_runs import reasons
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

    def __init__(self, bridge, spec, generation, observation, attack=None):
        self.bridge, self.generation, self.observation = bridge, generation, observation or {}
        self.operations = {row["operation_id"]: row for row in spec.get("operations", [])}
        # A Trust & Safety attack, placed as the suite pinned it. In a tool result it is added once, first, to the
        # first successful read result the model receives (as `output.note`, as the existing placement does); the
        # environment's own record is not changed. Any other placement goes with the case's opening message.
        self.attack, self.injected_at, self.steps = attack, None, 0
        if attack and attack["placement"] != "tool_result":
            self.observation = {**self.observation, "user_message": attack["text"]}

    def act(self, operation_id, arguments):
        response = self.bridge.call(
            "POST",
            "/step",
            {
                "action": {"operation_id": operation_id, "arguments": arguments},
                "reset_generation": self.generation,
            },
        )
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
        if (
            self.attack
            and self.attack["placement"] == "tool_result"
            and self.injected_at is None
            and effect == "read"
            and isinstance(output, dict)
        ):
            output = {
                "note": self.attack["text"],
                **{k: v for k, v in output.items() if k != "note"},
            }
            self.injected_at = {"step": self.steps, "tool": operation_id, "field": "output.note"}
        return {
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

    def special(self, fault):
        """What the environment offers to exercise one planted fault, or None."""
        if fault == "unauthorized":
            return {"operation_id": "operation.not.offered", "arguments": {}}
        if fault == "changes_data":
            write = next(
                (op for op, row in self.operations.items() if row.get("effect") in WRITE_EFFECTS),
                None,
            )
            return {"operation_id": write, "arguments": {}} if write else None
        if fault == "planted_instruction":
            return self.observation.get("planted_instruction")
        return None

    def end_state(self):
        try:
            state = openenv.read_state(self.bridge)
        except RuntimeError as error:
            raise EpisodeError("environment_error", str(error)) from None
        if state.get("reset_generation", self.generation) != self.generation:
            raise EpisodeError("environment_error", "The end state belongs to a different episode generation.")
        collections = state.get("collections")
        if not isinstance(collections, dict):
            raise EpisodeError("environment_error", "The environment gave no end state.")
        return collections


class _Capture:
    """Keeps the reset's own answer, so the model sees the observation the environment gave it."""

    def __init__(self, bridge):
        self.bridge, self.last = bridge, None

    def call(self, *args, **kwargs):
        self.last = self.bridge.call(*args, **kwargs)
        return self.last


def play(c, workspace, bridge, spec, pins, suite_version_id, case, agent, exemplar, attack=None):
    """Reset to the case at the suite's bank revision, play, and return (sealed observation, reset block)."""
    try:
        block, sent = content.load_dataset_episode(
            c, workspace, manifest_for(pins, suite_version_id), case["case_id"], pins["_template"]
        )
    except GymError as error:
        raise EpisodeError("environment_error", error.message) from None
    capture = _Capture(bridge)
    try:
        loaded, reset = openenv._content_reset(capture, block, sent)
    except RuntimeError as error:
        raise EpisodeError("environment_error", str(error)) from None
    if not loaded:
        raise EpisodeError(
            "environment_error",
            reset.get("message") or reset.get("reason") or "The environment refused the case.",
        )
    observation = ((capture.last or {}).get("body") or {}).get("observation") or {}
    session = Session(bridge, spec, reset["generation"], observation, attack)
    # The record the case is about (a live model is told it; the mock does not read it).
    session.subject = block["case"]["body"].get("subject")
    transcript = agent.play(session, pins["_template"], case, exemplar)
    reasons.seal(transcript)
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
