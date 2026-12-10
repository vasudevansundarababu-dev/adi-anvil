from anvil.rlgym.results import report


def _inputs(_):
    return {
        "problem": {"goal_routes": ["close_case"], "initial_facts": []},
        "domain": {
            "actions": {
                "route:close_case": {
                    "target": "close_case",
                    "target_type": "route",
                    "adds": ["route-close_case"],
                }
            }
        },
        "operations": {"route:close_case": {"operation_id": "route.close_case"}},
        "truth": {
            "expected": [{"check_id": "review", "applies": True}],
        },
    }


def _retained(faithful, ordered, execution, check="PASS"):
    return {
        "governed_verdict": {
            "case": {
                "case_pass": False,
                "faithful": faithful,
                "decision": "close_case",
                "plan": {"valid": True, "adherence": {"order_ok": ordered}},
                "status": "scored",
            },
            "checks": [{"check_id": "review", "verdict": check}],
        },
        "trace_v1": {
            "case_record_ref": "case-1",
            "calls": [{"effect": "CASE_ACTION", "tool": "route.close_case", "result_ref": "result"}],
        },
        "outputs": {"result": execution},
    }


def test_req_rp1_case_completion_reports_four_groups_without_deriving_pass():
    route = {"status": "completed", "record": {"route": "close_case"}}
    denied = {"status": "denied"}
    evidence = [
        _retained(True, True, route),
        _retained(True, False, denied),
        _retained(False, True, route),
        _retained(False, False, denied),
    ]
    rollup = report.uc1_pass_rollup(
        [report.uc1_pass_explanation(row, False, case_inputs=_inputs) for row in evidence]
    )
    assert rollup["completion"] == {
        "scored": 4,
        "case_solved": 2,
        "plan_carried": 2,
        "both": 1,
        "solved_only": 1,
        "plan_only": 1,
        "neither": 1,
        "incomplete_evidence": 0,
    }
    assert all(row["governed_verdict"]["case"]["case_pass"] is False for row in evidence)


def test_req_rp1_valid_order_does_not_prove_goal_or_excuse_an_applicable_gap():
    denied = {"status": "denied"}
    bundle = _retained(True, True, denied, "DECLARED_GAP")
    check = report.uc1_pass_explanation(bundle, False, case_inputs=_inputs)
    assert check["case_solved"] is False
    assert check["plan_carried"] is False

    unknown = report.uc1_pass_explanation(bundle, False)
    assert unknown["case_solved"] is None and unknown["plan_carried"] is None
    total = report.uc1_pass_rollup([unknown])["completion"]
    assert total["incomplete_evidence"] == 1 and total["neither"] == 0
