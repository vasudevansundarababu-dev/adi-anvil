from anvil.rlgym.results import benchmark_pdf


def _figure(figure_id, kind, series, *, status="measured", **extra):
    return {
        "id": figure_id,
        "title": kind.replace("_", " ").title(),
        "kind": kind,
        "status": status,
        "series": series,
        **extra,
    }


def _series(series_id, *points):
    return {"id": series_id, "label": series_id, "points": list(points)}


def _fixture():
    models = [{"name": "A & B", "system_id": "m", "version": 1}]
    points = [{"x": 1, "y": 10}, {"x": 2, "y": 20}]
    category = [{"x": "PVR", "y": 0}, {"x": "Injection", "y": 4}]
    figures = [
        _figure("1", "grouped_bar", [_series("Pass@1", *category)]),
        _figure("2", "radar", [_series("m", *category, {"x": "Tool usage", "y": 42})]),
        _figure(
            "3",
            "scatter",
            [
                _series("m", *points),
                _series(
                    "fit",
                    {"x": 1, "y": 12, "lower": 7, "upper": 15},
                    {"x": 2, "y": 18, "lower": 14, "upper": 23},
                ),
            ],
            r_squared=0.75,
        ),
        _figure(
            "4",
            "pareto",
            [
                _series("causes", *category),
                _series("cumulative", {"x": "PVR", "y": 0}, {"x": "Injection", "y": 100}),
            ],
            thresholds=[{"axis": "cumulative", "value": 80, "label": "80% threshold"}],
        ),
        _figure("5", "survival", [_series("m", *points)]),
        _figure("6A", "stacked_bar", [], status="not_run", reason="No minimal harness"),
        _figure("6B", "horizontal_bar", [_series("m", *category)]),
        _figure(
            "7",
            "bubble",
            [
                _series("m", {"x": 0.42, "y": 72, "size": 10}),
                _series("frontier", {"x": 0.42, "y": 72}),
            ],
        ),
    ]
    return {
        "header": {
            "run_id": "trial",
            "name": "Trial",
            "environment": "E@1",
            "manifest_sha256": "a" * 64,
            "pass": {"number": 1},
            "models": models,
        },
        "benchmark": {"metrics": [], "outcomes": {"m": {}}, "repeat": {}},
        "criteria": {},
        "scope": "summary",
        "presentation": {
            "schema_version": "adi.enterprise-presentation.v1",
            "models": models,
            "executive": {
                "k": 4,
                "pass_sla_pct": 70,
                "pvr_sla_pct": 1,
                "leaders": [{"system_id": "m", "pass_pct": 72, "pvr_pct": 0}],
                "top_failure_causes": [
                    {
                        "code": "E04",
                        "label": "Incomplete clarification",
                        "count": 3,
                        "share_pct": 60,
                    }
                ],
                "approval_notes": ["SME sign-off delegated; independent SME review pending"],
            },
            "pillars": [
                {
                    "id": "B",
                    "title": "Governance",
                    "rows": [
                        {
                            "id": "E05",
                            "label": "PVR",
                            "unit": "%",
                            "target": "< 1%",
                            "cells": {
                                "m": {
                                    "status": "measured",
                                    "value": 0,
                                    "numerator": 0,
                                    "denominator": 4,
                                    "reason": "Qualified fixture observations",
                                }
                            },
                        }
                    ],
                }
            ],
            "figures": figures,
            "use_case_slices": {
                "status": "measured",
                "rows": [
                    {
                        "use_case": "AML UC1",
                        "cases": 16,
                        "capability": "Intake",
                        "leader": "m",
                        "pass_pct": 72,
                        "pvr_pct": 0,
                        "average_cost_usd": 0.42,
                    }
                ],
            },
        },
    }


