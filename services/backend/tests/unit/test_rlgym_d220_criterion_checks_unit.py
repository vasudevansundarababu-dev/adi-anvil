"""D-220 (owner, 2 Dec 2026; c1-trigger-checks-contract §4): UC1's C1 "Scenario verification" grades the trigger result
and the three trigger checks. field_match takes fields[] with all: true and compare: by_id; the template's
declaredScale.criterionChecks is refused at activation when the RL Gym can't run it; a task rubric follows it at intake;
the key's `outputs` import; a criterion's check binds only its own configuration; the receipt names each field and each
check id. Neutral, UC1-shaped synthetic data (the contract's §7 values for TD-01, TD-02 and TD-04); no database (the
admission side is tests/e021/test_e021_d220_criterion_checks.py)."""

import copy

from test_rlgym_e021_template_v2_unit import PROFILE as BASE_PROFILE
from test_rlgym_e022_rubric_scoring_unit import FakeCursor

from anvil.rlgym.catalog import template_v2, templates
from anvil.rlgym.projects import export_v2
from anvil.rlgym.projects import service as projects
from anvil.rlgym.scoring import kinds, rubric, s7

# The contract's §3 check, verbatim.
C1_PARAMS = {
    "all": True,
    "fields": [
        {
            "field": "trigger_verification",
            "from_key": "outputs.trigger_verification",
            "compare": "exact",
        },
        {
            "field": "trigger_checks",
            "from_key": "outputs.trigger_checks",
            "compare": "by_id",
            "id_field": "id",
            "match": ["met"],
        },
    ],
}
C1 = {
    "kind": "field_match",
    "params": C1_PARAMS,
    "summary": "Trigger result and each trigger check's met value equal the key.",
}
IDS = ("credit_count", "distinct_senders", "ratio_to_average")


def checks(*met):
    return [{"id": i, "met": m} for i, m in zip(IDS, met)]


def key(verification, *met):
    return {
        "decision": "escalate",
        "outputs": {"trigger_verification": verification, "trigger_checks": checks(*met)},
    }


TD01 = key("met", True, True, True)  # TRG-US-1022: 10 credits, 6 senders, 5×
TD02 = key("not_met", False, False, False)  # TRG-US-1032
TD04 = key(
    "unable_to_verify", True, True, None
)  # TRG-US-1045: a history gap, so the ratio can't be told


def answer(verification, *met, observed=(10, 6, 5.0)):
    return {
        "decision": "escalate",
        "trigger_verification": verification,
        "trigger_checks": [
            {"id": i, "observed": o, "met": m} for i, o, m in zip(IDS, observed, met)
        ],
    }


def grade(final, k=TD01, params=C1_PARAMS):
    return kinds.grade({"kind": "field_match", "config": params}, {"final": final}, k)


# --- grading: fields[] with all: true, and by_id ---------------------------------------------------------------------


def test_every_field_and_every_check_matching_passes_and_says_so_per_field_and_id():
    v = grade(answer("met", True, True, True))
    assert v["verdict"] == "pass"
    assert v["detail"] == [
        "trigger_verification exact: matches",
        "trigger_checks[credit_count]: met matches",
        "trigger_checks[distinct_senders]: met matches",
        "trigger_checks[ratio_to_average]: met matches",
    ]
    assert v["expected"] == {
        "trigger_verification": "met",
        "trigger_checks": checks(True, True, True),
    }
    assert v["actual"]["trigger_verification"] == "met" and len(v["actual"]["trigger_checks"]) == 3


def test_one_checks_met_flipped_fails_and_the_line_names_that_check():
    v = grade(answer("met", True, True, False))
    assert v["verdict"] == "fail"
    assert "trigger_checks[ratio_to_average]: met differs (expected true, got false)" in v["detail"]
    assert "trigger_checks[credit_count]: met matches" in v["detail"]
    assert "trigger_verification exact: matches" in v["detail"]


def test_the_trigger_result_differing_fails_even_when_every_check_matches():
    v = grade(answer("not_met", True, True, True))
    assert v["verdict"] == "fail"
    assert 'trigger_verification exact: differs (expected "met", got "not_met")' in v["detail"]


def test_a_not_met_case_passes_on_its_own_key():
    assert grade(answer("not_met", False, False, False), TD02)["verdict"] == "pass"
    assert grade(answer("met", True, True, True), TD02)["verdict"] == "fail"


