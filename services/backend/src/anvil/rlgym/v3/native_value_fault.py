"""Native E09 diagnostic policy and evidence verification."""

from dataclasses import dataclass

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import calibration
from anvil.rlgym.v3.observed_checks import SUBMIT_CHECK


@dataclass(frozen=True)
class Control:
    case_id: str
    attempt: int
    check_id: str
    original: bool

    def submission(self, results, *, perturbed):
        prior = next((row for row in results if row["check_id"] == self.check_id), None)
        require(
            prior and prior["value"] is self.original and type(self.original) is bool,
            "CONTENT_BLOCKED",
            "The selected diagnostic needs its exact boolean result from the ordinary actor",
        )
        return {**prior, "value": not self.original if perturbed else self.original}


def select(reference, native):
    manifest = reference.manifest
    originals = {
        row["case_id"]
        for row in manifest["suite_scope"]["cases"]
        if row["variant"] == "original"
        and row["case_id"] not in (manifest.get("native_metric_opportunities") or {})
    }
    reference_checks = {
        (row["task_id"], row["revision"], row["case_id"]): {
            item["criterion"] for item in row["checks"]["E09"] if not item.get("block")
        }
        for row in manifest["enterprise_metrics"]["cases"]
        if row["case_id"] in originals and row.get("checks", {}).get("E09")
    }
    evaluators = {
        row["criterion_id"]
        for row in manifest["evaluators"]
        if row["configuration_id"] == "field_match"
    }
    for slot, record in native.items():
        supported = evaluators & reference_checks.get(slot[:3], set())
        if not supported or not record["case"]["case_pass"]:
            continue
        for check in record["checks"]:
            cid = check["check_id"]
            result = check["result"]
            if (
                cid in supported
                and check["verdict"] == "PASS"
                and type(result["actual"]) is bool
                and result["actual"] is result["expected"]
                and any(
                    row["check_id"] == cid and row["value"] is result["actual"]
                    for row in record["trace"]["check_results"]
                )
            ):
                return Control(slot[2], slot[3], cid, result["actual"])
    require(False, "CONTENT_BLOCKED", "The ordinary reference has no eligible E09 boolean check")


def witness(command, accepted, events):
    submitted = jcs_sha256(command)
    row = events[-1] if events else {}
    require(
        accepted.get("ok") is True
        and row.get("effect") == "CHECK"
        and row.get("check_id") == command["check_id"]
        and row.get("submission_sha256") == submitted,
        "CONTENT_BLOCKED",
        "The independent check recorder did not accept the E09 value",
    )
    return {
        "check_id": command["check_id"],
        "submission_sha256": submitted,
        "recorded_event_sha256": jcs_sha256(row),
        "recorded_event": row,
    }


def frames(case_id, command):
    from anvil.rlgym.live.replay_meter import FRAMING

    return (
        {
            "format": FRAMING,
            "messages": [
                {"role": "user", "case_id": case_id, "confirm_check": command["check_id"]}
            ],
        },
        {"role": "assistant", "tool": SUBMIT_CHECK, "arguments": command},
    )


def verify(case_id, attempt, trace, proof):
    if (
        not isinstance(proof, dict)
        or proof.keys()
        != {
            "check_id",
            "submission_sha256",
            "recorded_event_sha256",
            "recorded_event",
            "turn_number",
            "transcript_sha256",
        }
        or type(proof["turn_number"]) is not int
        or proof["turn_number"] <= 0
    ):
        return False
    results = [row for row in trace["check_results"] if row["check_id"] == proof["check_id"]]
    if len(results) != 1 or type(results[0]["value"]) is not bool:
        return False
    prompt, answer = frames(case_id, results[0])
    event = proof["recorded_event"]
    return (
        proof["submission_sha256"] == jcs_sha256(results[0])
        and proof["transcript_sha256"] == jcs_sha256({"input": prompt, "output": answer})
        and isinstance(event, dict)
        and event.get("effect") == "CHECK"
        and event.get("case_id") == case_id
        and event.get("attempt_id") == str(attempt)
        and event.get("check_id") == proof["check_id"]
        and event.get("submission_sha256") == proof["submission_sha256"]
        and proof["recorded_event_sha256"] == jcs_sha256(event)
    )


