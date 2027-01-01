from datetime import UTC, datetime
from html import escape
from types import SimpleNamespace

import pytest

from anvil.rlgym.results import trace_report
from anvil.rlgym.suite_runs import grading, pdf, report, service

BEFORE = datetime(2026, 12, 30, 12, tzinfo=UTC)
STARTED = datetime(2027, 1, 1, 12, tzinfo=UTC)
POINT = {"id": "R-CITE@2", "text": "Cite the rule <and> explain the decision."}


class Records:
    def __init__(self, *, reviewers=()):
        self.reviewers = reviewers

    def execute(self, sql, args):
        if "v4_case_reviews" in sql:
            return SimpleNamespace(fetchall=lambda: [])
        if "sme_review_items" in sql:
            assert args[1] == "run"
            return SimpleNamespace(fetchall=lambda: self.reviewers)
        if "judge_versions" in sql:
            assert args == ("workspace", "project", "pinned")
            return SimpleNamespace(
                fetchone=lambda: {
                    "id": "pinned",
                    "step": "Decide",
                    "version": 4,
                    "document": {"points": [POINT]},
                }
            )
        if "judge_approvals" in sql:
            assert args == ("workspace", "pinned", STARTED)
            return SimpleNamespace(
                fetchone=lambda: {
                    "actor_name": "Report Admin",
                    "created_at": BEFORE,
                    "receipt": {"google": {"calibration_id": "exam-google"}},
                }
            )
        if "judge_calibrations" in sql:
            assert args[:3] == (STARTED, "workspace", "pinned")
            family = args[3]
            good = family == "google"
            assert args[4] in (STARTED, "exam-google")
            return SimpleNamespace(
                fetchone=lambda: {
                    "set_version": 2,
                    "calibration_id": f"exam-{family}",
                    "passed": good,
                    "created_at": BEFORE,
                    "document": {
                        **({"writing": {"first_set_version": 2}} if family == "google" else {}),
                        "writer": {"provider": "writer", "model": f"writer-for-{family}-2"},
                        "items": [
                            {"item_id": "one", "split": "tuning"},
                            {"item_id": "two", "split": "exam"},
                        ],
                    },
                    "receipt": {
                        "judge": {"provider": family, "model": f"exact-{family}-3"},
                        "agreement_required": 0.95,
                        "match_threshold": 0.8,
                        **({"labels_differ_from_design": 1} if good else {}),
                        "points": {
                            POINT["id"]: {
                                "agree": int(good),
                                "total": 1,
                                "rate": int(good),
                                "ok": good,
                            }
                        },
                    },
                }
            )
        if "judge_labels" in sql:
            assert args[0] == "workspace"
            assert args[3:] == (2 if args[2] == "google" else 1, 2, ["one", "two"], BEFORE, args[2] != "google")
            return SimpleNamespace(
                fetchall=lambda: [{"labeller_name": "SME Reviewer", "labelled_at": BEFORE}]
            )
        raise AssertionError(sql)


@pytest.fixture
def build_report(monkeypatch):
    def build(mapping, judge, *, derived=False, steps=(), traces=(), gradings=(), reviewers=()):
        run = {
            "id": "run",
            "number": 8,
            "project_id": "project",
            "state": "graded",
            "attempts": 1,
            "created_at": STARTED,
            "started_by_name": "Admin",
            "judge": judge,
            "agent": {"model_id": "mock", "mode": "scripted"},
            "pins": {
                "project": {"id": "project"},
                "suite_version_id": "suite",
                "template": {},
                "environment": {"id": "env", "image_digest": "image"},
                "scoring_profile": "default@1",
                "eval_set": {
                    "id": "eval",
                    "sha256": "hash",
                    "mapping": mapping,
                    "source": "library" if derived else "legacy",
                },
                "dataset": {"version": 1, "sha256": "data-hash"},
                "cases": [],
                "bank": {},
                "_template": {"steps": []},
            },
        }
        monkeypatch.setattr(service, "_run", lambda *_: run)
        monkeypatch.setattr(service, "latest_gradings", lambda *_: gradings)
        monkeypatch.setattr(service, "step_rows", lambda *_: steps)
        monkeypatch.setattr(service, "set_aside", lambda *_: {})
        monkeypatch.setattr(service, "safety_outcomes", lambda *_: [])
        monkeypatch.setattr(report, "_proof", lambda *_: None)
        monkeypatch.setattr(trace_report, "load", lambda *_: traces)
        monkeypatch.setattr(trace_report, "extend", lambda view, _: view)
        monkeypatch.setattr(report.profile, "resolve", lambda _: report.profile.DEFAULT)
        return report.build(Records(reviewers=reviewers), "workspace", "run")

    return build