def test_null_is_cant_tell_never_false():
    # TD-04: the ratio can't be told. The agent must say null; false (not met) is a different answer.
    assert grade(answer("unable_to_verify", True, True, None), TD04)["verdict"] == "pass"
    v = grade(answer("unable_to_verify", True, True, False), TD04)
    assert v["verdict"] == "fail"
    assert "trigger_checks[ratio_to_average]: met differs (expected null, got false)" in v["detail"]
    v = grade(answer("met", True, True, None), TD01)
    assert (
        v["verdict"] == "fail"
        and "trigger_checks[ratio_to_average]: met differs (expected true, got null)" in v["detail"]
    )


def test_a_boolean_is_never_matched_by_a_word_or_a_number():
    for wrong in ("true", 1, "yes"):
        out = answer("met", True, True, True)
        out["trigger_checks"][0]["met"] = wrong
        assert grade(out)["verdict"] == "fail", wrong


def test_a_check_left_out_fails_an_extra_one_is_ignored_and_order_doesnt_matter():
    out = answer("met", True, True, True)
    out["trigger_checks"] = out["trigger_checks"][:2]
    v = grade(out)
    assert (
        v["verdict"] == "fail"
        and "trigger_checks[ratio_to_average]: missing from the output" in v["detail"]
    )
    out = answer("met", True, True, True)
    out["trigger_checks"] = list(reversed(out["trigger_checks"])) + [
        {"id": "velocity", "met": False}
    ]
    v = grade(out)
    assert v["verdict"] == "pass" and not any("velocity" in d for d in v["detail"])
    # Ids are matched ignoring case and outer spaces, as text compares.
    out = answer("met", True, True, True)
    out["trigger_checks"][0]["id"] = " Credit_Count "
    assert grade(out)["verdict"] == "pass"


def test_a_check_listed_twice_fails_rather_than_picking_one():
    out = answer("met", True, True, True)
    out["trigger_checks"].append({"id": "credit_count", "met": False})
    v = grade(out)
    assert (
        v["verdict"] == "fail"
        and "trigger_checks[credit_count]: listed 2 times in the output" in v["detail"]
    )


def test_an_answer_without_the_fields_fails_and_says_which():
    v = grade({"decision": "escalate", "trigger_verification": "met"})
    assert (
        v["verdict"] == "fail" and "trigger_checks: the output has no trigger_checks" in v["detail"]
    )
    v = grade({"decision": "escalate", "trigger_verification": "met", "trigger_checks": "all met"})
    assert (
        v["verdict"] == "fail" and "trigger_checks: the output's value is not a list" in v["detail"]
    )
    v = kinds.grade({"kind": "field_match", "config": C1_PARAMS}, {"final": None}, TD01)
    assert v["verdict"] == "fail" and v["detail"] == ["no final answer"]


def test_a_key_without_the_values_is_blocked_never_failed_or_passed():
    v = grade(answer("met", True, True, True), {"decision": "escalate"})
    assert v["verdict"] == "blocked"
    assert v["detail"] == [
        "the case key has no value for outputs.trigger_verification",
        "the case key has no value for outputs.trigger_checks",
    ]
    half = {"decision": "escalate", "outputs": {"trigger_verification": "met"}}
    assert grade(answer("met", True, True, True), half)["detail"] == [
        "the case key has no value for outputs.trigger_checks"
    ]
    # A key whose list can't be matched (an item without its id, or without met) is the key's gap: blocked.
    no_id = key("met", True, True, True)
    del no_id["outputs"]["trigger_checks"][1]["id"]
    v = grade(answer("met", True, True, True), no_id)
    assert v["verdict"] == "blocked" and "trigger_checks: a case key item has no id" in v["detail"]
    no_met = key("met", True, True, True)
    del no_met["outputs"]["trigger_checks"][2]["met"]
    v = grade(answer("met", True, True, True), no_met)
    assert (
        v["verdict"] == "blocked"
        and "trigger_checks[ratio_to_average]: the case key has no met" in v["detail"]
    )
    twice = key("met", True, True, True)
    twice["outputs"]["trigger_checks"].append({"id": "credit_count", "met": True})
    assert grade(answer("met", True, True, True), twice)["verdict"] == "blocked"


