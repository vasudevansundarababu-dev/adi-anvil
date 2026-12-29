"""Step 7: the trace grader's per-step results in the run report and its PDF (contract zen-trace-grader.v1.1 s. 6).

Grades come from lane 4's own grader and scripted agents (made here, no database: principle 25), plus one grade
written by hand to the section 6 shape. A run with no trace grade must give exactly today's report.
"""

import copy
import re
from pathlib import Path

import test_zen_trace_grade_unit as lane4

from anvil.rlgym.results import trace_report
from anvil.rlgym.suite_runs import pdf as run_pdf
from anvil.rlgym.suite_runs import report

P1 = {"id": "P1", "role": "applicant"}
P2 = {"id": "P2", "role": "joint_owner"}


def base_view():
    """A built report view, in the shape suite_runs.report.build returns (only what the trace blocks touch)."""
    tab = lambda key, chart_rows, table: {  # noqa: E731
        "id": key,
        "title": report.TAB_TITLES[key],
        "line": f"{key} line",
        "chart": {
            "kind": "bars",
            "title": f"{key} chart",
            "data": {
                "rows": list(chart_rows),
                "series": [{"name": "Base", "values": [50] * len(chart_rows)}],
                "unit": "%",
            },
        },
        "table": table,
        "figures": {},
    }
    plain = {"head": ["A"], "rows": [["x"]]}
    return {
        "run": {
            "id": "r",
            "number": 7,
            "project_id": "p",
            "state": "graded",
            "synthetic": True,
            "grading_version": 1,
        },
        "order": [*report.SECTIONS, *report.TABS],
        "setup": {"id": "setup", "title": "Setup", "rows": [["Project", "p"]]},
        "soundness": {
            "id": "soundness",
            "title": "Proof the benchmark is sound",
            "rows": [["Cases", "2 of 2"]],
        },
        "findings": {
            "id": "findings",
            "title": "Key findings",
            "state": "not_written",
            "items": [],
            "label": "",
            "progress": [],
            "error": None,
        },
        "headline": {
            "id": "headline",
            "title": "Headline figures",
            "covers": "Covers 2 counted runs.",
            "reviewed": {"set_aside": 0},
            "cards": [["Passed", "1 of 2", "50%", "50%"], ["Mean score", "", "80%", "80%"]],
        },
        "tabs": [
            tab("outcome", ["Passed"], plain),
            tab("process", ["Check", "Decide"], plain),
            tab("skills", ["Rule application"], plain),
            tab("efficiency", ["C-1", "C-2"], plain),
            {**tab("failures", ["Critical"], plain), "safety": None},
            tab("scorecard", ["E01"], plain),
        ],
    }


def graded(mistake=None):
    """(section 6 grade, the kept grading) from lane 4's grader and scripted agent."""
    grade, rolled = lane4.run(mistake)
    for row in rolled["steps"]:  # names as the run report shows them
        row["name"] = {"1": "Check", "2": "Decide"}[row["step"]]
    return grade, rolled


def gradings(*cases):
    return [
        {"episode_id": f"e{n}", "case_id": c, "attempt": 1, "outcome": {"counted": True}}
        for n, c in enumerate(cases)
    ]


def entries_for(*mistakes):
    rows = gradings(*[f"C-{n + 1}" for n in range(len(mistakes))])
    kept = {f"e{n}": trace_report.from_rolled(graded(m)[1]) for n, m in enumerate(mistakes)}
    return trace_report.entries(rows, kept)


def tab(view, key):
    return next(t for t in view["tabs"] if t["id"] == key)


def cells(view, key, title):
    block = next(b for b in tab(view, key)["trace"] if b["title"] == title)
    return block["table"]["head"], block["table"]["rows"]


# --- no trace grade: exactly today's report -------------------------------------------------------------------------


def test_no_trace_grade_leaves_the_view_and_pdf_unchanged():
    view = base_view()
    before = copy.deepcopy(view)
    html_before = run_pdf.html(copy.deepcopy(view))
    assert trace_report.extend(view, []) == before
    assert run_pdf.html(view) == html_before
    # An episode graded the old way (no trace_grade in its kept grading) gives no entry.
    assert trace_report.from_rolled({"steps": [{"step": "1"}], "outcome": {}}) is None
    assert trace_report.entries(gradings("C-1"), {"e0": None}) == []


def test_mixed_run_shows_only_episodes_with_a_trace_grade():
    rows = gradings("C-1", "C-2")
    kept = {"e0": trace_report.from_rolled(graded()[1]), "e1": None}
    got = trace_report.entries(rows, kept)
    assert [x["case_id"] for x in got] == ["C-1"]


