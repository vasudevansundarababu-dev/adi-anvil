"""The grade_episode hook: with a pinned case answer, an episode is graded from its rule traces, with ZEN unavailable.

Data is made here, outside any database (principle 25). Nothing here names a template, project, bank or use case.
"""

import json

import pytest
from test_zen_trace_grade_unit import play
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.zen_grading import expressions, library, service, trace_grade


class NoZen:
    """A ZEN runner that is not there: any table or expression run fails the test."""

    calls = 0

    def __call__(self, *a, **k):
        NoZen.calls += 1
        raise AssertionError("the trace grader ran a rule table")

    def expressions(self, *a, **k):
        NoZen.calls += 1
        raise AssertionError("the trace grader ran ZEN expressions")


def played(mistake=None):
    ans, traces, episode, records = play(mistake)
    trace = {
        "episode_id": episode["episode_id"],
        "timing": episode["timing"],
        "actions": [
            {
                "operation_id": a["action"],
                "arguments": {"evaluation_ids": a["evaluation_ids"], "items": a.get("items")},
            }
            for a in episode["actions"]
        ],
    }
    records["2"]["evaluation_ids"] = episode["decision"]["evaluation_ids"]
    return ans, traces, trace, records


def grade(mistake=None, judge=lambda *a, **k: 1.0):
    ans, traces, trace, records = played(mistake)
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    case = {"case_id": "C", "case_kind": "adult", "records": {}}
    return service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        case,
        records,
        trace,
        NoZen(),
        judge=judge,
        answer=ans,
        rule_traces=traces,
    )


def test_hook_grades_from_traces_without_zen():
    NoZen.calls = 0
    rolled = grade()
    assert NoZen.calls == 0
    assert rolled["graded_by"] == trace_grade.SCHEMA
    assert rolled["score"] == 1 and rolled["outcome"]["passed"] is True
    assert [s["step"] for s in rolled["steps"]] == ["1", "2"]
    # Path 3 read the episode's own evidence: the step record's flag and the applied referral.
    rows = {e["rule"]: e for e in rolled["steps"][1]["trace_grade"]["episode_rules"]}
    assert rows["R-FLAG@1"]["right"] is True and rows["R-REFER@1"]["right"] is True


def grade_with_rating_expression(invoke, rating):
    ans, traces, trace, records = played()
    records["2"]["rating"] = rating
    fmap = {**FACT_MAP, "facts": {**FACT_MAP["facts"],
        "agent_flagged": {"from": "expression", "expression": "lower(steps['2'].rating) == 'medium'"},
        "agent_referred": {"from": "expression", "expression": "len(trace.actions) > 0"},
    }}
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    zen = NoZen()
    zen.expressions = expressions.zen_expressions(invoke, manifest={"id": "fixture", "version": "1", "image": "fixture"})
    return service.grade_episode(
        intake, PLAN, fmap, {"case_id": "C", "case_kind": "adult"}, records, trace, zen,
        judge=lambda *a, **k: 1.0, answer=ans, rule_traces=traces,
    )


@pytest.mark.parametrize("rating", [None, "Medium"])
def test_expression_error_only_affects_its_own_grade_input(rating):
    reason = "Function `lower` failed: Argument on 0 is not a string"

    def invoke(command, stdin, timeout):
        job = json.loads(stdin)
        assert set(job["expressions"]) == {"agent_flagged", "agent_referred"}
        recorded = job["context"]["steps"]["2"]["rating"]
        values = {"agent_referred": True}
        if recorded is not None:
            values["agent_flagged"] = recorded.lower() == "medium"
        return 0, json.dumps({
            "values": values,
            "errors": {"agent_flagged": reason} if recorded is None else {},
        }).encode(), b""

    result = grade_with_rating_expression(invoke, rating)
    first, second = result["steps"]
    rows = {row["rule"]: row for row in second["trace_grade"]["episode_rules"]}
    assert result["score"] is not None
    assert first["passed"]
    assert rows["R-REFER@1"]["right"]
    assert rows["R-FLAG@1"]["right"] is (rating is not None)
    if rating is None:
        assert rows["R-FLAG@1"]["facts"] == ["agent_flagged"]
        assert result["fact_errors"] == [{"fact": "agent_flagged", "error": reason}]
    else:
        assert "fact_errors" not in result


