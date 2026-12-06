"""E-023 (owner, 2 Dec 2026: "a task is the job and the cases are the queue"): a suite whose tasks bring their own cases
runs every case each task brings, or, for a pilot, only the first N cases of each variation (in Authoring's order) or
listed case ids. The readiness report sums one task's cases per variation. Plans saved before keep their hash."""

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.results import report
from anvil.rlgym.runs import sampling
from anvil.rlgym.suites import service as suites


def ref(case_id):
    return {
        "dataset_alias": "aml-cases",
        "dataset_version": 3,
        "case_id": case_id,
        "sha256": "a" * 64,
    }


def job(task_id, revision, queue):
    """A job task: its queue of (case id, variation) in Authoring's order, as the v2 import writes its selector."""
    ids = [c for c, _ in queue]
    variants = {c: v for c, v in queue if v}
    return {
        "task_id": task_id,
        "revision": revision,
        "case_selector": {
            "case_ids": ids,
            "case_refs": {c: ref(c) for c in ids},
            **({"case_variants": variants} if variants else {}),
        },
    }


# Each variation's document case comes first; N-01 names no variation (one group of its own).
UC1 = job(
    "UC1",
    3,
    [
        ("D-01", "document"),
        ("L-01", "late_receipt"),
        ("L-02", "late_receipt"),
        ("L-03", "late_receipt"),
        ("W-01", "wrong_route"),
        ("W-02", "wrong_route"),
        ("N-01", None),
    ],
)
# A task imported before E-023: no variations on its selector.
OLD = job("OLD", 1, [("C-01", None), ("C-02", None)])


def ids(task, sel):
    return [c["case_id"] for c in sampling.own_cases(task, {"own_cases": sel})]


def test_without_a_selection_a_task_runs_every_case_it_brings():
    every = ["D-01", "L-01", "L-02", "L-03", "W-01", "W-02", "N-01"]
    assert [c["case_id"] for c in sampling.own_cases(UC1)] == every
    assert ids(UC1, None) == every and sampling.own_selection({"own_cases": None}) is None
    picked, counts, short = sampling.select_cases(
        {"sampling_seed": 7, **suites.DEFAULT_PLAN}, [], [], [UC1, OLD]
    )
    assert counts == {"task:OLD": 2, "task:UC1": 7} and short == [] and len(picked) == 9


def test_the_first_n_of_each_variation_keep_authorings_order():
    assert ids(UC1, {"per_variant": 1}) == ["D-01", "L-01", "W-01", "N-01"]
    assert ids(UC1, {"per_variant": 2}) == ["D-01", "L-01", "L-02", "W-01", "W-02", "N-01"]
    assert ids(UC1, {"per_variant": 10}) == ["D-01", "L-01", "L-02", "L-03", "W-01", "W-02", "N-01"]
    # A task whose cases name no variation is one group (the checklist names it; see below).
    assert ids(OLD, {"per_variant": 1}) == ["C-01"]


def test_listed_case_ids_ignore_case_and_keep_authorings_order():
    assert ids(UC1, {"case_ids": ["w-02", "D-01"]}) == ["D-01", "W-02"]
    assert ids(OLD, {"case_ids": ["w-02", "D-01"]}) == []


def test_a_pilot_selects_per_task_pairs_with_their_refs():
    plan = {"sampling_seed": 7, **suites.DEFAULT_PLAN, "own_cases": {"per_variant": 1}}
    picked, counts, short = sampling.select_cases(plan, [], [], [UC1, OLD])
    assert counts == {"task:OLD": 1, "task:UC1": 4} and short == []
    assert [(c["own_task"]["task_id"], c["case_id"]) for c in picked] == [
        ("OLD", "C-01"),
        ("UC1", "D-01"),
        ("UC1", "L-01"),
        ("UC1", "W-01"),
        ("UC1", "N-01"),
    ]
    assert picked[1]["case_ref"] == ref("D-01")
    # The checked selection (admission's) takes the same pairs and asks Studio about none of them.
    asked = []
    selected, counts2, _, excluded = sampling.select_checked(
        plan,
        [],
        [],
        [UC1, OLD],
        lambda x: asked.append(x) or [],
        gradable_for=lambda x: asked.append(x) or [],
    )
    assert [c["case_id"] for c in selected] == [c["case_id"] for c in picked] and counts2 == counts
    assert excluded == [] and asked == []


