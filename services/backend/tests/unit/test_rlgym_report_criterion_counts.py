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