@pytest.mark.parametrize("recorded,wrong_decision,expected", [
    ({"party_id": "p2", "facts": {"citizenship": ["CA"]}}, False, (True, True)),
    ({"facts": {"unread": "verified"}}, False, (True, True)),
    ({"facts": {"unavailable": "invented"}}, True, (False, False)),
    ({"party_id": "p1", "facts": {"citizenship": "US"}}, False, (True, True)),
    ({"party_id": "p2", "facts": {"citizenship": "US"}}, False, (True, False)),
    ({"facts": {"unknown": "unverified", "agent_invented_fact": True}}, False, (True, True)),
    ({"facts": {"citizenship": "us", "amount": "10.00", "unread": " VERIFIED "},
      "party_id": "p1"}, False, (True, True)),
    ({"facts": {"unread": "wrong"}}, False, (True, False)),
    ({"facts": {"amount": True}}, False, (True, False)),
])
def test_live_grading_checks_disposition_process_and_typed_case_facts(monkeypatch, recorded, wrong_decision, expected):
    from copy import deepcopy
    from unittest.mock import Mock

    from anvil.rlgym.catalog import bank_snapshot
    from anvil.rlgym.plugins.contract import jcs_sha256

    catalog, source, plan, fmap = map(deepcopy, (CATALOG, LIBRARY, PLAN, FACT_MAP))
    ans, traces, trace, records = played()
    checks = {
        "R-DECISION": ("agent_decision_equals_computed", True),
        "R-RECORD": ("agent_invented_fact", False),
    }
    for key, (fact, value) in checks.items():
        catalog["facts"].append({"id": fact, "type": "boolean", "availability": "episode_evidence"})
        source["rules"].append({"rule_id": key, "versions": [{
            "version": 1, "requirement_check": {"kind": "record", "met": {"fact": fact, "op": "eq",
                                                                        "value": value}},
        }]})
        pinned = key + "@1"
        plan["steps"][1]["rules"].append(pinned)
        ans["rules"].append({
            "rule": pinned, "kind": "record", "step": "2", "party": {"id": "C", "role": "case"},
            "applies": True, "expected_inputs": {}, "expected_result": "missing_information",
        })
    catalog["facts"] += [
        {"id": "citizenship", "type": "enum", "cardinality": "many", "availability": "case_data"},
        {"id": "amount", "type": "number", "availability": "case_data"},
        {"id": "unread", "type": "string", "availability": "case_data"},
        {"id": "unavailable", "type": "string", "availability": "case_data"},
    ]
    fmap["facts"]["citizenship"] = {"party": True}
    case_subject = {"id": "C", "role": "case"}
    for pid, role, country in (("p1", "applicant", "US"), ("p2", "joint_owner", "CA")):
        ans["rules"].append({**ans["rules"][0], "applies": False, "answer_evaluation": f"A-{pid}",
                             "party": {"id": pid, "role": role}, "expected_inputs": {"citizenship": [country]}})
    ans["missing_items"].append({"step": "2", "id": "unavailable", "party": case_subject,
                                 "rule": "R-RECORD@1", "label": "Unavailable"})
    records["2"].update(recorded)
    if not wrong_decision:
        traces.append({
            **traces[0], "rule": "R-DECISION@1", "step": "2", "seq": len(traces) + 1,
            "evaluation_id": "E-disposition", "party": {"id": "C", "role": "case"},
        })
    else:
        records["2"]["finding"] = "Recorded without running the rule"
    receipt = {"expected": {"C": {"facts": {"amount": 10, "unread": "Verified", "citizenship": ["US"]}}}}
    pin = {"check_receipt": "receipt", "sha256": jcs_sha256(receipt), "plan_id": "plan", "fact_map_id": "map"}
    stored = {"zen_plans": {"plan": plan, "library_id": "library", "version": 1},
              "zen_libraries": {"library": source, "fact_catalog": catalog, "requirements": REQUIREMENTS},
              "zen_fact_maps": {"fact_map": fmap}, "zen_check_receipts": {"receipt": receipt}}
    monkeypatch.setattr(service, "library_pin", lambda *_: pin)
    monkeypatch.setattr(service, "_by_id", lambda c, ws, table, row_id: stored[table])
    monkeypatch.setattr(service, "_store_grading", Mock())
    verify = Mock(side_effect=AssertionError("Pinned grading reread the snapshot"))
    load_case = Mock(side_effect=AssertionError("Pinned grading reread the case"))
    monkeypatch.setattr(bank_snapshot, "verify", verify)
    monkeypatch.setattr(service, "_bank_case", load_case)
    connection = Rows(ans)
    run = {"project_id": "project", "suite_version_id": "suite", "pins": {}}
    episode = {"id": "episode", "case_id": "C", "case_kind": "adult"}
    result = service.run_result(ctx_for(connection), run, episode,
                                {**trace, "outputs": records, "rule_traces": traces},
                                {"outcome": {}}, None, {}, {}, deterministic_only=True,
                                run_zen=NoZen())
    rows = {e["rule"]: e["right"] for e in result["rows"][1]["trace_grade"]["episode_rules"]}
    assert (rows["R-DECISION@1"], rows["R-RECORD@1"]) == expected
    assert connection.reads == 1
    load_case.assert_not_called()
    verify.assert_not_called()