# --- section 6 read back from the kept grading ------------------------------------------------------------------------


def test_from_rolled_gives_back_the_section_6_grade():
    grade, rolled = graded("wrong_value")
    back = trace_report.from_rolled(rolled)
    assert back["schema"] == "adi.trace-grade.v1" and back["case_id"] == grade["case_id"]
    assert back["decision"] == grade["decision"] and back["actions"] == grade["actions"]
    assert back["efficiency"] == grade["efficiency"]
    assert [s["step"] for s in back["steps"]] == [s["step"] for s in grade["steps"]]
    for mine, theirs in zip(back["steps"], grade["steps"], strict=True):
        for key in ("rules_called", "values", "results", "missing_items", "reason", "result"):
            assert mine[key] == theirs[key]
    assert [s["name"] for s in back["steps"]] == ["Check", "Decide"]


# --- rules called: right, wrong, missing, extra ------------------------------------------------------------------------


def test_counts_for_the_five_scripted_agents():
    t = trace_report.totals(
        entries_for(None, "wrong_value", "missing_rule", "extra_rule", "no_rule_behind")
    )
    assert t["episodes"] == 5
    assert t["rules_wrong"] == 1  # the wrong value
    assert t["rules_extra"] == 1  # the rule that does not apply
    assert (
        t["rules_missing"] == 1 + 3
    )  # one owner's rule; every rule for the agent with no rule behind it
    assert (
        t["rule_checks"]
        == t["rules_right"] + t["rules_wrong"] + t["rules_missing"] + t["rules_extra"]
    )
    assert t["decisions_right"] == 5  # every agent says Ask ...
    assert t["decisions_rest_on_valid"] == 3  # ... but two do not rest on the evaluations they need


def test_process_tab_gets_a_series_and_a_by_step_table():
    view = trace_report.extend(base_view(), entries_for(None, "wrong_value"))
    process = tab(view, "process")
    assert process["chart"]["data"]["series"][0] == {
        "name": "Base",
        "values": [50, 50],
    }  # untouched
    trace = process["chart"]["data"]["series"][1]
    assert trace["name"] == "Rules right (traces)" and trace["values"][0] == round(100 * 5 / 6)
    head, rows = cells(view, "process", "Rules run, by step (from the rule traces)")
    check = dict(zip(head, rows[0], strict=True))
    assert check["Step"] == "Check" and check["Runs"] == "2"
    assert (
        check["Rules right"],
        check["Rules wrong"],
        check["Rules missing"],
        check["Rules extra"],
    ) == ("5", "1", "0", "0")


def test_failures_tab_names_each_wrong_missing_and_extra_rule_with_its_party():
    view = trace_report.extend(
        base_view(), entries_for("missing_rule", "extra_rule", "wrong_value")
    )
    head, rows = cells(view, "failures", "Rules, values and missing items, by case and step")
    by = {(r[0], r[2]): dict(zip(head, r, strict=True)) for r in rows}
    assert "R-ID-NUMBER@1 [joint_owner P2]" in by[("C-1", "Check")]["Rules missing"]
    assert "R-GUARDIAN@1 [applicant P1] (does not apply)" == by[("C-2", "Check")]["Rules extra"]
    assert "R-PROOF-AGE@1 [applicant P1]" in by[("C-3", "Check")]["Rules wrong"]
    assert by[("C-3", "Check")]["Wrong values"] == (
        "R-PROOF-AGE@1 [applicant P1] proof_age_days: given 31, expected 75"
    )
    assert by[("C-3", "Check")]["Step result"] == "partial"


# --- values: expected against given, per party; empty is not false ----------------------------------------------------


def test_values_table_shows_expected_and_given_per_party():
    view = trace_report.extend(base_view(), entries_for("wrong_value"))
    head, rows = cells(view, "failures", "Input values and results, per party")
    lines = [dict(zip(head, r, strict=True)) for r in rows]
    bad = [x for x in lines if x["Right"] == "No" and x["Input"] == "proof_age_days"]
    assert bad == [
        {
            "Case": "C-1",
            "Attempt": "1",
            "Step": "Check",
            "Rule": "R-PROOF-AGE@1",
            "Party": "applicant P1",
            "Input": "proof_age_days",
            "Expected": "75",
            "Given": "31",
            "Right": "No",
        }
    ]
    result = next(x for x in lines if x["Input"] == "result" and x["Rule"] == "R-PROOF-AGE@1")
    assert (result["Expected"], result["Given"], result["Right"]) == ("fail", "pass", "No")
    assert {x["Party"] for x in lines} >= {"applicant P1", "joint_owner P2"}