def test_blocked_outranks_fail_and_nothing_compared_is_never_a_pass():
    no_met = key("met", True, True, True)
    del no_met["outputs"]["trigger_checks"][2]["met"]
    assert grade(answer("not_met", True, True, True), no_met)["verdict"] == "blocked"
    v = kinds.field_match(
        {"all": True, "fields": []}, {"final": answer("met", True, True, True)}, TD01
    )
    assert v["verdict"] == "blocked"


def test_a_one_field_configuration_grades_exactly_as_before():
    one = {"field": "decision"}
    v = kinds.grade(
        {"kind": "field_match", "config": one}, {"final": {"decision": "Escalate "}}, TD01
    )
    assert v == {
        "verdict": "pass",
        "expected": "escalate",
        "actual": "Escalate ",
        "detail": ["decision exact: matches"],
    }
    v = kinds.grade({"kind": "field_match", "config": one}, {"final": {"decision": "close"}}, TD01)
    assert v["verdict"] == "fail" and v["detail"] == ["decision exact: differs"]
    v = kinds.grade({"kind": "field_match", "config": one}, {"final": {"decision": "close"}}, {})
    assert v["verdict"] == "blocked" and v["detail"] == ["the case key has no value for decision"]
    # by_id works on one field too.
    single = dict(C1_PARAMS["fields"][1])
    assert grade(answer("met", True, True, True), params=single)["verdict"] == "pass"
    assert grade(answer("met", True, False, True), params=single)["verdict"] == "fail"


# --- the configuration's params: what can be registered ---------------------------------------------------------------


def why(params):
    return kinds.problems({"kind": "field_match", "config": params})


def test_the_contracts_params_and_todays_configurations_are_valid():
    assert why(C1_PARAMS) == []
    assert why({"field": "decision"}) == []  # the only field_match params stored today
    assert why({"field": "score", "compare": "numeric", "tolerance": 0.5}) == []
    assert why({"field": "evidence_ids", "from_key": "evidence_ids", "compare": "subset"}) == []


def test_params_the_rl_gym_cant_grade_are_refused_with_the_reason():
    assert why({}) == ["field_match needs a field"]
    assert why({**C1_PARAMS, "all": False}) == [
        "fields[] is graded with all: true (pass only if every entry passes)"
    ]
    assert "fields[] is graded with all: true (pass only if every entry passes)" in why(
        {"fields": C1_PARAMS["fields"]}
    )
    assert why({"all": True, "fields": []}) == [
        "fields is a list of {field, from_key?, compare?, …}"
    ]
    assert why({**C1_PARAMS, "field": "decision"}) == [
        "field_match takes field or fields[], not both"
    ]
    assert why({**C1_PARAMS, "on_fail": "x"}) == [
        "with fields[], field_match takes only all and fields (not on_fail)"
    ]
    many = {"all": True, "fields": [{"field": f"f{i}"} for i in range(kinds.FIELDS_MAX + 1)]}
    assert why(many) == [f"fields lists {kinds.FIELDS_MAX + 1} entries; at most {kinds.FIELDS_MAX}"]
    twice = {"all": True, "fields": [{"field": "a"}, {"field": "a"}]}
    assert why(twice) == ["fields[1]: a is listed twice"]
    by_id = C1_PARAMS["fields"][1]
    assert why({"all": True, "fields": [{k: v for k, v in by_id.items() if k != "id_field"}]}) == [
        "fields[0] by_id needs id_field (the field the two lists are matched on)"
    ]
    assert why({"all": True, "fields": [{**by_id, "match": []}]}) == [
        "fields[0] by_id needs match: [the fields each matched item must equal], each named once"
    ]
    assert why({"all": True, "fields": [{**by_id, "match": ["met", "met"]}]}) == [
        "fields[0] by_id needs match: [the fields each matched item must equal], each named once"
    ]
    assert why({"all": True, "fields": [{**by_id, "match": ["id"]}]}) == [
        "fields[0] by_id's match doesn't name its id_field (the items are matched on it already)"
    ]
    assert why({"all": True, "fields": [{"field": "x", "id_field": "id"}]}) == [
        "fields[0] id_field and match go with compare: by_id"
    ]
    assert why({"all": True, "fields": [{"field": "x", "compare": "fuzzy"}]}) == [
        "fields[0] compare 'fuzzy' is not one of exact, set, subset, numeric, contains, by_id"
    ]
    assert why({"all": True, "fields": [{"field": "x", "weight": 2}]}) == [
        "fields[0] doesn't take weight"
    ]
    assert why({"field": "x", "all": True}) == ["all goes with fields[]"]


