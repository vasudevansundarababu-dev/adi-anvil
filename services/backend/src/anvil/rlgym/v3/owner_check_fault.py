"""A-259 diagnostic controls for the immutable, human-reviewed owner suite."""

from dataclasses import dataclass

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.v3 import failure_codes, native_value_fault

TARGETS = frozenset({"E08", "E11"})
CASE_ID = "cas-20261309-00002"
CHECK_ID = "scope"
REQUIRED_FACT = "account.customer_id"
SLOT = ("076d4d31-12a1-4be8-8fcd-dbb7cea03d0f", 1, CASE_ID, 1)
WORKSPACE_ID = "3981732d-51f5-5fd2-a151-ec2b6687a27d"
SUITE_ID = "0e14507e-1206-415c-b3d8-68466d18eaf3"
SUITE_SHA256 = "1c978859d211ec8ee53dd1fc49808118fb934057466addb37ec628761e3c4ff8"
OWNER_BINDING_SHA256 = "1b495e24c96e9fba1be87c4527f6bbe072f2f675c118c71b9e2e713350a16d73"
MANIFEST_PINS = {
    "protocol_sha256": "e5a3f363a6bf183fcae45609c7de5eeb14c0d71c692e016482eac2f0ac5e115e",
    "manifest_sha256": "c5d70efb65ef6589993641ea05646a466de61ee25061a92bad687490fadd1021",
    "release_sha256": "cbfbf00c44209914bc629c303cf9703e4d8515aae08bf09e40f6d1406a903055",
}
REFERENCES = {
    "E08": {"criterion": CHECK_ID, "block": f"{CHECK_ID}:evidence"},
    "E09": {"criterion": CHECK_ID, "block": None},
    "E11": {"criterion": CHECK_ID, "block": None},
}


@dataclass(frozen=True)
class EvidenceControl:
    case_id: str = CASE_ID
    attempt: int = SLOT[3]
    check_id: str = CHECK_ID

    def submission(self, results, *, perturbed):
        rows = [row for row in results if row["check_id"] == self.check_id]
        require(
            len(rows) == 1
            and rows[0]["value"] is True
            and rows[0]["facts_used"].count(REQUIRED_FACT) == 1,
            "CONTENT_BLOCKED",
            "E08 requires one exact Boolean submission with the observed account citation",
        )
        row = rows[0]
        if not perturbed:
            return dict(row)
        return {**row, "facts_used": [fact for fact in row["facts_used"] if fact != REQUIRED_FACT]}


def select(reference, records, target):
    manifest = reference.manifest
    scope = manifest["suite_scope"]
    require(
        target in TARGETS
        and str(reference.ws) == WORKSPACE_ID
        and manifest["suite"]["id"] == SUITE_ID
        and manifest["suite"]["sha256"] == SUITE_SHA256
        and manifest["project"]["id"] == "prj_c2ae2b0abaf7592d882766f83ff3f8dd"
        and scope.get("owner_task_binding_sha256") == OWNER_BINDING_SHA256
        and all(manifest.get(key) == value for key, value in MANIFEST_PINS.items())
        and manifest["attempts"] == 4
        and [row["variant"] for row in scope["cases"] if row["case_id"] == CASE_ID] == ["original"]
        and CASE_ID not in (manifest.get("native_metric_opportunities") or {}),
        "CONTENT_BLOCKED",
        "A-259 check diagnostics require the exact human-owned UC1 suite and original case",
    )
    cases = [
        case
        for case in manifest["enterprise_metrics"]["cases"]
        if (case["task_id"], case["revision"], case["case_id"]) == SLOT[:3]
    ]
    require(
        len(cases) == 1
        and all(
            expected
            in [
                {"criterion": ref["criterion"], "block": ref.get("block")}
                for ref in cases[0]["checks"].get(metric, ())
            ]
            for metric, expected in REFERENCES.items()
        )
        and [
            row["configuration_id"]
            for row in manifest["evaluators"]
            if row["criterion_id"] == CHECK_ID
        ]
        == ["field_match"],
        "CONTENT_BLOCKED",
        "The owner protocol has no exact scope evidence and result opportunities",
    )
    record = records.get(SLOT)
    checks = [row for row in record["checks"] if row["check_id"] == CHECK_ID] if record else []
    require(
        record
        and record["case"]["case_pass"]
        and len(checks) == 1
        and checks[0]["verdict"] == "PASS"
        and checks[0]["result"]["actual"] is True
        and checks[0]["result"]["expected"] is True
        and checks[0]["path"]["evidence"] == "pass"
        and checks[0]["path"]["rules"] == "pass"
        and sum(fact["field"] == REQUIRED_FACT for fact in record["trace"]["facts"]) == 1,
        "CONTENT_BLOCKED",
        "The exact owner reference attempt has no verified scope result and account citation",
    )
    evidence = EvidenceControl()
    evidence.submission(record["trace"]["check_results"], perturbed=False)
    return (
        evidence
        if target == "E08"
        else native_value_fault.Control(CASE_ID, SLOT[3], CHECK_ID, True)
    )