def test_empty_is_written_apart_from_false():
    assert trace_report.value(None) == "empty" and trace_report.value(False) == "false"
    assert trace_report.value(0) == "0" and trace_report.value(["a", "b"]) == '["a", "b"]'
    assert trace_report.party({"id": "C", "role": "case"}) == "case"


# --- missing items ------------------------------------------------------------------------------------------------------


def test_missing_items_counted_and_named():
    grade = {
        "schema": "adi.trace-grade.v1",
        "case_id": "C-9",
        "episode_id": "e9",
        "steps": [
            {
                "step": "2",
                "name": "Decide",
                "rules_called": {"right": [], "wrong": [], "missing": [], "extra": []},
                "values": [],
                "results": [],
                "missing_items": {
                    "right": [{"id": "M1", "label": "newer proof", "party": P1}],
                    "missing": [{"id": "M2", "label": "photo ID", "party": P2}],
                    "extra": [{"id": "X", "label": "payslip"}],
                },
                "episode_rules": [],
                "guidance": [],
                "parts": {"authority": 0},
                "answer_credit": 1,
                "pending_judge": [],
                "reason": "items asked for 1/2, extra 1",
                "result": "partial",
            }
        ],
        "solved": False,
        "foreign_traces": 0,
        "answer_pins": {},
        "decision": {
            "expected": "Ask",
            "given": "Ask",
            "right": True,
            "rests_on_valid": True,
            "evaluation_ids": ["E-e9-1"],
        },
        "actions": [],
        "efficiency": {
            "rule_calls": 0,
            "repeat_calls": 0,
            "refused_calls": 0,
            "seconds_to_first_action": None,
            "seconds_to_decision": None,
        },
    }
    got = trace_report.entries(gradings("C-9"), {"e0": grade})
    t = trace_report.totals(got)
    assert (t["items_right"], t["items_missing"], t["items_extra"]) == (1, 1, 1)
    view = trace_report.extend(base_view(), got)
    head, rows = cells(view, "failures", "Rules, values and missing items, by case and step")
    line = dict(zip(head, rows[0], strict=True))
    assert line["Items not asked for"] == "photo ID [joint_owner P2]"
    assert line["Items asked for, not needed"] == "payslip"


# --- decision and actions, and what they rest on ------------------------------------------------------------------------


def test_decision_and_actions_show_whether_they_rest_on_a_valid_evaluation():
    view = trace_report.extend(base_view(), entries_for(None, "no_rule_behind"))
    head, rows = cells(view, "failures", "Decision and actions, and the evaluations they rest on")
    lines = [dict(zip(head, r, strict=True)) for r in rows]
    good = next(x for x in lines if x["Case"] == "C-1" and x["What"] == "Decision")
    bad = next(x for x in lines if x["Case"] == "C-2" and x["What"] == "Decision")
    assert (good["Right"], good["Rests on a valid evaluation"]) == ("Yes", "Yes") and good[
        "Evaluation ids"
    ] != "—"
    assert (bad["Right"], bad["Rests on a valid evaluation"], bad["Note"]) == (
        "Yes",
        "No",
        "no evaluation behind it",
    )
    assert all(x["Rests on a valid evaluation"] == "No" for x in lines if x["Case"] == "C-2")
    cards = {c[0]: c for c in view["headline"]["cards"]}
    assert cards["Decisions resting on a valid evaluation"][1:3] == ["1 of 2", "50%"]


def test_an_action_not_required_is_listed():
    view = trace_report.extend(base_view(), entries_for(None))
    grade = trace_report.from_rolled(graded()[1])
    grade["actions"].append(
        {
            "action": "case.close",
            "required": False,
            "right": False,
            "rests_on_valid": False,
            "evaluation_ids": ["E-forged"],
            "note": "not required by any rule in this case",
        }
    )
    view = trace_report.extend(base_view(), trace_report.entries(gradings("C-1"), {"e0": grade}))
    _, rows = cells(view, "failures", "Decision and actions, and the evaluations they rest on")
    assert [
        "C-1",
        "1",
        "Action not required",
        "case.close",
        "—",
        "No",
        "No",
        "E-forged",
        "not required by any rule in this case",
    ] in rows


# --- headline and efficiency: beside the score, never in it -------------------------------------------------------------


def test_headline_keeps_every_card_and_adds_the_counts():
    view = base_view()
    old = copy.deepcopy(view["headline"]["cards"])
    trace_report.extend(view, entries_for(None, "wrong_value"))
    cards = view["headline"]["cards"]
    assert cards[: len(old)] == old
    names = [c[0] for c in cards[len(old) :]]
    assert names == [
        "Rules run right (traces)",
        "Input values right (traces)",
        "Decisions resting on a valid evaluation",
        "Required actions right and resting on a valid evaluation",
    ]