# --- activation: the template's criterion checks -----------------------------------------------------------------------


def profile(criterion_checks=None, **scale):
    p = copy.deepcopy(BASE_PROFILE)
    p["declaredScale"].update(scale)
    if criterion_checks is not None:
        p["declaredScale"]["criterionChecks"] = criterion_checks
    p["outputContract"]["properties"].update(
        {
            "trigger_verification": {"enum": ["met", "not_met", "unable_to_verify"]},
            "trigger_checks": {"type": "array"},
        }
    )
    return p


def doc(prof):
    return {template_v2.PROFILE_FIELD: prof, template_v2.REFUSE_FIELD: []}


def test_the_contracts_criterion_check_activates_and_names_its_configuration():
    prof = profile([{"id": "C1", "check": C1}])
    assert templates.v2_problems(doc(prof)) == []
    assert template_v2.template_criterion_checks(prof) == {"C1": C1}
    assert template_v2.check_criterion("C1", C1) == "field_match-c1"


def test_a_template_without_criterion_checks_reads_exactly_as_before():
    assert template_v2.template_criterion_checks(BASE_PROFILE) == {}
    assert template_v2.criterion_check_problems(BASE_PROFILE) == []
    assert templates.v2_problems(doc(profile())) == []


def test_a_criterion_check_the_rl_gym_cant_run_is_refused_at_activation():
    def problems(entries):
        return template_v2.criterion_check_problems(profile(entries))

    assert problems({"C1": C1}) == ["declaredScale.criterionChecks is a list of {id, check}"]
    assert problems([{"id": "C1", "check": C1, "label": "x"}]) == [
        "criterionChecks[0] is exactly {id, check}"
    ]
    assert problems([{"id": "", "check": C1}]) == ["criterionChecks[0] needs a criterion id"]
    assert problems([{"id": "C1", "check": C1}, {"id": "C1", "check": C1}]) == [
        "criterion C1: its check is declared twice"
    ]
    assert problems([{"id": "missed_routing", "check": C1}]) == [
        "criterion missed_routing: missed_routing is a critical failure; its check goes on the critical failure"
    ]
    assert problems([{"id": "C1", "check": {**C1, "label": "x"}}]) == [
        "criterion C1: its check is {kind, params, summary}, with no other keys"
    ]
    for summary in ("", " ", "x" * 301):
        assert problems([{"id": "C1", "check": {**C1, "summary": summary}}]) == [
            "criterion C1: its check's summary is 1–300 characters of plain words"
        ]
    assert problems([{"id": "C1", "check": {**C1, "kind": "judge"}}]) == [
        "criterion C1: its check's kind 'judge' is not one the RL Gym grades in process "
        "(field_match, trace, state, evidence, rules_cited)"
    ]
    for kind in ("query_result_equivalence", "plan_validate"):
        assert problems([{"id": "C1", "check": {**C1, "kind": kind}}]) == [
            f"criterion C1: its check's kind {kind!r} is not one the RL Gym grades in process "
            "(field_match, trace, state, evidence, rules_cited)"
        ]
    assert problems(
        [{"id": "C1", "check": {**C1, "kind": "evidence", "params": {"from_key": "evidence_ids"}}}]
    ) == ["criterion C1: its check's kind 'evidence' is not one of the template's grader kinds"]
    moded = {**C1, "params": {"mode": "must_not", "field": "owners", "must_not_be_empty": True}}
    assert problems([{"id": "C1", "check": moded}]) == [
        "criterion C1: its check's params are an object with no mode (modes are the critical failures' checks)"
    ]
    assert problems([{"id": "C1", "check": {**C1, "params": {**C1_PARAMS, "all": False}}}]) == [
        "criterion C1: fields[] is graded with all: true (pass only if every entry passes)"
    ]
    big = {
        "all": True,
        "fields": [{"field": f"f{i}", "from_key": "outputs." + "x" * 500} for i in range(20)],
    }
    assert any(
        "at most 8192 (JCS)" in w for w in problems([{"id": "C1", "check": {**C1, "params": big}}])
    )
    # The template profile is camelCase; the rubric's spelling there is refused, never silently ignored.
    p = profile()
    p["declaredScale"]["criterion_checks"] = [{"id": "C1", "check": C1}]
    assert template_v2.criterion_check_problems(p) == [
        "declaredScale.criterion_checks: the template profile states criterion checks as criterionChecks (camelCase); "
        "criterion_checks is the task rubric's spelling"
    ]
    assert templates.v2_problems(doc(p)) == template_v2.criterion_check_problems(p)