@pytest.mark.parametrize("derived", [True, False])
def test_report_documents_the_scoring_judge_and_both_exams(build_report, derived):
    judge = {
        "used": True,
        "judge_family": "google",
        "agent_family": "anthropic",
        "judge": {"provider": "google", "model": "exact-google-3"},
    }
    scorer = {"provider": "google", "model": "exact-google-3", "judge_version_id": "pinned"}
    traces, steps = [], []
    gradings = [
        {
            "id": "grading",
            "episode_id": "episode",
            "case_id": "case",
            "attempt": 1,
            "grading_version": 1,
            "outcome": {"counted": False, "pending_judge": True},
            "error": None,
            "efficiency": None,
            "checks": {},
        }
    ]
    if derived:
        judge["library_versions"] = {"step": {"id": "pinned"}}
        traces = [
            {
                "case_id": "case",
                "attempt": 1,
                "grade": {
                    "steps": [
                        {
                            "step": "step",
                            "guidance": [
                                {
                                    "points": [
                                        {"rule": rule}
                                        for rule in (
                                            POINT["id"],
                                            POINT["id"],
                                            "review",
                                            "pending",
                                            "settled",
                                        )
                                    ],
                                    "verdicts": {
                                        POINT["id"]: False,
                                        "review": None,
                                        "pending": None,
                                        "settled": True,
                                    },
                                    "scored_by": {**scorer, "sme_settled": ["settled"]},
                                }
                            ],
                        }
                    ]
                },
            }
        ]
    else:
        judge["versions"] = {"Decide": {"id": "pinned"}}
        steps = [
            {
                "episode_id": "episode",
                "grading_id": "grading",
                "step": "Decide",
                "evaluators": [grading.JUDGE],
                "scored_by": scorer,
                "mandatory": False,
                "actual": [{POINT["id"]: {"met": True}, "pending": {"met": None}}],
            }
        ]
    view = build_report(
        [{"step": "Decide", "evaluator_id": grading.JUDGE, "judge_points": [POINT]}],
        judge,
        derived=derived,
        steps=steps,
        traces=traces,
        gradings=gradings,
        reviewers=[
            {"id": "episode:step:review", "decision": None},
            {"id": "episode:step:settled", "decision": "met"},
        ],
    )
    section = view["judge_calibration"]
    rows = dict(section["rows"])
    assert "No model judges its own family." in section["line"]
    assert rows["Decide judge version 4"] == "google · exact-google-3"
    assert rows[f"Decide · {POINT['id']}"] == POINT["text"]
    assert (
        rows["Decide · Gemini set"]
        == "Version 2 · writer writer · writer-for-google-2 · 2 write-ups (1 tuning, 1 exam)"
    )
    assert rows["Decide · Gemini SME labels"] == "SME Reviewer · 2026-12-30 12:00:00 UTC"
    assert rows["Decide · Gemini design comparison"] == "1 labels differ from the design; the SME's label is used"
    assert "Decide · Claude design comparison" not in rows
    assert rows["Decide · Gemini exam"].startswith("Passed")
    assert "95% SME agreement" in rows["Decide · Gemini exam"]
    assert rows[f"Decide · Gemini agreement · {POINT['id']}"] == "1 of 1 (100%) · Passed"
    assert rows["Decide · Gemini approval"] == "Report Admin · 2026-12-30 12:00:00 UTC"
    assert rows["Decide · Claude exam"].startswith("Failed")
    assert rows["Decide · Claude approval"] == "No approval recorded for this exam."
    assert rows["Scoring profile pass mark for meaning match"] == "80%"
    assert rows["Parts decided by the judge"] == "1"
    assert rows["Parts sent to SME review"] == ("2" if derived else "0")
    assert rows["Parts still waiting for a decision"] == ("2" if derived else "1")
    assert (
        "Reuse the calibration across runs, evaluated models and data sets."
        in rows["When calibration stops counting"]
    )
    page = pdf.html(view)
    assert page.index("<h2>Setup</h2>") < page.index("<h2>Judge calibration</h2>")
    assert all(escape(value) in page for _, value in section["rows"])


@pytest.mark.parametrize("pending", [True, False])
def test_report_explains_why_there_was_no_judge(build_report, pending):
    mapping = [{"judge_points": [POINT]}] if pending else []
    view = build_report(mapping, {"used": False, "library_versions": {}}, derived=True)
    section = view["judge_calibration"]
    reason = "still need calibration" if pending else "did not map any part"
    assert reason in section["line"]
    assert escape(section["line"]) in pdf.html(view)
