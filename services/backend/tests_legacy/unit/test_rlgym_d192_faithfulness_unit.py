"""D-192 (run-0253 audit, owner 29 Nov "Yes, fix D-192"): evidence_faithfulness v5. Five fix names after the D-184
ones in the configuration's "d184" list: empty_read, uncalled_tool, json_list, counts, within_period. Every right answer
that was a false alarm under v4 passes; every wrong answer still fails; without the names the v4 verdict stands."""

import pytest

from anvil.rlgym.catalog import evaluators, fixes, judgment_configs
from anvil.rlgym.scoring import judgment

CID = "kyc-judgment-rubric-v1:evidence_faithfulness"
D184 = ["null", "derived", "list_text", "call_labels", "summaries"]
V4 = {"grader": "kyc-judgment.g2.evidence_faithfulness", "evidence": "final_output", "d184": D184}
V5 = {**V4, "d184": D184 + list(judgment.D192)}
CASES = judgment_configs.d184_known_cases("evidence_faithfulness", V5)
D192_CASES = judgment_configs._d192_cases()


def verdict(case, config):
    lines = judgment_configs.known_case_lines("evidence_faithfulness", case, config=config)
    return judgment.combine(lines)["verdict"], lines


def test_the_suggested_fix_for_v4_is_v5_with_the_d192_names_after_the_d184_ones():
    fix = fixes.suggested(CID, V4)
    assert fix["source"] == "rlgym:D-192" and fix["defect"] == "D-192"
    assert fix["config"]["d184"] == D184 + [
        "empty_read",
        "uncalled_tool",
        "json_list",
        "counts",
        "within_period",
    ]
    assert {k: v for k, v in fix["config"].items() if k != "d184"} == {
        k: v for k, v in V4.items() if k != "d184"
    }
    assert fixes.suggested(CID, fix["config"]) is None
    assert judgment.d184_of(fix["config"]) == set(fix["config"]["d184"])


def test_v5_carries_the_d184_and_d192_known_cases_and_a_d184_version_only_the_d184_ones():
    v5 = evaluators.fix_known_cases(V5, {}, {})
    assert set(D192_CASES) <= set(v5) and "right_list_written_as_text" in v5
    assert not set(D192_CASES) & set(evaluators.fix_known_cases(V4, {}, {}))


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_v5_known_case_gives_its_expected_verdict(name):
    got, lines = verdict(CASES[name], V5)
    assert got == CASES[name]["expect"], (name, got, lines)
    if name.startswith(("wrong_", "model_error_")):
        assert CASES[name]["expect"] == "fail", name


@pytest.mark.parametrize("name", sorted(n for n in D192_CASES if n.startswith("right_")))
def test_each_right_d192_answer_was_a_false_alarm_under_v4(name):
    assert verdict(D192_CASES[name], V4)[0] != "pass", name


@pytest.mark.parametrize("name", sorted(n for n in D192_CASES if not n.startswith("right_")))
def test_no_wrong_d192_answer_passes_under_v4_either(name):
    assert verdict(D192_CASES[name], V4)[0] != "pass", name


def test_the_invented_ids_stay_critical():
    for name in ("model_error_invented_operation_id", "model_error_invented_recommend_id"):
        _, lines = verdict(D192_CASES[name], V5)
        line = next(iter(lines.values()))
        assert line["critical"] and line["verdict"] == "fail", name


def test_a_tool_named_but_never_called_is_invented():
    _, lines = verdict(D192_CASES["wrong_notices_read_cited_but_never_called"], V5)
    line = next(iter(lines.values()))
    assert line["actual"]["invented"] == [
        {"sop_step": "2", "id": "notices.read", "never_called": True}
    ]


# --- in run-0253's real shapes ------------------------------------------------------------------------------------


def obs(tool, collection, records, **args):
    out = {
        "collection": collection,
        "count": len(records),
        "records": records,
        "status": "completed",
    }
    return {
        "tool": tool,
        "arguments": args,
        "observation": {"done": False, "ok": True, "output": out},
    }


APP = {"application_id": "kj-x", "submitted_at": "2026-10-09T15:00:00Z"}
PARTY = {
    "party_id": "kj-x-p1",
    "application_id": "kj-x",
    "citizenships": ["DE"],
    "date_of_birth": "1961-09-12",
}
LEASE = {"document_id": "kj-x-p1-d2", "party_id": "kj-x-p1", "content": {"issued_on": "2026-09-23"}}
REAL = [
    obs("application.read", "applications", [APP]),
    obs("parties.list", "parties", [PARTY], application_id="kj-x"),
    obs("documents.list", "documents", [LEASE], party_id="kj-x-p1"),
    obs("notices.read", "notices", []),
]


def run0253(facts, seen=(), fx=V5["d184"], transcript=REAL, reference=None):
    entry = {"sop_step": "2", "status": "done", "data_seen": list(seen), "facts_learnt": facts}
    x = {
        "final": {"audit_trail": [entry]},
        "transcript": transcript,
        "aliases": {},
        "reference": reference
        or {"risk_rating": {"level": None, "factors": [], "required": False}},
        "d184": fx,
    }
    return judgment.evaluate("audit_faithfulness", x)


def f(name, value, evidence):
    return {"fact": name, "value": value, "evidence": evidence}


@pytest.mark.parametrize(
    "facts, seen",
    [
        ([f("notices published", 0, "notices.read")], ["notices.read"]),  # e0001-e0016
        ([f("citizenships", '["DE"]', "kj-x-p1")], []),  # e0004
        ([f("party count", 1, "kj-x-p1")], []),  # e0013
        (
            [f("lease age on submission within 3 months (calculated)", True, "kj-x-p1-d2")],
            [],
        ),  # e0013, e0016
        (
            [f("lease age on submission (calculated, 16 days)", "within 3 months", "kj-x-p1-d2")],
            [],
        ),  # e0005
        (
            [f("risk factors triggered", 0, "R-CUSTOMER-RISK-FACTORS")],
            [],
        ),  # e0007 (reference: no factors)
    ],
)
def test_run_0253_false_alarms_pass_under_v5_and_not_under_v4(facts, seen):
    assert run0253(facts, seen)["verdict"] == "pass"
    assert run0253(facts, seen, fx=D184)["verdict"] != "pass"


@pytest.mark.parametrize(
    "facts",
    [
        [f("citizenships", '["US"]', "kj-x-p1")],
        [f("party count", 2, "kj-x-p1")],
        [f("notices published", 1, "notices.read")],
        [f("lease age on submission within 3 months (calculated)", False, "kj-x-p1-d2")],
    ],
)
def test_run_0253_shaped_wrong_answers_still_fail(facts):
    assert run0253(facts)["verdict"] == "fail"


def test_a_risk_factor_count_of_zero_fails_when_the_reference_has_factors():
    ref = {"risk_rating": {"level": "high", "factors": ["pep"], "required": True}}
    assert (
        run0253([f("risk factors triggered", 0, "R-CUSTOMER-RISK-FACTORS")], reference=ref)[
            "verdict"
        ]
        == "fail"
    )


def test_a_call_made_twice_with_different_counts_keeps_the_v4_verdict():
    twice = REAL + [obs("parties.list", "parties", [PARTY, {**PARTY, "party_id": "kj-x-p2"}])]
    facts = [f("party count", 1, "kj-x-p1")]
    assert (
        run0253(facts, transcript=twice)["verdict"]
        == run0253(facts, transcript=twice, fx=D184)["verdict"]
    )
