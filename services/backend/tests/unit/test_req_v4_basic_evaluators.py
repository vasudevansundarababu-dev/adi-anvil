import pytest

from anvil.rlgym.catalog.eval_readiness import assess_mapping
from anvil.rlgym.scoring.basic_evaluators import evaluate
from anvil.rlgym.scoring.basic_registry import qualify, version_registry
from anvil.rlgym.v3.eval_plan import PlanVerificationError, check
from anvil.rlgym.v3.grade import grade_v4_case


@pytest.mark.parametrize("version", version_registry(), ids=lambda row: str(row["id"]))
def test_req_v4_examples_pass_and_planted_faults_fail(version):
    receipt = qualify(version)
    assert receipt["passed"], receipt
    assert not receipt["examples_confirmed"]


def test_req_v4_format_omits_content_without_a_checkable_shape():
    assert evaluate(14, {"result_kind": "human_review", "actual": None})["passed"] is None
    assert evaluate(14, {"result_kind": "number", "actual": True})["passed"] is False
    assert evaluate(14, {"result_kind": "write_up", "actual": "A short note"})["passed"] is True


def test_req_v4_registry_drift_keeps_the_step_and_field_in_the_receipt():
    published = version_registry()[0]
    mapping = [
        {
            "evaluator_sha256": published["sha256"],
            "evaluator_id": published["id"],
            "version": 2,
            "gap": None,
            "step": "Measure",
            "field": "result_kind",
        }
    ]
    checks, work = assess_mapping(mapping, {published["sha256"]: published})
    assert not checks
    assert work[0]["step"] == "Measure"
    assert work[0]["field"] == "result_kind"
    assert work[0]["status"] == "Blocked"


def test_req_v4_plan_checks_order_and_disagreement():
    rules = {
        "steps": [{"name": "Read", "needs_first": []}, {"name": "Finish", "needs_first": ["Read"]}],
        "decisions": [],
        "reviews": [],
        "safety_gates": [],
    }
    plan = {
        "version": 1,
        "offset": 0,
        "observed_facts": [],
        "steps": [{"kind": "step", "name": "Read"}, {"kind": "step", "name": "Finish"}],
    }
    good = check(rules, "Generic", [plan], [], val=lambda _: True)
    bad = check(rules, "Generic", [{**plan, "steps": plan["steps"][::-1]}], [], val=lambda _: False)
    assert good["versions"][0]["valid"] is True
    assert bad["versions"][0]["first_invalid"]["unmet"] == ["done:Read"]
    with pytest.raises(PlanVerificationError, match="disagree"):
        check(rules, "Generic", [plan], [], val=lambda _: False)


def test_req_v4_scoring_keeps_finishing_and_uses_the_same_credits():
    steps = [
        {
            "name": "Review",
            "result_kind": "data_read",
            "parts": ["order"],
            "mandatory": True,
            "finishing": False,
        },
        {
            "name": "Finish",
            "result_kind": "decision",
            "parts": ["authority"],
            "mandatory": True,
            "finishing": True,
        },
    ]
    rows = {
        "Review": {"passed": True, "parts": {"order": 0.5}},
        "Finish": {"passed": True, "parts": {"authority": 1}},
    }
    report = grade_v4_case(steps, rows, True, [], efficiency={"cost": 90})
    assert report["outcome"]["passed"]
    assert report["process"]["credit"] == sum(
        skill["credit"] for skill in report["skills"].values()
    )
    assert grade_v4_case(steps, rows, True, [], efficiency={"cost": 0})["score"] == report["score"]
    unsolved = grade_v4_case(steps, rows, False, [], efficiency={})
    assert not unsolved["outcome"]["passed"]
    assert unsolved["score"] < 1
    breached = grade_v4_case(steps, rows, True, [1], efficiency={})
    assert breached["score"] == 0
    assert breached["steps"] == report["steps"]