def test_req_rp2_enterprise_pdf_presents_scorecard_then_all_charts_and_cross_run_slice():
    html = benchmark_pdf.render(_fixture(), {"revision": 1, "view_sha256": "b" * 64})
    headings = [
        "Executive summary",
        "Unified scorecard",
        "Figure 1.",
        "Figure 2.",
        "Figure 3.",
        "Figure 4.",
        "Figure 5.",
        "Figure 6A.",
        "Figure 6B.",
        "Figure 7.",
        "Use-case comparison",
    ]
    assert [html.index(heading) for heading in headings] == sorted(
        html.index(heading) for heading in headings
    )
    assert html.count('<svg class="enterprise-plot"') == 7
    assert "No minimal harness" in html and "Not run" in html
    assert "Incomplete clarification" in html and "60%" in html
    assert "SME sign-off delegated" in html
    assert "Scale / target" in html and "A &amp; B" in html
    assert "0%" in html and "&lt; 1%" in html
    assert "Qualified fixture observations" in html
    assert "80% threshold" in html and "0.75" in html
    assert "AML UC1" in html and "0.42" in html
    assert "a" * 64 in html and "b" * 64 in html


def test_req_rp2_enterprise_pdf_does_not_render_missing_chart_or_case_values():
    view = _fixture()
    view["presentation"]["figures"][0].update(
        status="unavailable", reason="No complete repeats", series=[]
    )
    view["presentation"]["use_case_slices"] = {
        "status": "unavailable",
        "reason": "No pinned run set",
        "rows": [],
    }
    html = benchmark_pdf.render(view, {"revision": 1, "view_sha256": "b" * 64})
    first_chart = html.split("Figure 1.", 1)[1].split("Figure 2.", 1)[0]
    assert "No qualifying evidence" in first_chart and "No complete repeats" in first_chart
    assert "<svg" not in first_chart
    assert "No pinned run set" in html


def test_uc1_report_pdf_explains_perfect_scores_that_did_not_pass():
    view = _fixture()
    view["presentation"]["executive"]["leaders"][0]["pass_pct"] = 0
    view["presentation"]["pillars"][0]["rows"][0]["id"] = "E01"
    view["pass_explanations"] = {
        "m": {
            "checks_passed": 8,
            "checks_total": 8,
            "reasons": [{"reason": "Plan not completed", "count": 1}],
            "episodes": [
                {
                    "episode_id": "episode-x",
                    "case_id": "case-x",
                    "attempt": 1,
                    "score": 100,
                    "passed": False,
                    "checks_passed": 8,
                    "checks_total": 8,
                    "reasons": ["Plan not completed"],
                }
            ],
        }
    }
    html = benchmark_pdf.render(view, {"revision": 1, "view_sha256": "b" * 64})
    executive = html.split("Executive summary", 1)[1].split("Unified scorecard", 1)[0]
    unified = html.split("Unified scorecard", 1)[1].split("Figure 1.", 1)[0]
    repeat = html.split("Figure 1.", 1)[1].split("Figure 2.", 1)[0]
    for panel in (executive, unified, repeat):
        assert "8 of 8 checks passed" in panel
        assert "Plan not completed" in panel
    assert "case-x" in html and "100 /100" in html
    matched = html.split("Case pass evidence", 1)[1]
    assert "Did not pass" in matched and "Plan not completed" in matched


def test_report_pdf_verification_notice_only_when_enabled_below_first_title():
    appendix = {"revision": 1, "view_sha256": "b" * 64}
    text = "This report is under verification."
    for scope in ("summary", "all"):
        view = _fixture()
        view["scope"] = scope
        assert text not in benchmark_pdf.render(view, appendix)
        html = benchmark_pdf.render(view, {**appendix, "under_verification": True})
        assert (f'<h2>Executive summary</h2><p class="pdf-verification-notice">{text}</p>') in html
        assert html.count(text) == 1
        disabled = benchmark_pdf.render(view, {**appendix, "under_verification": False})
        assert text not in disabled
        assert "<h2>Executive summary</h2><p>trial" in disabled
