"""Hugging Face Inference Endpoint readiness (owner, 26 Nov: "I also have Hugging Face end point. Lets start from
there"). No real call: every request goes to a fake transport.

- The live agent's protocol is the same for every provider: operations in the system prompt, one JSON action per
  reply, observations as user turns. So an OpenAI-compatible chat endpoint (TGI) needs plain chat messages only, no
  native tools / tool_calls.
- The endpoint URL is allowlisted (https://*.endpoints.huggingface.cloud), so the HF token can't be sent elsewhere.
- TGI's /info is checked first: the pinned revision must match, and its context limits are reported.
- A dedicated endpoint is billed per hour: an approval may carry price_per_hour_usd, and a call then costs the wall
  time since the episode's previous call (so an episode costs its wall time x the hourly price)."""

import json
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.common import GymError
from anvil.rlgym.live import approvals
from anvil.rlgym.live import gateway as gw
from anvil.rlgym.live.agent import live_agent

PINNED = "c" * 40
EP = "https://kyc-test-abc.us-east-1.aws.endpoints.huggingface.cloud"
INFO = {
    "model_id": "org/open-model",
    "model_sha": PINNED,
    "max_input_tokens": 98304,
    "max_total_tokens": 131072,
}


def fake_endpoint(replies):
    seen = []

    def handler(r):
        seen.append(r)
        if r.url.path == "/info":
            return httpx.Response(200, json=INFO)
        assert r.url.path == "/v1/chat/completions"
        text = replies.pop(0)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "model": "tgi",
                "choices": [
                    {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 1200, "completion_tokens": 30},
            },
        )

    g = gw.Gateway(
        transport=httpx.MockTransport(handler),
        credentials={p: SecretStr("hf_test_not_real") for p in gw.PROVIDERS},
    )
    return g, seen


def test_a_kyc_judgment_turn_maps_to_plain_chat_messages():
    g, seen = fake_endpoint(
        [
            '{"tool": "application.read", "args": {"application_id": "kj-1"}}',
            '{"final": {"recommendation": "request_information"}}',
        ]
    )
    log = {}

    def call(messages):
        return g.complete(
            "huggingface",
            "org/open-model",
            messages,
            max_output_tokens=16000,
            timeout_s=300,
            serving={"mode": "inference_endpoint", "endpoint_url": EP},
            hf_revision=PINNED,
        )

    policy = live_agent(
        call,
        "Decide the KYC case.",
        [{"operation_id": "application.read"}],
        application_id="kj-1",
        log=log,
        max_tool_calls=100,
    )
    action = next(policy)
    assert action == {"tool": "application.read", "args": {"application_id": "kj-1"}}
    final = policy.send(
        {
            "ok": True,
            "output": {"records": [{"application_id": "kj-1"}]},
            "notices": ["Rule R-X has a new version (2), in force now."],
        }
    )
    assert final == {"final": {"recommendation": "request_information"}}
    chats = [json.loads(r.content) for r in seen if r.url.path.endswith("/chat/completions")]
    second = chats[1]
    assert second["model"] == "tgi" and second["max_tokens"] == 16000
    assert [m["role"] for m in second["messages"]] == ["system", "user", "assistant", "user"]
    assert all(
        isinstance(m["content"], str) for m in second["messages"]
    )  # no tools / tool_calls needed
    assert second["messages"][-1]["content"].startswith("Notice: Rule R-X")
    assert "tools" not in second and "tool_choice" not in second
    assert seen[0].headers["authorization"] == "Bearer hf_test_not_real"


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com",
        "http://kyc-test-abc.us-east-1.aws.endpoints.huggingface.cloud",
        "https://endpoints.huggingface.cloud.evil.com",
        "https://kyc.endpoints.huggingface.cloud@evil.com",
    ],
)
def test_the_token_goes_only_to_a_hugging_face_endpoint(url):
    g, seen = fake_endpoint(["{}"])
    with pytest.raises(GymError) as e:
        g.complete(
            "huggingface",
            "org/open-model",
            [{"role": "user", "content": "x"}],
            serving={"endpoint_url": url},
            hf_revision=PINNED,
        )
    assert e.value.code == "VALIDATION_FAILED" and seen == []


def test_the_endpoint_reports_its_context_limits():
    g, _ = fake_endpoint(['{"tool": "x"}'])
    out = g.complete(
        "huggingface",
        "org/open-model",
        [{"role": "user", "content": "x"}],
        serving={"endpoint_url": EP},
        hf_revision=PINNED,
    )
    assert out.endpoint == {
        "model_id": "org/open-model",
        "model_sha": PINNED,
        "max_input_tokens": 98304,
        "max_total_tokens": 131072,
    }


def test_model_validation_needs_an_allowlisted_endpoint():
    from anvil.rlgym.systems import service

    assert service.hf_serving({"endpoint_url": EP + "/"}) == {
        "mode": "inference_endpoint",
        "endpoint_url": EP,
    }
    for bad in (None, {}, {"endpoint_url": "https://evil.example.com"}):
        with pytest.raises(GymError):
            service.hf_serving(bad)


# --- hourly metering ----------------------------------------------------------------------------------------------

HOURLY = {
    "price_in_per_mtok_usd": Decimal("0"),
    "price_out_per_mtok_usd": Decimal("0"),
    "price_per_hour_usd": Decimal("3.60"),
}


def done():
    return gw.Completion(text="", tokens_in=1200, tokens_out=30)


def test_hourly_cost_is_wall_time_times_the_hourly_price():
    assert approvals.call_cost(HOURLY, done(), elapsed_s=10) == Decimal("0.01")
    assert approvals.call_cost(HOURLY, done(), elapsed_s=0) == Decimal("0")


def test_hourly_worst_case_is_the_call_timeout():
    assert approvals.max_cost(HOURLY, 50000, 16000, timeout_s=300) == Decimal("0.30")


def test_a_token_priced_approval_is_unchanged():
    tok = {"price_in_per_mtok_usd": Decimal("1"), "price_out_per_mtok_usd": Decimal("1")}
    assert approvals.call_cost(tok, done(), elapsed_s=999) == Decimal("0.00123")
    assert approvals.max_cost(tok, 1_000_000, 0, timeout_s=300) == Decimal("1")


def test_the_hourly_price_field_is_validated():
    ok = approvals.price_fields(
        {"price_in_per_mtok_usd": 0, "price_out_per_mtok_usd": 0, "price_per_hour_usd": "3.60"}
    )
    assert ok["price_per_hour_usd"] == Decimal("3.60")
    assert (
        approvals.price_fields({"price_in_per_mtok_usd": 1, "price_out_per_mtok_usd": 1})[
            "price_per_hour_usd"
        ]
        is None
    )
    with pytest.raises(GymError):
        approvals.price_fields(
            {"price_in_per_mtok_usd": 0, "price_out_per_mtok_usd": 0, "price_per_hour_usd": -1}
        )


def test_the_live_caller_meters_wall_time_between_calls():
    import inspect

    from anvil.rlgym.live import agent

    src = inspect.getsource(agent.LiveCaller._call_once)
    assert "elapsed_s=" in src and "timeout_s=" in src


def test_migration_075_is_additive_and_keeps_approvals_final():
    from anvil.config import ROOT

    sql = (ROOT / "services/backend/migrations/075_rlgym_hourly_price.sql").read_text()
    assert (
        "ADD COLUMN price_per_hour_usd" in sql
        and "NEW.price_per_hour_usd" in sql
        and "OLD.price_per_hour_usd" in sql
    )
    assert "DROP" not in sql.upper()