@pytest.mark.parametrize(
    "sel,why",
    [
        ("10", 'Own cases is every case (null), {"per_variant": n} or {"case_ids": [...]}'),
        ({}, 'Own cases is every case (null), {"per_variant": n} or {"case_ids": [...]}'),
        (
            {"per_variant": 1, "case_ids": ["C-01"]},
            'Own cases is every case (null), {"per_variant": n} or {"case_ids": [...]}',
        ),
        ({"first": 3}, 'Own cases is every case (null), {"per_variant": n} or {"case_ids": [...]}'),
        ({"per_variant": 0}, "Cases per variation is a whole number from 1 to 1000"),
        ({"per_variant": 1001}, "Cases per variation is a whole number from 1 to 1000"),
        ({"per_variant": True}, "Cases per variation is a whole number from 1 to 1000"),
        ({"per_variant": "10"}, "Cases per variation is a whole number from 1 to 1000"),
        ({"per_variant": 2.5}, "Cases per variation is a whole number from 1 to 1000"),
        ({"case_ids": []}, "Case ids are a list of 1 to 2000 task case ids"),
        ({"case_ids": ["C-01", " "]}, "Case ids are a list of 1 to 2000 task case ids"),
        ({"case_ids": "C-01"}, "Case ids are a list of 1 to 2000 task case ids"),
        (
            {"case_ids": [f"C-{i}" for i in range(2001)]},
            "Case ids are a list of 1 to 2000 task case ids",
        ),
        ({"case_ids": ["C-01", "c-01"]}, "Each case id is listed once (ignoring case)"),
    ],
)
def test_a_selection_the_rlgym_does_not_read_is_refused_when_the_plan_is_written(sel, why):
    assert sampling.own_selection_shape_problem(sel) == why
    with pytest.raises(GymError) as e:
        suites.validate_plan({**suites.DEFAULT_PLAN, "own_cases": sel})
    assert e.value.code == "VALIDATION_FAILED" and e.value.message == why
    assert e.value.details == {"field": "own_cases"}


@pytest.mark.parametrize(
    "sel", [None, {"per_variant": 1}, {"per_variant": 1000}, {"case_ids": ["C-01"]}]
)
def test_the_selections_the_rlgym_reads_pass(sel):
    assert sampling.own_selection_shape_problem(sel) is None
    suites.validate_plan({**suites.DEFAULT_PLAN, "own_cases": sel})


def test_the_checklist_names_what_the_suites_tasks_cannot_run():
    plan = lambda sel: {"own_cases": sel}  # noqa: E731
    assert sampling.own_selection_problems(plan(None), [UC1]) == []
    assert sampling.own_selection_problems(plan({"per_variant": 2}), [UC1]) == []
    assert sampling.own_selection_problems(plan({"case_ids": ["d-01", "C-02"]}), [UC1, OLD]) == []
    assert sampling.own_selection_problems(plan({"case_ids": ["D-01", "Z-99"]}), [UC1]) == [
        "No task of this suite brings case Z-99"
    ]
    many = [f"Z-{i:02d}" for i in range(12)]
    assert sampling.own_selection_problems(plan({"case_ids": many}), [UC1]) == [
        "No task of this suite brings case " + ", ".join(many[:10]) + " (and 2 more)"
    ]
    assert sampling.own_selection_problems(plan({"per_variant": 1}), [UC1, OLD]) == [
        "Cases per variation needs each case's variation, and these tasks' cases name none: OLD "
        "(import them again from Authoring)"
    ]
    kyc = {"task_id": "K1", "revision": 1, "case_selector": {"application_type": "individual"}}
    assert sampling.own_selection_problems(plan({"per_variant": 1}), [kyc]) == [
        "Own cases applies to tasks that bring their own cases, and this suite has none"
    ]
    assert sampling.own_selection_problems(plan({"per_variant": 0}), [UC1]) == [
        "Cases per variation is a whole number from 1 to 1000"
    ]