def test_efficiency_beside_the_score_never_in_it():
    plain = trace_report.extend(base_view(), entries_for(None))
    grade = trace_report.from_rolled(graded()[1])
    grade["efficiency"] = {**grade["efficiency"], "repeat_calls": 4, "refused_calls": 2}
    noisy = trace_report.extend(base_view(), trace_report.entries(gradings("C-1"), {"e0": grade}))
    # Every score and count is the same; only the efficiency block and its chart series move.
    assert plain["headline"]["cards"] == noisy["headline"]["cards"]
    assert tab(plain, "process") == tab(noisy, "process")
    assert tab(plain, "failures")["trace"] == tab(noisy, "failures")["trace"]
    head, rows = cells(noisy, "efficiency", "Rule calls and time (from the rule traces)")
    line = dict(zip(head, rows[0], strict=True))
    assert (line["Repeat calls"], line["Refused calls"]) == ("4", "2")
    assert line["Seconds to first action"] == "12" and line["Seconds to decision"] == "30"
    series = tab(noisy, "efficiency")["chart"]["data"]["series"]
    assert series[0]["name"] == "Base" and series[1]["name"] == "Rule calls"
    assert series[1]["values"][1] is None  # a case with no trace grade draws nothing


def test_left_out_episode_is_in_the_detail_but_not_the_counts():
    rows = gradings("C-1", "C-2")
    rows[1]["outcome"] = {"counted": False}
    kept = {
        "e0": trace_report.from_rolled(graded()[1]),
        "e1": trace_report.from_rolled(graded("wrong_value")[1]),
    }
    got = trace_report.entries(rows, kept)
    assert (
        trace_report.totals(got)["episodes"] == 1 and trace_report.totals(got)["rules_wrong"] == 0
    )
    view = trace_report.extend(base_view(), got)
    _, detail = cells(view, "failures", "Rules, values and missing items, by case and step")
    assert {r[0] for r in detail} == {"C-1", "C-2"}


# --- the PDF carries the same, in the same order ------------------------------------------------------------------------


def test_pdf_blocks_follow_the_screen():
    view = trace_report.extend(base_view(), entries_for("wrong_value"))
    for key in ("process", "failures", "efficiency"):
        page = trace_report.html_blocks(tab(view, key))
        titles = re.findall(r"<h3>(.*?)</h3>", page)
        assert titles == [b["title"] for b in tab(view, key)["trace"]]
    page = trace_report.html_blocks(tab(view, "failures"))
    assert "given 31, expected 75" in page and "applicant P1" in page
    assert trace_report.html_blocks(tab(base_view(), "failures")) == ""


def test_no_use_case_names_in_the_code():
    text = Path(trace_report.__file__).read_text()
    assert not re.search(
        r"\b(K[1-4]|UC[1-4]|KYC|AML|California|CIP|SAR|OFAC)\b", text, re.IGNORECASE
    )


# --- wiring: the run report reads kept gradings; its PDF prints the blocks --------------------------------------------


class Cursor:
    """Stands in for the database: returns kept gradings, records the query, writes nothing."""

    def __init__(self, rows):
        self.rows, self.sql = rows, []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        return self

    def fetchall(self):
        return self.rows


def test_load_reads_kept_gradings_only():
    _, rolled = graded("wrong_value")
    c = Cursor(
        [{"episode_ref": "e0", "result": rolled}, {"episode_ref": "e1", "result": {"steps": []}}]
    )
    got = trace_report.load(c, "ws", gradings("C-1", "C-2"))
    assert [x["case_id"] for x in got] == ["C-1"]
    assert all(q.lstrip().upper().startswith("SELECT") for q in c.sql)
    assert trace_report.load(Cursor([]), "ws", []) == []


def test_run_pdf_prints_the_trace_blocks_in_each_tab():
    view = trace_report.extend(base_view(), entries_for("wrong_value"))
    page = run_pdf.html(view)
    order = [
        t
        for t in (
            "Rules run, by step (from the rule traces)",
            "Rule calls and time (from the rule traces)",
            "Rules, values and missing items, by case and step",
            "Input values and results, per party",
            "Decision and actions, and the evaluations they rest on",
        )
        if t in page
    ]
    assert len(order) == 5
    # Process before Efficiency before Failures, as the report's tab order.
    assert page.index(order[0]) < page.index(order[1]) < page.index(order[2])
    assert "given 31, expected 75" in page