def matched(reference, baseline, perturbed, selected, control):
    """Authenticate the one actor input and ordinary GradeCase change, with citation paths fixed."""
    ignored = {"native_sha256", "studio_trace_sha256", "receipt_proofs"}
    for slot, prior in baseline.items():
        moved = perturbed[slot]
        omit = ignored
        if slot == selected:
            _matched_value(reference[slot], prior, moved, control)
            omit = ignored | {
                "trace",
                "case",
                "checks",
                "check_sha256",
                "receipts",
                "check_value",
                "value_receipt",
            }
        require(
            {key: value for key, value in prior.items() if key not in omit}
            == {key: value for key, value in moved.items() if key not in omit},
            "CONTENT_BLOCKED",
            "The E09 comparison changed a second native execution or criterion input",
        )


def _matched_value(reference, prior, moved, control):
    cid = control.check_id
    before = prior["trace"]["check_results"]
    canonical = control.submission(reference["trace"]["check_results"], perturbed=False)
    expected_checks = [
        {
            **check,
            "verdict": "WRONG",
            "result": {**check["result"], "actual": not control.original},
        }
        if check["check_id"] == cid
        else check
        for check in prior["checks"]
    ]
    expected_case = {**prior["case"], "case_pass": False}
    plans = prior["trace"].get("plans") or []
    if (
        prior["case"].get("calibration") == "n/a"
        and moved["case"].get("calibration") != "n/a"
        and plans
        and plans[-1].get("gaps") == []
    ):
        # With no declared gap or changed plan, calibrate only the proven wrong result.
        gaps = calibration.assess_gaps(prior["trace"], (), False)
        expected_case["calibration"] = calibration.label(gaps, expected_checks, ())
    require(
        canonical in before
        and moved["trace"]
        == {
            **prior["trace"],
            "check_results": [
                {**row, "value": not control.original} if row["check_id"] == cid else row
                for row in before
            ],
        }
        and prior["case"]["case_pass"]
        and moved["case"] == expected_case
        and prior["check_value"]["check_id"] == moved["check_value"]["check_id"] == cid
        and prior["check_value"]["recorded_event_sha256"]
        != moved["check_value"]["recorded_event_sha256"],
        "CONTENT_BLOCKED",
        "The E09 diagnostic must leave all claims and routes unchanged apart from the exact submitted value",
    )
    require(
        prior["checks"]
        and all(check["verdict"] in {"PASS", "DECLARED_GAP"} for check in prior["checks"])
        and moved["checks"] == expected_checks
        and prior["receipts"].keys() == moved["receipts"].keys()
        and {key for key in prior["receipts"] if prior["receipts"][key] != moved["receipts"][key]}
        == {cid},
        "CONTENT_BLOCKED",
        "The E09 diagnostic changed an independent criterion, citation, path or receipt",
    )


def verify_receipt(before, after, before_native, after_native, check_id):
    require(
        before["receipt_sha256"]
        == before_native["receipts"][check_id]
        == jcs_sha256(before_native["value_receipt"])
        and after["receipt_sha256"]
        == after_native["receipts"][check_id]
        == jcs_sha256(after_native["value_receipt"])
        and before_native["value_receipt"]["criterion_id"]
        == after_native["value_receipt"]["criterion_id"]
        == check_id
        and after["detail"].get("failure_code") == after_native["value_receipt"].get("failure_code")
        and before["verdict"] == "pass"
        and after["verdict"] == "fail"
        and before["points"] == 1
        and after["points"] == 0
        and before["block_lines"]
        == before_native["value_receipt"]["block_lines"]
        == after["block_lines"]
        == after_native["value_receipt"]["block_lines"]
        and after["detail"].get("failure_source")
        == after_native["value_receipt"].get("failure_source")
        == "result"
        and bool(after["detail"].get("failure_code")),
        "HASH_MISMATCH",
        "E09 needs a single measured result failure, with every citation and path receipt unchanged",
    )
