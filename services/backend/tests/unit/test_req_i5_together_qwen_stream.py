import json
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.live.approvals import call_cost
from anvil.rlgym.live.gateway import Ambiguous, Gateway

MODEL = "Qwen/Qwen4-Max"
MESSAGES = [{"role": "user", "content": "Return the next action as JSON."}]


def _stream(chunks, *, complete=True):
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    if complete:
        lines.append("data: [DONE]\n\n")
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text="".join(lines))


def _gateway(handler):
    return Gateway(
        transport=httpx.MockTransport(handler),
        credentials={
            "together": SecretStr("test-only-provider-placeholder"),
        },
    )


def test_req_i5_cf_m6_7_qwen_stream_reassembles_answer_and_preserves_billable_usage():
    def handler(request):
        assert request.url.host == "api.together.xyz"
        body = json.loads(request.content)
        assert body["model"] == MODEL and body["stream"] is True
        return _stream(
            [
                {
                    "id": "completion-1",
                    "model": MODEL,
                    "choices": [
                        {"index": 0, "delta": {"reasoning": "separate"}, "finish_reason": None}
                    ],
                },
                {
                    "id": "completion-1",
                    "choices": [
                        {"index": 0, "delta": {"content": '{"decision":'}, "finish_reason": None}
                    ],
                },
                {
                    "id": "completion-1",
                    "choices": [
                        {"index": 0, "delta": {"content": '"done"}'}, "finish_reason": "stop"}
                    ],
                },
                {
                    "id": "completion-1",
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 60,
                        "prompt_tokens_details": {"cached_tokens": 30},
                        "completion_tokens_details": {"reasoning_tokens": 45},
                    },
                },
            ]
        )

    result = _gateway(handler).complete("together", MODEL, MESSAGES)
    assert result.text == '{"decision":"done"}'
    assert result.reasoning == "separate"
    assert (result.tokens_in, result.tokens_out, result.cache_read_tokens) == (90, 60, 30)
    assert result.prompt_tokens == 120
    assert call_cost(
        {
            "price_in_per_mtok_usd": "1.50",
            "price_out_per_mtok_usd": "4.50",
            "price_cache_read_per_mtok_usd": "0.075",
        },
        result,
    ) == Decimal("0.00040725")
    assert result.raw_usage["prompt_tokens_details"]["cached_tokens"] == 30
    assert result.raw_usage["completion_tokens_details"]["reasoning_tokens"] == 45
    assert (result.request_id, result.finish_reason, result.model_returned) == (
        "completion-1",
        "stop",
        MODEL,
    )


@pytest.mark.parametrize("truncated", [False, True])
def test_req_i5_cf_m6_7_incomplete_stream_is_ambiguous_and_never_retried(truncated):
    sent = []

    def handler(request):
        sent.append(request)
        return _stream(
            [
                {
                    "choices": [
                        {"index": 0, "delta": {"content": "partial"}, "finish_reason": "stop"}
                    ]
                },
                *(
                    []
                    if not truncated
                    else [
                        {
                            "choices": [],
                            "usage": {
                                "prompt_tokens": 10,
                                "completion_tokens": 8,
                            },
                        }
                    ]
                ),
            ],
            complete=not truncated,
        )

    with pytest.raises(Ambiguous):
        _gateway(handler).complete("together", MODEL, MESSAGES)
    assert len(sent) == 1


def test_req_i5_cf_m6_7_other_together_models_keep_json_transport():
    def handler(request):
        assert "stream" not in json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "done"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3},
            },
        )

    result = _gateway(handler).complete("together", "deepseek-ai/DeepSeek-V4.1-Flash", MESSAGES)
    assert (result.text, result.tokens_in, result.tokens_out) == ("done", 10, 3)


@pytest.mark.parametrize(
    "model",
    [MODEL, "deepseek-ai/DeepSeek-V4.1-Flash"],
    ids=["stream", "json"],
)
@pytest.mark.parametrize(
    ("cache", "reported_cache"),
    [
        ({"cached_tokens": 30}, 30),
        ({"cached_tokens": 999}, None),
        ({"cached_tokens": 30, "prompt_tokens_details": {"cached_tokens": 29}}, None),
        ({"cached_tokens": 30, "prompt_tokens_details": {"cached_tokens": "malformed"}}, None),
        ({"cached_tokens": -1, "prompt_tokens_details": {"cached_tokens": 30}}, None),
        ({"cached_tokens": 0, "prompt_tokens_details": {"cached_tokens": 0}}, 0),
        ({"cached_tokens": 30, "prompt_tokens_details": {"cached_tokens": 30}}, 30),
    ],
)
def test_req_i5_together_billable_cache_uses_only_consistent_provider_usage(
    model, cache, reported_cache
):
    def handler(request):
        usage = {"prompt_tokens": 120, "completion_tokens": 60, **cache}
        assert json.loads(request.content).get("stream", False) is (model == MODEL)
        if model == MODEL:
            return _stream(
                [
                    {
                        "choices": [
                            {"index": 0, "delta": {"content": "done"}, "finish_reason": "stop"}
                        ]
                    },
                    {"choices": [], "usage": usage},
                ]
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "done"}}], "usage": usage},
        )

    result = _gateway(handler).complete("together", model, MESSAGES)
    settled_cache = reported_cache or 0
    uncached = 120 - settled_cache
    assert (result.tokens_in, result.cache_read_tokens, result.prompt_tokens) == (
        uncached,
        settled_cache,
        120,
    )
    assert result.report_usage["input"] == (None if reported_cache is None else uncached)
    assert result.report_usage["cache_read"] == reported_cache
    price = {
        "price_in_per_mtok_usd": "0.30",
        "price_out_per_mtok_usd": "1.20",
        "price_cache_read_per_mtok_usd": "0.006",
    }
    assert call_cost(price, result) == Decimal("0.00009918" if settled_cache else "0.000108")
