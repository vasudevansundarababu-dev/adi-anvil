import json

from anvil.config import ROOT
from anvil.rlgym.v3.trace_skills import for_check, profile, vocabulary


def test_req_p5_trace_links_skill_to_executed_check_and_cited_read():
    schema = json.loads((ROOT / "contracts/studio-v3/schemas/verdict.v1.schema.json").read_bytes())
    assert (
        list(vocabulary())
        == schema["properties"]["checks"]["items"]["properties"]["skills"]["items"]["enum"]
    )
    trace = {
        "facts": [
            {"field": "from_document", "value": 3, "citation": {"call_id": "a"}},
            {"field": "from_table", "value": 5, "citation": {"call_id": "b"}},
            {"field": "unused", "value": 9, "citation": {"call_id": "c"}},
        ],
        "calls": [
            {"call_id": "a", "tool": "document.read", "effect": "READ"},
            {"call_id": "b", "tool": "data.query", "effect": "READ"},
            {"call_id": "c", "tool": "clock.now", "effect": "READ"},
        ],
    }
    check = {"id": "calculated", "result_type": "number", "skills": ["pattern_analysis"]}
    binding = {"kind": "rule_engine"}
    result = {"facts_used": ["from_document", "from_table"], "clauses": ["C1"]}
    path = {"evidence": "pass", "rules": "pass", "order": "pass"}
    assert for_check(trace, check, binding, result, path, {}, False) == []
    credited = for_check(
        trace, check, binding, result, path, {"executed_checks": {"calculated"}}, False
    )
    assert credited == [
        "tool_call",
        "data_retrieval",
        "document_extraction",
        "rule_selection",
        "rule_application",
        "evidence_grounding",
        "plan_order",
        "calculation",
    ]


def test_req_p5_profile_counts_distinct_scored_cases_and_retains_low_count_state():
    def verdict(outcome="PASS", state="scored"):
        return {
            "case": {"status": state},
            "checks": [{"verdict": outcome, "skills": ["tool_call"]}],
        }

    insufficient = profile([("single", verdict())] * 10)["tool_call"]
    assert (insufficient["status"], insufficient["value"], insufficient["denominator"]) == (
        "unmeasured",
        None,
        1,
    )
    cases = [(str(n), verdict()) for n in range(10)]
    mixed = profile(
        [*cases, ("0", verdict("WRONG")), ("harness_failure", verdict(state="EXCLUDED"))]
    )
    assert mixed["tool_call"] == {
        "status": "measured",
        "value": 95.0,
        "denominator": 10,
        "reason": None,
    }
    assert mixed["temporal"]["status"] == "unmeasured"