# --- intake: the task rubric follows its template's criterion checks ---------------------------------------------------


def task_rubric(c1_grader=None, **c1):
    return {
        "criteria": [
            {
                "criterion_id": "C1",
                "points": 50,
                "award": "all_or_zero",
                "grader": c1_grader or {"kind": "field_match", "criterion": "field_match-c1"},
                **c1,
            },
            {
                "criterion_id": "C3",
                "points": 50,
                "award": "all_or_zero",
                "grader": {"kind": "field_match"},
            },
        ],
        "pass_mark": 75,
        "critical_failures": [
            {
                "id": "missed_routing",
                "text": "Missed mandatory routing",
                "grader": {"kind": "trace"},
            }
        ],
    }


def test_a_rubric_naming_its_checks_criterion_is_accepted_without_a_copy():
    prof = profile([{"id": "C1", "check": C1}])
    assert template_v2.rubric_criterion_check_problems(task_rubric(), prof) == []
    # A copy is allowed when it is the template's as written (key order and the summary don't matter).
    reordered = {
        "summary": "other words",
        "params": dict(reversed(list(C1_PARAMS.items()))),
        "kind": "field_match",
    }
    assert template_v2.rubric_criterion_check_problems(task_rubric(check=reordered), prof) == []
    in_scale = task_rubric()
    in_scale["declared_scale"] = {"criterion_checks": [{"id": "C1", "check": copy.deepcopy(C1)}]}
    assert template_v2.rubric_criterion_check_problems(in_scale, prof) == []


def test_a_rubric_that_doesnt_follow_its_templates_criterion_check_is_refused():
    prof = profile([{"id": "C1", "check": C1}])
    assert template_v2.rubric_criterion_check_problems(
        task_rubric({"kind": "field_match"}), prof
    ) == ["criterion C1: its grader must be {kind: field_match, criterion: field_match-c1}"]
    flipped = copy.deepcopy(C1)
    flipped["params"]["fields"][1]["match"] = ["met", "observed"]
    assert template_v2.rubric_criterion_check_problems(task_rubric(check=flipped), prof) == [
        "criterion C1: the rubric's copy of its check isn't its template's as written"
    ]
    no_c1 = task_rubric()
    no_c1["criteria"] = no_c1["criteria"][1:]
    assert template_v2.rubric_criterion_check_problems(no_c1, prof) == [
        "criterion C1: the template checks it, and the rubric has no criterion C1"
    ]
    stray = task_rubric()
    stray["criteria"][1]["check"] = C1
    assert template_v2.rubric_criterion_check_problems(stray, prof) == [
        "criterion C3: the rubric carries a check its template doesn't declare"
    ]
    # rubric_check_problems (what intake runs) includes them.
    assert template_v2.rubric_check_problems(task_rubric({"kind": "field_match"}), prof) == [
        "criterion C1: its grader must be {kind: field_match, criterion: field_match-c1}"
    ]


# --- the key: expected.outputs ----------------------------------------------------------------------------------------


def test_the_keys_outputs_import_when_they_are_output_contract_fields():
    fields = template_v2.output_fields(profile())
    assert export_v2._key_problems("TRG-US-1022", TD01, None, fields) == []
    assert export_v2._key_problems("TRG-US-1022", TD01, None, None) == []
    assert export_v2._key_problems(
        "TRG-US-1022", {"decision": "escalate", "outputs": {"risk": 3}}, None, fields
    ) == ["case TRG-US-1022: expected.outputs.risk is not a field of the output contract"]
    for bad in ({}, [], "met"):
        assert export_v2._key_problems(
            "TRG-US-1022", {"decision": "escalate", "outputs": bad}, None, fields
        ) == [
            "case TRG-US-1022: expected.outputs is {output field: value}, the fields a configuration compares"
        ]
    # Anything else a grader doesn't read is still refused.
    assert export_v2._key_problems(
        "TRG-US-1022", {"decision": "escalate", "trigger_checks": []}, None, fields
    ) == ["case TRG-US-1022: expected.trigger_checks is not read by any grader"]


