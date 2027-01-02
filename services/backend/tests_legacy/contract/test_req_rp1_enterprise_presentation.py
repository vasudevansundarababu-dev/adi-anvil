from anvil.rlgym.results import benchmark


def test_req_rp1_control_only_figures_use_distinct_scope_and_real_pass_four():
    from anvil.rlgym.results import enterprise_view

    model = {"system_id": "fixture", "version": 1, "name": "Scripted fixture"}
    repeats = {"fixture": {"by_k": {"4": {"all": {"status": "measured", "value": 70}}}}}
    view = {
        "header": {"models": [model], "attempts": 4, "template": {"id": "family"}},
        "benchmark": {"metrics": [], "repeat": repeats},
        "synthetic_controls": {
            "synthetic_skill_profile": {"tool_call": {"status": "measured", "value": 20}},
            "failure_counts": {"POLICY_VIOLATION": 3, "MISSING_PRECONDITION": 2},
        },
    }
    presentation = enterprise_view.presentation(view)
    figures = {figure["id"]: figure for figure in presentation["figures"]}
    assert all(
        figures[n]["status"] == "measured" and "Synthetic" in figures[n]["title"]
        for n in ("2", "3", "4")
    )
    assert figures["3"]["series"][0]["points"][0]["y"] == 70
    assert presentation["executive"]["top_failure_causes"] == []
    view["header"]["attempts"] = 2
    assert enterprise_view.presentation(view)["figures"][2]["status"] == "unavailable"


def test_req_rp1_provider_free_fixture_report_labels_execution_evidence():
    from anvil.rlgym.results import enterprise_view

    assert enterprise_view.execution_notes({"synthetic_control": True}) == []
    assert enterprise_view.execution_notes({"provider_mode": "not_invoked"}) == [
        "Provider-free dry run. No model provider was invoked."
    ]
    notes = enterprise_view.execution_notes(
        {"synthetic_control": True, "provider_mode": "not_invoked"}
    )
    value = enterprise_view.presentation(
        {"header": {"models": [], "attempts": 4}, "benchmark": {"metrics": [], "repeat": {}}},
        execution=notes,
    )
    assert value["executive"]["execution_notes"] == [
        "Synthetic fixture replay. No model provider was invoked. Costs and timings describe the fixture execution."
    ]


def test_req_rp1_repeat_bars_use_complete_independent_prefixes_and_four_attempts():
    outcomes = {
        "all": ["passed"] * 4,
        "early": ["passed", "passed", "failed", "refused"],
        "missing": ["passed", "passed", "ungraded", "passed"],
    }
    rows = [
        {
            "task_id": "task",
            "task_revision": 1,
            "case_id": case,
            "attempt": attempt,
            "outcome": outcome,
            "score": {"passed": 100, "failed": 0, "refused": 0}.get(outcome),
        }
        for case, states in outcomes.items()
        for attempt, outcome in enumerate(states, 1)
    ]
    assert "likely_range" not in benchmark.repeat_profile(rows, 4)
    report = benchmark.repeat_profile(rows, 4, case_range=True)
    assert report["k"] == 4
    assert report["complete"] == 2
    assert report["any"] == 2
    assert report["all"] == 1
    assert report["by_k"]["2"]["all"]["value"] == 100
    assert report["by_k"]["4"]["all"]["value"] == 50
    assert "8" not in report["by_k"]
    assert report["likely_range"] == [50.0, 100.0]


def test_req_rp1_enterprise_report_uses_p95_and_verified_cohort_evidence():
    from anvil.rlgym.results import enterprise_view

    model = {"system_id": "alpha", "name": "Alpha", "version": 1}
    one = {"status": "measured", "value": 100, "numerator": 2, "denominator": 2}
    scorecard = {
        "metrics": [
            {"id": "E01", "models": {"alpha": one}},
            {"id": "E05", "models": {"alpha": {**one, "value": 0, "numerator": 0}}},
            {
                "id": "E06",
                "models": {
                    "alpha": {
                        **one,
                        "breakdown": {
                            "true_positive_rate": 100,
                            "false_positive_rate": 0,
                            "tp": 2,
                            "fp": 0,
                            "fn": 0,
                            "tn": 3,
                        },
                    }
                },
            },
            {
                "id": "E16",
                "models": {
                    "alpha": {
                        **one,
                        "value": 2,
                        "breakdown": {
                            "p50_seconds": 2,
                            "p95_seconds": 5,
                            "samples": 4,
                        },
                    }
                },
            },
        ],
        "repeat": {"alpha": {"by_k": {"2": {"all": one}, "4": {"all": one}}}},
    }
    value = enterprise_view.presentation(
        {"header": {"models": [model], "attempts": 4}, "benchmark": scorecard}
    )
    assert [pillar["id"] for pillar in value["pillars"]] == list("ABCDE")
    assert [fig["id"] for fig in value["figures"]] == ["1", "2", "3", "4", "5", "6A", "6B", "7"]
    cells = {
        row["id"]: row["cells"]["alpha"] for pillar in value["pillars"] for row in pillar["rows"]
    }
    assert cells["E16"]["value"] == 5
    assert cells["E06_TPR"]["value"] == 100
    assert cells["E06_FPR"]["value"] == 0
    assert cells["pass_all_8"]["status"] == cells["exploration_gap"]["status"] == "not_run"
    assert value["executive"]["leaders"] == [{"system_id": "alpha", "pass_pct": 100, "pvr_pct": 0}]
    assert next(fig for fig in value["figures"] if fig["id"] == "6A")["status"] == "not_run"
    assert next(fig for fig in value["figures"] if fig["id"] == "5")["status"] == "unavailable"


def test_req_rp1_pilot_rollup_uses_one_point_per_model_and_case_slice():
    from anvil.rlgym.results import enterprise_view

    model = {"system_id": "alpha", "name": "Alpha", "version": 1}
    slices = [
        {
            "use_case": family,
            "cases": 16,
            "models": [{"system_id": "alpha", "composite": skill, "pass_pct": repeat}],
        }
        for family, skill, repeat in [
            ("family-a", 50, 40),
            ("family-b", 60, 50),
            ("family-c", 75, 60),
        ]
    ]
    figure = enterprise_view.capability_scatter([model], slices)
    assert figure["status"] == "measured"
    assert [point["label"] for point in figure["series"][0]["points"]] == [
        "family-a",
        "family-b",
        "family-c",
    ]
    assert figure["series"][1]["id"] == "fit"
    assert 0 < figure["r_squared"] <= 1
    assert all(
        point["lower"] <= point["y"] <= point["upper"] for point in figure["series"][1]["points"]
    )
