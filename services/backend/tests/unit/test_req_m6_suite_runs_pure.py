"""M6 pieces that need no database: key-findings safeguards, the mock's plan, errored tallies, report order."""

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.suite_runs import findings, grading, pdf, report
from anvil.rlgym.suite_runs.mock_agent import ERROR_CAUSES, EpisodeError, plan_order

TABLE = {
    "headline.passed": {"values": ["8", "10", "80%"], "opens": "headline"},
    "outcome.solved": {"values": ["9", "90%"], "opens": "outcome"},
}


def test_req_m6_findings_keep_only_numbers_from_the_tables(monkeypatch):
    monkeypatch.setattr(findings, "_allowed_numbers", lambda table: {"8", "10", "80", "9", "90"})
    kept, dropped = findings.check(
        [
            {"text": "8 of 10 counted runs passed.", "evidence": "headline.passed"},
            {"text": "Passed on 97% of runs.", "evidence": "headline.passed"},
            {"text": "Most runs were solved.", "evidence": "nowhere"},
            {"text": " ", "evidence": "headline.passed"},
            *[
                {"text": f"Solved {n} runs.", "evidence": "outcome.solved"}
                for n in ("9", "9", "9", "9", "9")
            ],
        ],
        TABLE,
    )
    assert len(kept) == 5  # at most five
    assert kept[0] == {
        "text": "8 of 10 counted runs passed.",
        "evidence": "headline.passed",
        "opens": "headline",
    }
    assert [d["why"] for d in dropped] == [
        "A number is not in the tables: 97.",
        "It does not name a figure it rests on.",
        "Empty finding.",
    ]
    assert findings.check("not a list", TABLE) == ([], [])


def test_req_m6_mock_plan_follows_needs_first_and_refuses_a_loop():
    steps = [
        {"name": "Decide", "needs_first": ["Read"]},
        {"name": "Read"},
        {"name": "Write", "needs_first": ["Decide", "Elsewhere"]},
    ]
    assert plan_order(steps) == ["Read", "Decide", "Write"]
    with pytest.raises(EpisodeError) as raised:
        plan_order([{"name": "A", "needs_first": ["B"]}, {"name": "B", "needs_first": ["A"]}])
    assert raised.value.cause == "harness_error"


def test_req_m6_error_causes_split_counted_from_left_out():
    assert {c for c, v in ERROR_CAUSES.items() if v["counted"]} == {
        "model_error",
        "timeout",
        "spending_cap",
        "tool_limit",
    }
    assert {c for c, v in ERROR_CAUSES.items() if not v["counted"]} == {
        "environment_error",
        "harness_error",
        "case_not_ready",
    }
    import m6_scratch as fx

    template = fx.generic_procedure()
    left_out = grading.errored(template, None, "environment_error", "reset failed")
    assert left_out["outcome"]["counted"] is False and left_out["rows"] == []
    counted = grading.errored(template, None, "timeout", "too slow")
    assert counted["outcome"]["counted"] and counted["outcome"]["score"] == 0
    assert [r["step"] for r in counted["rows"]] == [
        st["name"] for st in template["steps"]
    ] and not any(r["credit"] for r in counted["rows"])
    with pytest.raises(GymError):
        grading.errored(template, None, "made_up", "")


def test_req_m6_report_order_is_fixed_and_pdf_follows_it():
    assert report.SECTIONS == ("setup", "judge_calibration", "soundness", "findings", "headline")
    assert report.TABS == ("outcome", "process", "skills", "efficiency", "failures", "scorecard")
    view = {
        "order": [*report.SECTIONS, *report.TABS],
        **{key: {"title": key.title()} for key in report.SECTIONS},
        "tabs": [{"id": tab, "title": f"Tab {tab}"} for tab in report.TABS],
    }
    assert pdf.headings(view) == [
        "Setup",
        "Judge_Calibration",
        "Soundness",
        "Findings",
        "Headline",
        *[f"Tab {tab}" for tab in report.TABS],
    ]
    assert report._show(None) == "Not measured" and report._show(42.5) == "42.5%"
