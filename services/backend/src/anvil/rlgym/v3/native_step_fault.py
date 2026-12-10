"""Evidence rules for a single additional native read in an E14 diagnostic."""

import re
from fractions import Fraction

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

_SHA = re.compile(r"[a-f0-9]{64}")


def capture(prior, repeat, before, after, identity):
    observed = repeat["observed"]
    state = before.get("state_sha256")
    require(
        prior["effect"] == repeat["effect"] == "READ"
        and prior["successful"]
        and repeat["logical_action"] == prior["action"]
        and repeat["operation_id"] == prior["operation_id"]
        and repeat["arguments"] == prior["arguments"]
        and repeat["facts"] == prior["facts"]
        and observed.get("ok") is True
        and observed.get("output") == prior["output"]
        and observed.get("studio_trace_identity") == identity
        and type(observed.get("sequence")) is int
        and observed["sequence"] > prior["sequence"]
        and isinstance(state, str)
        and _SHA.fullmatch(state)
        and state == after.get("state_sha256")
        and before.get("reset_generation")
        == after.get("reset_generation")
        == identity["reset_generation"],
        "CONTENT_BLOCKED",
        "The diagnostic read must repeat a verified native observation with unchanged state",
    )
    return {
        "action_id": prior["action"],
        "operation_id": repeat["operation_id"],
        "prior_sequence": prior["sequence"],
        "read_sequence": observed["sequence"],
        "arguments_sha256": jcs_sha256(repeat["arguments"]),
        "output_sha256": jcs_sha256(observed["output"]),
        "state_sha256": state,
    }


def verify(witness, calls, trace):
    """Rejoin the read receipt to its physical argument/output hashes and exact trace call."""
    if not isinstance(witness, dict):
        return False
    identity = {row.get("sequence"): row for row in calls}
    sequence = witness.get("read_sequence")
    prior = witness.get("prior_sequence")
    if (
        type(sequence) is not int
        or type(prior) is not int
        or sequence <= prior
        or not isinstance(witness.get("state_sha256"), str)
        or not _SHA.fullmatch(witness["state_sha256"])
        or not isinstance(witness.get("action_id"), str)
        or not witness["action_id"]
    ):
        return False
    terminal = trace["calls"][-1] if trace["calls"] else {}
    return (
        terminal.get("call_id") == f"native-{sequence}"
        and terminal.get("effect") == "READ"
        and terminal.get("tool") == witness.get("operation_id")
        and jcs_sha256(terminal.get("args")) == witness.get("arguments_sha256")
        and all(
            row.get("operation_id") == witness.get("operation_id")
            and row.get("arguments_sha256") == witness.get("arguments_sha256")
            and row.get("output_sha256") == witness.get("output_sha256")
            and row.get("state") == "completed"
            for row in (identity.get(prior, {}), identity.get(sequence, {}))
        )
    )


def compare_ratio(scope, baseline, perturbed, selected, before, after):
    references = {
        (row["task_id"], row["revision"], row["case_id"]): row.get("reference_steps")
        for row in scope
    }
    cohorts = []
    for side in (baseline, perturbed):
        ratios = {}
        for slot, row in side.items():
            nominal = references.get(slot[:3])
            steps = (row.get("metric_evidence") or {}).get("tool_steps")
            if nominal and row["case"]["case_pass"] and type(steps) is int and steps >= 0:
                ratios[slot] = Fraction(steps, nominal)
        cohorts.append(ratios)

    left, right = cohorts
    denominator = len(left)
    require(
        selected in left
        and left.keys() == right.keys()
        and [slot for slot in left if left[slot] != right[slot]] == [selected]
        and right[selected] - left[selected] == Fraction(1, references[selected[:3]])
        and before["status"] == after["status"] == "measured"
        and before["denominator"] == after["denominator"] == denominator,
        "CONTENT_BLOCKED",
        "E14 must move one successful attempt's exact eligible step ratios",
    )
    values = [sum(side.values()) / denominator for side in cohorts]
    require(
        all(
            cell["value"] == round(float(value), 4)
            for cell, value in zip((before, after), values, strict=True)
        ),
        "HASH_MISMATCH",
        "E14 disagrees with the exact eligible step ratios",
    )
    return dict(zip(("before", "after"), map(str, values), strict=True))


def matched(baseline, perturbed, selected):
    """Require one native READ and preserve all other evidence and the successful verdict."""
    ignore = {"native_sha256", "studio_trace_sha256", "receipt_proofs"}
    for slot, prior in baseline.items():
        later = perturbed[slot]
        ignored = ignore
        if slot == selected:
            step = later["step_read"]
            calls = prior["trace"]["calls"]
            earlier = next(
                (row for row in calls if row["call_id"] == f"native-{step['prior_sequence']}"),
                None,
            )
            appended = later["trace"]["calls"][-1]
            grade = prior["case"]
            plan = grade["plan"]
            adherence = plan["adherence"]
            metric = prior["metric_evidence"]
            require(
                earlier
                and earlier["effect"] == appended["effect"] == "READ"
                and earlier["tool"] == appended["tool"] == step["operation_id"]
                and earlier["args"] == appended["args"]
                and grade["case_pass"]
                and later["trace"] == {**prior["trace"], "calls": [*calls, appended]}
                and later["case"]
                == {
                    **grade,
                    "plan": {
                        **plan,
                        "adherence": {
                            **adherence,
                            "unplanned_reads": adherence["unplanned_reads"] + 1,
                        },
                    },
                }
                and later["metric_evidence"] == {**metric, "tool_steps": metric["tool_steps"] + 1},
                "CONTENT_BLOCKED",
                "E14 must preserve the exact successful plan and add only one read and tool step",
            )
            ignored = ignore | {"trace", "case", "metric_evidence", "step_read"}
        require(
            {k: v for k, v in prior.items() if k not in ignored}
            == {k: v for k, v in later.items() if k not in ignored},
            "CONTENT_BLOCKED",
            "The measured step control changed another execution or receipt",
        )