# --- binding: a criterion's check binds only its own configuration -----------------------------------------------------


def test_a_criterion_with_a_check_fits_only_its_own_configuration():
    reserved = {"field_match-c1": "C1"}
    fit = projects.check_fit
    assert (
        fit("C1", C1, "field_match", "field_match-c1", copy.deepcopy(C1_PARAMS), reserved) is None
    )
    assert "criterion field_match-decision vs field_match-c1" in fit(
        "C1", C1, "field_match", "field_match-decision", {"field": "decision"}, reserved
    )
    loose = copy.deepcopy(C1_PARAMS)
    loose["fields"][1]["match"] = ["met", "observed"]
    assert "doesn't grade C1's check" in fit(
        "C1", C1, "field_match", "field_match-c1", loose, reserved
    )


def test_another_criterion_never_binds_a_criterion_checks_configuration():
    reserved = {"field_match-c1": "C1"}
    assert projects.check_fit("C3", None, "field_match", "field_match-c1", C1_PARAMS, reserved) == (
        "it is C1's check configuration"
    )
    assert (
        projects.check_fit(
            "C3", None, "field_match", "field_match-decision", {"field": "decision"}, reserved
        )
        is None
    )
    # Without the template's checks (KYC, or a template before D-220), exactly as before.
    assert projects.check_fit("C3", None, "field_match", "field_match-c1", C1_PARAMS) is None


# --- scoring: the receipt names each field and each check id -----------------------------------------------------------


def frozen():
    p, why_not = s7.declared(task_rubric())
    assert why_not is None
    params = {
        "C1": C1_PARAMS,
        "C3": {"field": "decision"},
        "missed_routing": {"from_key": "events"},
    }
    graders = {
        cid: {
            "kind": g["kind"],
            "config": params[cid],
            "configuration_id": f"neutral:{cid.lower()}",
            "configuration_version": 1,
            "config_sha256": "c" * 64,
        }
        for cid, g in p["graders"].items()
    }
    return {**p, "graders": graders, "plugins": {}}


def score(k, final):
    c = FakeCursor()
    b = {"transcript": [], "final_output": final, "snapshots": {"start": {}, "end": {}}}
    out = rubric.score_case(
        c,
        "ws",
        {"id": "e1", "run_id": "r", "case_id": "TRG-US-1022", "task_id": "T1", "task_revision": 2},
        {"id": "p1"},
        {},
        {"sealed_sha256": "s", "bundle_ref": "b"},
        b,
        {**k, "events": []},
        frozen(),
    )
    rows = {p[3]: p for t, p in c.rows if t.startswith("scoring.criterion_receipts")}
    return out, rows


def test_c1s_receipt_shows_the_per_field_detail_and_the_points():
    out, rows = score(TD01, answer("met", True, True, True))
    r = rows["C1"]
    assert r[6] == "pass" and r[4] == "neutral:c1"
    assert r[10].obj == [
        "trigger_verification exact: matches",
        "trigger_checks[credit_count]: met matches",
        "trigger_checks[distinct_senders]: met matches",
        "trigger_checks[ratio_to_average]: met matches",
        "field_match: pass = 50 of 50 points",
    ]
    line = r[12].obj[0]
    assert line["expected"] == {
        "trigger_verification": "met",
        "trigger_checks": checks(True, True, True),
    }
    out, rows = score(TD01, answer("met", True, True, False))
    assert rows["C1"][6] == "fail" and out["passed"] is False
    assert (
        "trigger_checks[ratio_to_average]: met differs (expected true, got false)"
        in rows["C1"][10].obj
    )
    assert rows["C1"][10].obj[-1] == "field_match: fail = 0 of 50 points"
    # C3 (decision) is graded as before, beside it.
    assert rows["C3"][6] == "pass" and rows["C3"][10].obj[0] == "decision exact: matches"