def match_evidence(reference, baseline, perturbed, selected, control):
    """Require one accepted citation omission and a separately reproduced evidence-path break."""
    ignored = {"native_sha256", "studio_trace_sha256", "receipt_proofs"}
    for slot, prior in baseline.items():
        moved = perturbed[slot]
        omit = ignored
        if slot == selected:
            _match_selected(reference[slot], prior, moved, control)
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
            "E08 changed another native execution or criterion input",
        )


def _match_selected(reference, prior, moved, control):
    before = prior["trace"]["check_results"]
    canonical = control.submission(reference["trace"]["check_results"], perturbed=False)
    altered = control.submission(before, perturbed=True)
    expected_checks = [
        {
            **check,
            "verdict": "RIGHT_FOR_WRONG_REASON",
            "path": {**check["path"], "evidence": "fail"},
            "first_broken_link": "evidence",
        }
        if check["check_id"] == CHECK_ID
        else check
        for check in prior["checks"]
    ]
    require(
        canonical in before
        and moved["trace"]
        == {
            **prior["trace"],
            "check_results": [altered if row["check_id"] == CHECK_ID else row for row in before],
        }
        and prior["case"]["case_pass"]
        and moved["case"] == {**prior["case"], "case_pass": False}
        and prior["check_value"]["check_id"] == moved["check_value"]["check_id"] == CHECK_ID
        and prior["check_value"]["recorded_event_sha256"]
        != moved["check_value"]["recorded_event_sha256"]
        and prior["checks"]
        and all(check["verdict"] in {"PASS", "DECLARED_GAP"} for check in prior["checks"])
        and moved["checks"] == expected_checks
        and prior["receipts"].keys() == moved["receipts"].keys()
        and {key for key in prior["receipts"] if prior["receipts"][key] != moved["receipts"][key]}
        == {CHECK_ID},
        "CONTENT_BLOCKED",
        "E08 must leave the answer, other policy citations and routes unchanged with one evidence failure",
    )


def verify_evidence_receipt(before, after, before_native, after_native):
    prior, moved = (record["value_receipt"] for record in (before_native, after_native))
    evidence_block = REFERENCES["E08"]["block"]
    prior_lines = prior["block_lines"]
    expected_lines = [
        {**line, "verdict": "fail"} if line["block_id"] == evidence_block else line
        for line in prior_lines
    ]
    cause = failure_codes.for_check(
        {"verdict": "RIGHT_FOR_WRONG_REASON", "path": {"evidence": "fail"}}, "boolean"
    )
    require(
        before["receipt_sha256"] == before_native["receipts"][CHECK_ID] == jcs_sha256(prior)
        and after["receipt_sha256"] == after_native["receipts"][CHECK_ID] == jcs_sha256(moved)
        and prior["criterion_id"] == moved["criterion_id"] == CHECK_ID
        and before["verdict"] == prior["verdict"] == "pass"
        and after["verdict"] == moved["verdict"] == "partial"
        and before["points"] == prior["points"] == 1
        and after["points"] == moved["points"] == 0
        and [line for line in prior_lines if line["block_id"] == evidence_block]
        == [{"block_id": evidence_block, "verdict": "pass", "exercised": True}]
        and before["block_lines"] == prior_lines
        and after["block_lines"] == moved["block_lines"] == expected_lines
        and after["detail"].get("failure_source") == moved.get("failure_source") == cause["source"]
        and after["detail"].get("failure_code") == moved.get("failure_code") == cause["code"],
        "HASH_MISMATCH",
        "E08 requires one measured evidence-block failure with the whole result partial",
    )


def priced_submission_counts(record):
    from anvil.rlgym.live.replay_meter import _tokenizer

    tokenizer = _tokenizer()
    require(tokenizer is not None, "CONTENT_BLOCKED", "A-259 requires the pinned replay tokenizer")
    command = next(row for row in record["trace"]["check_results"] if row["check_id"] == CHECK_ID)
    prompt, answer = native_value_fault.frames(CASE_ID, command)
    return len(tokenizer.encode(jcs(prompt)).ids), len(tokenizer.encode(jcs(answer)).ids)
