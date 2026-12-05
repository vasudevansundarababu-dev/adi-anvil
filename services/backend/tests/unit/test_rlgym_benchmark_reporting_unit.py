from anvil.rlgym.results import benchmark, benchmark_pdf


def test_searches_model_outcome_and_an_approved_skill_on_a_thousand_case_panel():
    models = [{"name": "Deep Seek", "system_id": "deep-seek"}, {"name": "Kimi", "system_id": "kimi"}]
    rows = [
        {"system_id": model["system_id"], "case_id": f"C-{i}", "task_id": "task", "model": model["name"],
         "tags": [], "outcome": "failed", "score": 25,
         "skills": {} if i % 3 == 0 else {"tool_calling": {"value": 50 if i % 2 == 0 else 25}}}
        for i in range(1000) for model in models
    ]
    found, filters = benchmark.search(rows, models, "DeepSeek failed below 50% on Tool Calling")
    assert len(found) == 333
    assert filters == {"models": ["deep-seek"], "outcome": "failed", "skill": "tool_calling",
                       "operator": "<", "threshold": 50.0, "missing_skill": 334}
    missing, filters = benchmark.search(rows, models, "Kimi below 50% on Multi-Step Reasoning")
    assert not missing and filters["skill"] == "reasoning" and filters["missing_skill"] == 1000


def test_terminal_error_takes_precedence_over_a_stale_score():
    episode = {"state": "errored", "id": "e1", "score": 0, "passed": False}
    assert benchmark.outcome(episode, set()) == "runtime_error"
    assert benchmark.outcome(episode, set(), rescored=True) == "failed"


def test_pdf_core_is_bounded_to_eleven_sections_with_no_case_appendix():
    view = {
        "header": {"run_id": "test-run", "name": "test", "pass": {"number": 1}, "environment": "test@1",
                   "manifest_sha256": "0" * 64, "models": [{"name": "Model", "system_id": "m", "version": 1}]},
        "benchmark": {"metrics": [
            {"label": n, "id": key, "unit": unit, "models": {"m": {"value": None}}}
            for key, n, unit, _ in benchmark.METRICS
        ], "outcomes": {"m": {"assigned": 0}}, "repeat": {}},
        "criteria": {}, "scope": "summary",
    }
    html = benchmark_pdf.render(view, {"revision": "1", "view_sha256": "0" * 64})
    assert html.count("<section") == 11
    assert "Case analysis appendix" not in html
    assert all(title in html for title in benchmark_pdf.PAGES)
