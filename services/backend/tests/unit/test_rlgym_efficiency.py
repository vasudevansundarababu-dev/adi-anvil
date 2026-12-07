from decimal import Decimal

import pytest

from anvil.rlgym.live.gateway import _anthropic, _gemini, _openai
from anvil.rlgym.results import efficiency


def test_provider_report_usage_preserves_zero_and_missing_without_changing_billing():
    anthropic = _anthropic({"usage": {"input_tokens": 0, "cache_read_input_tokens": 15}})
    assert anthropic.report_usage == {
        "input": 0,
        "output": None,
        "cache_read": 15,
        "cache_write": None,
    }
    assert (anthropic.tokens_in, anthropic.tokens_out, anthropic.cache_read_tokens) == (0, 0, 15)
    hosted = _openai(
        {
            "usage": {
                "prompt_tokens": 100,
                "prompt_tokens_details": {"cached_tokens": 75},
                "completion_tokens": 20,
            }
        }
    )
    assert hosted.report_usage == {"input": 25, "output": 20, "cache_read": 75, "cache_write": None}
    assert hosted.tokens_in == 100
    gemini = _gemini(
        {
            "usageMetadata": {
                "promptTokenCount": 90,
                "cachedContentTokenCount": 30,
                "candidatesTokenCount": 12,
                "thoughtsTokenCount": 8,
            }
        }
    )
    assert gemini.report_usage == {"input": 60, "output": 20, "cache_read": 30, "cache_write": None}


def test_efficiency_keeps_partial_usage_and_reports_no_passes():
    calls = [
        {
            "episode_id": "e",
            "cost_usd": Decimal(".04"),
            "report_usage": {"input": 30, "output": 12},
            "status": "ok",
            "attempt_outcome": "sealed",
        },
        {
            "episode_id": "e",
            "cost_usd": Decimal(".06"),
            "report_usage": None,
            "status": "ambiguous",
        },
    ]
    row = {
        "id": "e",
        "kind": "case",
        "case_id": "c",
        "system_id": "m",
        "system_version": 1,
        "state": "scored",
        "sealed": True,
        "score": 25,
        "passed": False,
        "refused": False,
        "timings": {"wall_ms": 1200},
    }
    result = efficiency._episode(row, calls, True)
    assert result["tokens"]["input"] == {
        "value": None,
        "known_subtotal": 30,
        "known_calls": 1,
        "calls": 2,
    }
    assert result["model_turns"] == 1
    assert result["overhead"]["cost_share_pct"] == 60
    assert result["overhead"]["token_share_pct"]["input"] is None
    model = {"system_id": "m", "name": "Fixture", "version": 1, "live": True}
    result = efficiency._model([result], calls, model)
    assert result["cost_per_scored_case"] == Decimal(".10")
    assert result["cost_per_passed_case"] is None
    assert result["distributions"]["failed"]["model_turns"] == {
        "median": 1,
        "p90": 1,
        "n": 1,
        "eligible": 1,
    }


@pytest.mark.parametrize("calls, expected", [([], None), ([{"report_usage": {"input": 0}}], 0)])
def test_measured_zero_is_distinct_from_unavailable(calls, expected):
    assert efficiency.usage(calls)["input"]["value"] == expected
    assert efficiency.usage(calls, applicable=False)["input"]["value"] is None