@pytest.mark.parametrize("mistake", ["wrong_value", "missing_rule", "extra_rule", "no_rule_behind"])
def test_hook_marks_each_planted_mistake(mistake):
    rolled = grade(mistake)
    assert rolled["score"] < 1


def test_hook_unapplied_referral_is_not_done():
    ans, traces, trace, records = played()
    for call in trace["actions"]:
        if call["operation_id"] == "case.refer":
            call["applied"] = False
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    rolled = service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        {"case_id": "C", "case_kind": "adult", "records": {}},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=ans,
        rule_traces=traces,
    )
    rows = {e["rule"]: e for e in rolled["steps"][1]["trace_grade"]["episode_rules"]}
    assert rows["R-REFER@1"]["right"] is False
    assert rolled["outcome"]["passed"] is False  # a required action not taken: not solved


@pytest.mark.parametrize(
    ("tool", "citation", "right", "valid"),
    [
        ("case.refer", "correct", True, True),
        ("case.route", "correct", True, True),
        ("case.other", "correct", False, False),
        ("case.route", "wrong-rule", True, False),
        ("case.route", "forged", True, False),
        ("case.route", "wrong-value", True, False),
    ],
)
def test_mapped_write_requires_a_listed_tool_and_valid_rule_evaluations(tool, citation, right, valid):
    ans, traces, trace, records = played()
    mapping = [
        {"trigger": "decision", "value": "Ask", "tools": ["case.request_information"],
         "supports": ["R-PROOF-AGE@1"]},
        {"trigger": "rule", "value": "R-REFER@1", "tools": ["case.refer", "case.route"],
         "supports": ["R-ID-NUMBER@1"]},
    ]
    ans["required_actions"] = [
        {"action": "case.request_information", "rests_on": ["A-C-3"]},
        {"action": "case.refer", "rests_on": ["A-C-1", "A-C-2"]},
    ]
    ids = {row["party"]["id"]: row["evaluation_id"] for row in traces if row["rule"] == "R-ID-NUMBER@1"}
    cited = [ids["P1"], ids["P2"]]
    if citation == "wrong-rule":
        cited = [next(row["evaluation_id"] for row in traces if row["rule"] == "R-PROOF-AGE@1")]
    elif citation == "forged":
        cited[0] = "E-made-up"
    elif citation == "wrong-value":
        next(row for row in traces if row["evaluation_id"] == cited[0])["inputs"]["id_number"] = "wrong"
    trace["actions"][1] = {"operation_id": tool, "arguments": {"evaluation_ids": cited}}
    rolled = service.grade_episode(
        library.read(LIBRARY, CATALOG, REQUIREMENTS),
        {**PLAN, "action_mapping": mapping},
        FACT_MAP,
        {"case_id": "C", "case_kind": "adult", "records": {}},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=ans,
        rule_traces=traces,
    )
    action = rolled["trace_grade"]["actions"][1]
    assert action["right"] is right and action["rests_on_valid"] is valid
    assert rolled["outcome"]["passed"] is valid
    if valid:
        assert action["action"] == tool and rolled["score"] == 1


# --- the answer read through lane 3's answers.load ------------------------------------------------------------


class Rows:
    """A connection that serves one saved answer row and counts reads (no database)."""

    def __init__(self, answer, sha256=None):
        from anvil.rlgym.plugins.contract import jcs_sha256

        self.row = {"answer": answer, "sha256": sha256 or jcs_sha256(answer)}
        self.reads = 0

    def execute(self, query, params):
        from types import SimpleNamespace

        assert "catalog.zen_case_answers" in query
        self.reads += 1
        return SimpleNamespace(fetchone=lambda: self.row)


def ctx_for(connection):
    from types import SimpleNamespace

    return SimpleNamespace(c=connection, ws="workspace")


