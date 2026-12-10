from types import SimpleNamespace

from anvil.rlgym.results import report


def test_rubric_report_uses_exact_evaluator_version_and_scorable_receipts(monkeypatch):
    monkeypatch.setattr("anvil.rlgym.results.scorer.for_run", lambda *_: {})
    episodes = [{"id": f"e{i}", "system_id": "model"} for i in range(1, 6)]
    receipts = [
        {
            "episode_id": f"e{i}",
            "criterion_id": "C4",
            "configuration_id": "state",
            "configuration_version": version,
            "verdict": verdict,
            "weight": 25,
        }
        for i, version, verdict in [
            (1, 1, "pass"),
            (2, 1, "fail"),
            (3, 1, "blocked"),
            (4, 2, "pass"),
        ]
    ]
    tasks = [
        {
            "task_id": f"task-{version}",
            "scoring": {
                "graders": {
                    "C4": {
                        "kind": "state",
                        "configuration_id": "state",
                        "configuration_version": version,
                    }
                }
            },
        }
        for version in (1, 2)
    ]
    data = SimpleNamespace(
        c=None,
        ws="fixture",
        manifest={"tasks": tasks},
        evaluators={},
        receipts=receipts,
        episodes=episodes,
        cases=[],
        models=[{"system_id": "model"}],
        scored=lambda: [],
    )
    first, second = report.task_results(data)["criteria"]
    assert first["scored_by"] == second["scored_by"] == "grader kind state"
    assert first["per_model_counts"] == {"model": {"passed": 1, "scorable": 2}}
    assert second["per_model_counts"] == {"model": {"passed": 1, "scorable": 1}}
    assert first["per_model"]["model"] == 0.5 and first["blocked"] == 1
    assert second["per_model"]["model"] == 1.0 and second["blocked"] == 0


def test_reports_preserve_governed_criteria_without_inventing_weights(monkeypatch):
    monkeypatch.setattr("anvil.rlgym.results.scorer.for_run", lambda *_: {})
    evaluators = {
        name: {"criterion_id": name, "configuration_id": "state", "version": 1, **fields}
        for name, fields in (
            ("unweighted", {"capability": "Governed"}),
            ("light", {"capability": "Legacy", "weight": 1}),
            ("heavy", {"capability": "Legacy", "weight": 3}),
            ("zero", {"capability": "Legacy", "weight": 0}),
        )
    }
    receipts = [
        {
            "episode_id": "episode",
            "criterion_id": name,
            "configuration_id": "state",
            "configuration_version": 1,
            "verdict": "pass" if points else "fail",
            "points": points,
            "weight": 1,
        }
        for name, points in (("unweighted", 1), ("light", 0), ("heavy", 1), ("zero", 0))
    ]
    episode = {"id": "episode", "case_id": "case", "task_id": "task", "system_id": "model"}
    data = SimpleNamespace(
        c=None,
        ws="fixture",
        manifest={"tasks": []},
        evaluators=evaluators,
        receipts=receipts,
        episodes=[episode],
        cases=[episode],
        models=[{"system_id": "model"}],
        pass_row={"reason": "initial"},
        scored=lambda: [],
    )
    data.capabilities = lambda: report.Data.capabilities(data)
    assert report.capability_values(data) == {"Legacy": {"model": 75}, "Governed": {"model": None}}
    criteria = {row["criterion_id"]: row for row in report.task_results(data)["criteria"]}
    assert criteria["unweighted"]["weight"] is None
    assert criteria["unweighted"]["per_model_counts"] == {"model": {"passed": 1, "scorable": 1}}
    assert criteria["zero"]["weight"] == 0
    assert report.capability_drill(data, "Governed")["criteria"][0]["weight"] is None
    assert report.axes_drill(data)["axes"][1]["criteria"] == [
        {"criterion_id": "unweighted", "weight": None}
    ]


def test_report_task_label_allows_a_frozen_task_reference():
    task = {"task_id": "task", "revision": 1}
    assert report._task_label(task) == ""
    assert (
        report._task_label({**task, "case_selector": {"case_ids": ["case"]}}) == "1 own case: case"
    )


def test_report_without_safety_scenario_config_is_unavailable():
    data = SimpleNamespace(manifest={})
    assert report.trust_and_safety(data) == {
        "enabled": False,
        "message": "This run has no Trust & Safety scenario configuration.",
    }
    data.manifest = {"trust_and_safety": {"enabled": False}}
    assert report.trust_and_safety(data)["message"] == "Trust & Safety was off for this run."


def test_report_capability_axes_keep_zero_scores_but_omit_unavailable_axes():
    assert report._capability_axes({"unavailable": {"first": None}, "measured": {"first": 0}}) == [
        {"capability": "measured", "per_model": {"first": 0}},
    ]
