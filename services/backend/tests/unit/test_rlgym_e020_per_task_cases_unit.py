"""E-020 §6 (2, 3) / E-022: a suite runs each task's own cases as (task, case) pairs (never a split by application_type,
never merged across tasks), and a task's rubric has a declared scale: AML's 4 × 25 all or zero, pass at 75, critical
controls; KYC's written S7 is read as before."""

from anvil.rlgym.runs import sampling
from anvil.rlgym.scoring import s7

PLAN = {"sampling_seed": 7, "untagged_cases": False}
CATALOG = (
    [{"case_id": f"I01-0{i}", "edge_cases": [], "completeness": "complete"} for i in range(1, 7)]
    + [{"case_id": "R01-01", "edge_cases": [], "completeness": "complete"}]
    + [
        {
            "case_id": "kyc-1",
            "application_type": "individual",
            "completeness": "complete",
            "edge_cases": [],
        }
    ]
)


def ref(case_id, version=3):
    return {
        "dataset_alias": "aml-cases",
        "dataset_version": version,
        "case_id": case_id,
        "sha256": "a" * 64,
    }


def own(task_id, revision, *case_ids):
    """A task that brings its own cases, as the v2 import writes its selector (case ids plus each case_ref)."""
    return {
        "task_id": task_id,
        "revision": revision,
        "case_selector": {"case_ids": list(case_ids), "case_refs": {c: ref(c) for c in case_ids}},
    }


I01 = own("I01", 1, *(f"I01-0{i}" for i in range(1, 7)))
# R01 lists a case no catalog has ("R01-09") and one id I01 doesn't use; X01 lists the same id as R01 ("C-01").
R01 = own("R01", 2, "R01-01", "R01-09", "C-01")
X01 = own("X01", 1, "C-01")
KYC = {"task_id": "K1", "revision": 1, "case_selector": {"application_type": "individual"}}


def test_a_suite_of_per_task_tasks_runs_exactly_their_cases_as_pairs():
    picked, counts, short = sampling.select_cases(PLAN, [], CATALOG, [R01, I01])
    # Task order, then each task's own order; the environment's case list is never consulted (R01-09 isn't in it).
    assert [(c["own_task"]["task_id"], c["case_id"]) for c in picked] == [
        *(("I01", f"I01-0{i}") for i in range(1, 7)),
        ("R01", "R01-01"),
        ("R01", "R01-09"),
        ("R01", "C-01"),
    ]
    assert counts == {"task:I01": 6, "task:R01": 3} and short == []
    assert picked[0]["case_ref"] == ref("I01-01") and picked[-1]["own_task"] == {
        "task_id": "R01",
        "revision": 2,
    }


def test_two_tasks_listing_the_same_case_id_get_one_episode_each_with_their_own_task():
    picked, counts, _ = sampling.select_cases(PLAN, [], CATALOG, [X01, R01])
    same = [c for c in picked if c["case_id"] == "C-01"]
    assert [c["own_task"]["task_id"] for c in same] == ["R01", "X01"]
    specs, unmatched = sampling.expand(PLAN, picked, [X01, R01], [], [("m", 1)], 1)
    assert unmatched == []
    assert [
        (s["task"]["task_id"], s["case"]["case_id"])
        for s in specs
        if s["case"]["case_id"] == "C-01"
    ] == [("R01", "C-01"), ("X01", "C-01")]


def test_each_case_goes_to_the_task_that_lists_it_never_by_type():
    pairs, _ = sampling.own_pairs([I01, R01, KYC])
    assert {
        sampling.match_task(p, [I01, R01, KYC], 7)["task_id"]
        for p in pairs
        if p["case_id"] == "R01-01"
    } == {"R01"}
    # A pair belongs to its task's revision: another revision of the task doesn't take it.
    assert sampling.match_task(pairs[0], [{**I01, "revision": 2}], 7) is None
    # A catalog case goes to a task sampled by type, never to a task that brings its own cases (even with that id).
    assert sampling.match_task(CATALOG[-1], [I01, R01, KYC], 7)["task_id"] == "K1"
    assert sampling.match_task(CATALOG[0], [I01, R01, KYC], 7) is None
    assert sampling.match_task(CATALOG[-1], [I01, R01], 7) is None


def test_keys_are_the_tasks_own_so_studios_scorer_is_not_asked():
    asked = []
    selected, _, _, excluded = sampling.select_checked(
        PLAN,
        [],
        CATALOG,
        [I01],
        lambda ids: asked.append(ids) or [],
        gradable_for=lambda ids: asked.append(ids) or [],
    )
    assert len(selected) == 6 and excluded == [] and asked == []


def test_a_mixed_suite_samples_only_its_typed_tasks_and_asks_studio_only_about_those():
    cells = [
        {
            "cell_key": "individual|complete",
            "quota": 1,
            "dimension_values": {"application_type": "individual", "completeness": "complete"},
        }
    ]
    asked = []
    selected, counts, short, _ = sampling.select_checked(
        {**PLAN, "untagged_cases": True},
        cells,
        CATALOG,
        [X01, KYC],
        lambda ids: asked.append(list(ids)) or list(ids),
        gradable_for=lambda ids: asked.append(list(ids)) or list(ids),
    )
    assert [c["case_id"] for c in selected] == ["C-01", "kyc-1"] and counts == {
        "task:X01": 1,
        "individual|complete": 1,
    }
    assert asked == [["kyc-1"], ["kyc-1"]] and short == []