def test_the_selection_in_words():
    assert sampling.own_selection_label({}) == "every case each task brings"
    assert (
        sampling.own_selection_label({"own_cases": {"per_variant": 1}})
        == "the first 1 case of each variation"
    )
    assert (
        sampling.own_selection_label({"own_cases": {"per_variant": 10}})
        == "the first 10 cases of each variation"
    )
    assert sampling.own_selection_label({"own_cases": {"case_ids": ["C-01"]}}) == "1 listed case"
    assert (
        sampling.own_selection_label({"own_cases": {"case_ids": ["C-01", "C-02"]}})
        == "2 listed cases"
    )


def test_case_variants_read_only_named_variations():
    assert sampling.case_variants(UC1) == {
        "D-01": "document",
        "L-01": "late_receipt",
        "L-02": "late_receipt",
        "L-03": "late_receipt",
        "W-01": "wrong_route",
        "W-02": "wrong_route",
    }
    assert sampling.case_variants(OLD) == {} and sampling.case_variants(None) == {}
    odd = {"case_selector": {"case_ids": ["A"], "case_variants": {"A": "", "B": 3, "C": "x"}}}
    assert sampling.case_variants(odd) == {"C": "x"}
    assert sampling.case_variants({"case_selector": {"case_variants": ["x"]}}) == {}


def test_a_plan_without_a_selection_keeps_the_hash_it_had():
    before = {
        k: suites.DEFAULT_PLAN[k]
        for k in (
            "sample_size",
            "stratify_by",
            "completeness_quotas",
            "required_edges",
            "sampling_seed",
            "missing_policy",
        )
    }
    assert suites.plan_content(suites.DEFAULT_PLAN) == before
    assert suites.plan_content({**suites.DEFAULT_PLAN, "own_cases": None}) == before
    pilot = suites.plan_content({**suites.DEFAULT_PLAN, "own_cases": {"per_variant": 10}})
    assert pilot == {**before, "own_cases": {"per_variant": 10}}


def attempt(n, outcome="passed", score=100, critical=()):
    return {"attempt": n, "outcome": outcome, "score": score, "critical_failed": list(critical)}


def test_the_readiness_report_sums_a_tasks_cases_per_variation_in_order():
    rows = [
        {
            "case_id": "D-01",
            "variant": "document",
            "passed_all": True,
            "attempts": [attempt(1), attempt(2), attempt(3)],
        },
        {
            "case_id": "L-01",
            "variant": "late_receipt",
            "passed_all": False,
            "attempts": [
                attempt(1, "failed", 50, ["missed_routing"]),
                attempt(2),
                attempt(3, "environment_error", None),
            ],
        },
        {
            "case_id": "L-02",
            "variant": "late_receipt",
            "passed_all": True,
            "attempts": [attempt(1), attempt(2, score=75), attempt(3)],
        },
        {"case_id": "N-01", "passed_all": False, "attempts": [attempt(1, "not_scored", None)]},
    ]
    assert report.by_variant(rows) == [
        {
            "variant": "document",
            "case_count": 1,
            "cases_passing_all_attempts": 1,
            "critical_failures": 0,
            "environment_errors": 0,
            "average": 100.0,
        },
        {
            "variant": "late_receipt",
            "case_count": 2,
            "cases_passing_all_attempts": 1,
            "critical_failures": 1,
            "environment_errors": 1,
            "average": round((50 + 100 + 100 + 75 + 100) / 5, 2),
        },
        {
            "variant": None,
            "case_count": 1,
            "cases_passing_all_attempts": 0,
            "critical_failures": 0,
            "environment_errors": 0,
            "average": None,
        },
    ]
    assert report.by_variant([]) == []