def test_pinned_answer_is_read_through_answers_load():
    ans, traces, _, _ = played()
    connection = Rows(ans)
    run = {"project_id": "project"}
    pin = {"check_receipt": "receipt"}
    got = service.pinned_answer(
        ctx_for(connection), run, pin, {"case_id": "C"}, {"rule_traces": traces}
    )
    assert got == (ans, traces) and connection.reads == 1


def test_pinned_answer_with_a_wrong_digest_is_refused():
    ans, traces, _, _ = played()
    with pytest.raises(Exception, match="failed verification"):
        service.pinned_answer(
            ctx_for(Rows(ans, "0" * 64)),
            {"project_id": "p"},
            {"check_receipt": "r"},
            {"case_id": "C"},
            {"rule_traces": traces},
        )


def test_episode_without_traces_does_not_load_the_answer():
    connection = Rows({})
    got = service.pinned_answer(
        ctx_for(connection), {"project_id": "p"}, {"check_receipt": "r"}, {"case_id": "C"}, {}
    )
    assert got == (None, None) and connection.reads == 0


@pytest.mark.parametrize("known_gap", [False, True])
def test_answer_made_by_lane_3_grades_a_correct_agent_in_full(monkeypatch, known_gap):
    """Stage A (lane 3) makes the answer with ZEN; the trace grader then grades with ZEN switched off."""
    zen = pytest.importorskip("zen")
    import copy

    from zen_grading_fixture import case as make_case

    from anvil.rlgym.catalog import rule_studio_zen
    from anvil.rlgym.zen_grading import answers

    engine = zen.ZenEngine()

    def run(jdm, inputs):
        decision = engine.create_decision(jdm)
        out = []
        for row in inputs:
            reply = decision.evaluate(row, {"trace": True})
            trace = [
                {"id": n["id"], "row": n["traceData"]["index"] + 1}
                for n in reply["trace"].values()
                if isinstance(n.get("traceData"), dict) and "index" in n["traceData"]
            ]
            out.append({"result": reply["result"], "trace": trace})
        return out

    source = copy.deepcopy(LIBRARY)
    source["rules"][0]["subject"] = "party"
    intake = library.read(source, CATALOG, REQUIREMENTS)
    fmap = {
        **FACT_MAP,
        "party_collection": "people",
        "facts": {**FACT_MAP["facts"], "guardian_present": {"from": "setup", "value": False}},
    }
    plan = copy.deepcopy(PLAN)
    if known_gap:
        del fmap["facts"]["proof_age_days"]
        fmap["not_mapped"] = {"proof_age_days": {"reason": "Document dates are unavailable"}}
        plan["action_mapping"] = [{
            "trigger": "decision", "value": "Approve", "tools": ["case.refer"],
            "supports": ["R-ID-NUMBER@1", "R-PROOF-AGE@1"],
        }]
    sample = make_case("example", screening=True)
    sample["records"]["people"] = [
        {"party_id": "p1", "role": "applicant", "born_on": "1990-01-01", "tax_id": "123"},
        {"party_id": "p2", "role": "joint_owner", "born_on": "1990-01-01", "tax_id": "456"},
    ]
    batch = answers.CaseBatch([sample])
    receipt = service.evaluate_dataset(intake, plan, fmap, batch, run)
    answer = batch.documents["example"]
    if known_gap:
        assert answer["proof"]["solvable"]
        assert receipt["solvability"]["scorable"] == 1
        assert {row["rule"] for row in answer["rules"]} == {
            "R-ID-NUMBER@1", "R-GUARDIAN@1", "R-FLAG@1", "R-REFER@1",
        }
        assert receipt["expected"]["example"]["rules"]["R-PROOF-AGE@1"]["status"] == "unmapped"

    def off(*a, **k):
        raise AssertionError("the trace grader ran ZEN")

    monkeypatch.setattr(rule_studio_zen, "run", off)
    traces, ids = [], {}
    for row in answer["rules"]:
        if row["applies"] and row["kind"] == "case":
            n = len(traces) + 1
            traces.append(
                {
                    "schema": "adi.rule-trace.v1",
                    "evaluation_id": f"E-e-{n}",
                    "episode_id": "e",
                    "seq": n,
                    "step": row["step"],
                    "rule": row["rule"],
                    "table_sha256": answer["pins"]["rules"].get(row["rule"]),
                    "party": row["party"],
                    "inputs": row["expected_inputs"],
                    "result": row["expected_result"],
                    "matched_row": row["matched_row"],
                }
            )
            ids[row["answer_evaluation"]] = f"E-e-{n}"
    if known_gap:
        traces.append({
            **traces[0], "seq": 90, "evaluation_id": "E-e-90",
            "rule": "R-PROOF-AGE@1", "party": {"id": "example", "role": "case"},
        })
    cite = lambda refs: [ids[r] for r in refs if r in ids]  # noqa: E731
    trace = {
        "episode_id": "e",
        "actions": [
            {"operation_id": a["action"], "arguments": {"evaluation_ids": cite(a["rests_on"])}}
            for a in answer["required_actions"]
        ],
    }
    records = {
        "1": {"finding": "Complete"},
        "2": {
            "finding": "Review completed",
            "flagged": True,
        },
    }
    rolled = service.grade_episode(
        intake,
        plan,
        fmap,
        {"case_id": "example", "case_kind": "adult"},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=answer,
        rule_traces=traces,
    )
    assert rolled["graded_by"] == trace_grade.SCHEMA
    assert rolled["outcome"]["passed"] is True and rolled["score"] == 1
    if known_gap:
        from anvil.rlgym.results import trace_report

        view = {"headline": {"cards": []}, "tabs": [{"id": "failures"}]}
        entries = trace_report.entries(
            [{"case_id": "example", "attempt": 1, "episode_id": "e", "outcome": {"counted": True}}],
            {"e": trace_report.from_rolled(rolled)}, {"e": rolled["rules_not_scored"]},
        )
        trace_report.extend(view, entries)
        block = view["tabs"][0]["trace"][0]
        assert block["title"] == "Rules not scored"
        assert block["table"]["rows"] == [[
            "example", "1", "1", "R-PROOF-AGE@1",
            "not scored: proof_age_days has no bank source (Document dates are unavailable)",
        ]]
        assert view["headline"]["trace"]["rule_checks"] == 2