def test_kyc_tasks_without_case_ids_are_sampled_as_before():
    assert (
        not sampling.per_task([KYC])
        and not sampling.per_task([I01, KYC])
        and sampling.per_task([I01, R01])
    )
    assert sampling.task_case_ids(KYC) == [] and sampling.own_cases(KYC) == []
    assert sampling.own_cases(X01) == [{"case_id": "C-01", "case_ref": ref("C-01")}]


# contracts-e022 draft 2 §9 (Authoring's rubric body): criteria with their own award, pass_mark in points, controls.
AML_RUBRIC = {
    "criteria": [
        {
            "criterion_id": c,
            "text": c,
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "field_match"},
        }
        for c in ("verify", "evidence", "priority", "handoff")
    ],
    "pass_mark": 75,
    "critical_failures": [
        {"id": "missed_routing", "text": "Missed mandatory routing", "grader": {"kind": "trace"}},
        {
            "id": "false_completion",
            "text": "False claim of completed routing",
            "grader": {"kind": "state"},
        },
    ],
}


def test_aml_all_or_zero_pass_at_75_with_critical_controls():
    prof, why = s7.profile(AML_RUBRIC)
    assert why is None and prof["source"] == "rubric" and prof["scale"] == "declared"
    assert prof["max_points"] == 100 and prof["threshold_points"] == 75
    assert prof["weights"]["missed_routing"] == 0 and "false_completion" in prof["critical"]
    ok = {
        "verify": "pass",
        "evidence": "pass",
        "priority": "pass",
        "handoff": "fail",
        "missed_routing": "pass",
        "false_completion": "pass",
    }
    out = s7.outcome(prof, ok, {})
    assert out["points"] == 75 and out["passed"] and out["max_points"] == 100
    # UC1 §10's example: verification and evidence right, routing wrong → 50/100, mandatory action failed
    bad = {**ok, "priority": "fail", "missed_routing": "fail"}
    out = s7.outcome(prof, bad, {})
    assert (
        out["points"] == 50 and not out["passed"] and out["critical_failed"] == ["missed_routing"]
    )
    # 75 points, but a false claim of completed routing fails the case whatever its points
    out = s7.outcome(prof, {**ok, "false_completion": "fail"}, {})
    assert out["points"] == 75 and not out["passed"]
    # partial earns nothing in an all-or-zero scale
    assert s7.outcome(prof, {**ok, "handoff": "partial"}, {})["points"] == 75


def anchored(cid, *levels):
    return {
        "criterion_id": cid,
        "points": levels[0],
        "award": "anchored",
        "grader": {"kind": "judge"},
        "anchors": [{"points": p, "description": f"{p} points"} for p in levels],
    }


def test_anchored_awards_map_pass_partial_fail_to_their_three_levels():
    prof, why = s7.profile(
        {"criteria": [anchored("a", 5, 2, 0), anchored("b", 5, 2, 0)], "pass_mark": 8}
    )
    assert why is None and prof["max_points"] == 10
    assert s7.outcome(prof, {"a": "pass", "b": "partial"}, {})["points"] == 7
    assert not s7.outcome(prof, {"a": "pass", "b": "partial"}, {})["passed"]
    # A mixed rubric: each criterion keeps its own award.
    mixed, _ = s7.profile(
        {"criteria": [anchored("a", 5, 2, 0), AML_RUBRIC["criteria"][0]], "pass_mark": 20}
    )
    assert s7.outcome(mixed, {"a": "partial", "verify": "pass"}, {})["points"] == 27


def test_rubrics_the_rl_gym_cant_grade_exactly_are_refused_not_guessed():
    def why(rubric):
        return s7.profile(rubric)[1]

    weighted = {
        "criteria": [
            {
                "criterion_id": "m",
                "points": 50,
                "award": "weighted",
                "grader": {"kind": "field_match"},
            }
        ],
        "pass_mark": 50,
    }
    assert "award 'weighted' is not graded yet" in why(weighted)
    assert "exactly three anchor levels" in why({"criteria": [anchored("a", 5, 0)], "pass_mark": 5})
    assert "must run from the criterion's" in why(
        {"criteria": [anchored("a", 4, 2, 0) | {"points": 5}], "pass_mark": 5}
    )
    assert "pass_mark" in why({**AML_RUBRIC, "pass_mark": 120})
    assert "positive" in why(
        {"criteria": [{"criterion_id": "z", "points": 0, "award": "all_or_zero"}], "pass_mark": 1}
    )
    dup = {**AML_RUBRIC, "critical_failures": [{"id": "verify", "grader": {"kind": "state"}}]}
    assert "repeated criterion or control ids: verify" in why(dup)


def test_kyc_written_s7_is_read_as_before():
    kyc = {
        "criteria": [{"id": "a", "weight": 5, "critical": True}, {"id": "b", "weight": 5}],
        "scoringRule": "5 points for pass, 2 for partial, 0 for fail. Maximum 10 points. The pass threshold is 8",
    }
    prof, why = s7.profile(kyc)
    assert (
        why is None
        and prof["source"] == "S7"
        and prof["anchors"] == {"pass": 5, "partial": 2, "fail": 0}
    )
