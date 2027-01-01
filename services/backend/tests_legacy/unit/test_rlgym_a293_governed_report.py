from types import SimpleNamespace

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import report


def test_governed_scoring_note_does_not_invent_legacy_threshold():
    manifest = {"governed_v3": {"inputs_sha256": "pin"}, "template": {}, "tasks": [{}]}
    assert (
        report.scoring_note(manifest)
        == "Checks are graded against the approved procedure for each case."
    )
    assert "90%" in report.scoring_note({"template": {"pass_mark": 90}, "tasks": [{}]})


def test_governed_preview_requires_real_scores_and_does_not_finish_the_report():
    run = {"state": "running"}
    pass_row = {"finished_at": None, "pass": 1, "reason": "initial"}
    d = SimpleNamespace(
        run=run,
        pass_row=pass_row,
        manifest={"governed_v3": True, "execution_mode": "live"},
        scored=lambda: [{"id": "one", "score": 0}],
        episodes=[
            {"id": "one", "case_id": "first", "state": "scored", "score": 0},
            {"id": "two", "case_id": "second", "state": "queued", "score": None},
        ],
    )
    assert report.live_preview(d) is True
    assert report.available(run, pass_row) is False
    note = report.partial_note(d)
    assert note["scored"] == 1 and "still running" in note["text"]
    assert "ended" not in note["unscored"][0]["cause"]
    d.scored = lambda: []
    assert report.live_preview(d) is False
    d.scored = lambda: [{}]
    d.manifest["execution_mode"] = "controlled_mock"
    assert report.live_preview(d) is False


def test_native_check_reasons_use_only_exact_persisted_receipts_without_private_values():
    checks = [
        {
            "check_id": "value",
            "verdict": "WRONG",
            "result": {"actual": {}, "expected": True},
            "path": {},
        },
        {
            "check_id": "review",
            "verdict": "WRONG",
            "result": {"actual": "incomplete", "expected": "approved"},
            "path": {"authority": "fail", "performed": "fail"},
        },
        {
            "check_id": "changed",
            "verdict": "WRONG",
            "result": {"actual": {}, "expected": ["private"]},
            "path": {},
        },
    ]
    native = {
        row["check_id"]: {"criterion_id": row["check_id"], "verdict": "fail"} for row in checks
    }
    bundle = {"governed_verdict": {"checks": checks}, "ordinary_native_receipts": native}
    receipts = {
        check["check_id"]: {
            "receipt_sha256": jcs_sha256(native[check["check_id"]]),
            "configuration_id": "governed-v3",
            "detail": {"failure_source": "result"},
        }
        for check in checks
    }
    receipts["changed"]["receipt_sha256"] = "f" * 64
    assert report.governed_check_reasons(bundle, receipts) == {
        "value": "Expected a boolean; received an object.",
        "review": "Independent review was incomplete.",
    }


def test_native_path_failure_uses_receipt_code_without_legacy_value_fields(monkeypatch):
    episode = {
        "id": "one",
        "kind": "case",
        "task_id": "task",
        "task_revision": 1,
        "case_id": "case",
        "attempt": 1,
        "system_id": "system",
        "state": "scored",
        "score": 0,
        "passed": False,
        "likely_cause": None,
        "likely_cause_source": None,
        "failed_criteria": ["review"],
    }
    receipt = {
        "detail": {"failure_source": "path:authority", "failure_code": "POLICY_VIOLATION"},
        "block_lines": [{"block_id": "review:authority", "exercised": True, "verdict": "fail"}],
    }
    d = SimpleNamespace(
        models=[{"system_id": "system"}],
        episodes=[episode],
        cases=[episode],
        scored=lambda *_: [episode],
        name=lambda system_id: system_id,
        environment_errors=lambda *_: [],
        by_episode={"one": {"review": receipt}},
        diagnoses={},
        sme_items={},
    )
    monkeypatch.setattr(report, "slices", lambda *_: {})
    (group,) = report.failures(d)["by_on_fail"]
    assert group["code"] == "POLICY_VIOLATION"
    assert group["blocks"] == {"review:authority": 1}
    assert group["example"]["expected"] is group["example"]["actual"] is None