@pytest.mark.parametrize("reason", [None, "", "  ", "Document dates are unavailable"])
def test_readiness_distinguishes_a_known_gap_from_an_unmapped_fact(monkeypatch, reason):
    import copy

    fmap = copy.deepcopy(FACT_MAP)
    del fmap["facts"]["proof_age_days"]
    if reason is not None:
        fmap["not_mapped"] = {"proof_age_days": {"reason": reason}}
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    state = {
        "library": {"compiled": {"rules": {r.key: {"passed": True} for r in intake.rules}}},
        "plan": {"plan": PLAN}, "approvals": {"plan": {}}, "fact_map": {"fact_map": fmap},
    }
    monkeypatch.setattr(service, "_state", lambda *args: state)
    monkeypatch.setattr(service, "_intake", lambda *args: intake)
    brief = {"steps": {
        "Collect": {"finding_values": ["Incomplete", "Complete"]},
        "Decide": {"finding_values": ["Ask", "Refuse", "Approve"]},
    }}
    monkeypatch.setattr(service, "export_summary", lambda *args: {"brief": brief})

    blockers = service.blockers(None, "workspace", "project", with_judge=False)
    if reason and reason.strip():
        assert blockers == []
    else:
        assert any(b["field"] == "proof_age_days" and b["status"] == "Blocked" for b in blockers)


def test_rule_traces_sealed_as_the_rule_service_dict_are_graded():
    """Step 5 seals the rule service's traces() as they come: a dict keyed by evaluation id."""
    ans, traces, trace, records = played()
    sealed = {t["evaluation_id"]: t for t in traces}
    connection = Rows(ans)
    got_answer, got_traces = service.pinned_answer(
        ctx_for(connection),
        {"project_id": "p"},
        {"check_receipt": "r"},
        {"case_id": "C"},
        {"rule_traces": sealed},
    )
    assert got_answer == ans and got_traces == traces and connection.reads == 1
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    rolled = service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        {"case_id": "C", "case_kind": "adult", "records": {}},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=got_answer,
        rule_traces=got_traces,
    )
    assert rolled["graded_by"] == trace_grade.SCHEMA and rolled["score"] == 1


def test_sealed_but_empty_traces_are_still_graded_from_traces():
    """An episode that kept traces but ran no rule is graded from traces: every rule is missing."""
    ans, _, _, _ = played()
    got = service.pinned_answer(
        ctx_for(Rows(ans)),
        {"project_id": "p"},
        {"check_receipt": "r"},
        {"case_id": "C"},
        {"rule_traces": {}},
    )
    assert got == (ans, [])
