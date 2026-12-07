"""Together dedicated endpoints (owner, 3 Dec 2026, "yes", relayed by the coordinator). Together's docs ("Send
requests"; "Deploy a fine-tuned model"): dedicated model inference is served at https://api-inference.together.ai, and
OpenAI-compatible clients use its /v1. The model is the endpoint string <project-slug>/<endpoint-name>, with
":<adapter id>" after it for an adapter attached to the deployment. A request to the serverless host is a 404 ("Point
the SDK's base URL at https://api-inference.together.ai").

So the registered model version chooses one of two FIXED Together hosts: serverless (as before) or dedicated. There is
still no free-form URL, and Together's key goes only to Together's hosts. Fake transport; no call."""

import json
from urllib.parse import urlsplit

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.common import GymError
from anvil.rlgym.live import gateway as gw
from anvil.rlgym.systems import service

MSGS = [{"role": "system", "content": "Protocol."}, {"role": "user", "content": "Task."}]
DEDICATED = {"mode": "hosted_api", "provider": "together", "endpoint": "dedicated"}


def gateway():
    seen = []

    def handler(r):
        seen.append(r)
        return httpx.Response(
            200,
            json={
                "id": "c1",
                "model": "acme-corp/kyc-endpoint",
                "choices": [{"message": {"content": '{"tool": "a"}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 5},
            },
        )

    g = gw.Gateway(
        transport=httpx.MockTransport(handler),
        credentials={p: SecretStr(f"key-for-{p}") for p in gw.PROVIDERS},
    )
    return g, seen


@pytest.mark.parametrize("model", ["acme-corp/kyc-endpoint", "acme-corp/kyc-endpoint:ml_abc123"])
def test_a_dedicated_endpoint_is_called_at_togethers_inference_host(model):
    g, seen = gateway()
    out = g.complete("together", model, MSGS, max_output_tokens=8000, serving=DEDICATED)
    assert str(seen[0].url) == "https://api-inference.together.ai/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer key-for-together"
    body = json.loads(seen[0].content)
    assert (body["model"], body["max_tokens"], body["messages"]) == (model, 8000, MSGS)
    assert (out.text, out.tokens_in, out.tokens_out) == ('{"tool": "a"}', 100, 5)


@pytest.mark.parametrize(
    "serving",
    [
        None,
        {},
        {"mode": "hosted_api", "provider": "together"},
        {"mode": "hosted_api", "provider": "together", "endpoint": "serverless"},
    ],
)
def test_a_serverless_together_model_is_called_as_before(serving):
    g, seen = gateway()
    g.complete("together", "moonshotai/Kimi-K3", MSGS, serving=serving)
    assert str(seen[0].url) == "https://api.together.xyz/v1/chat/completions"


def test_no_free_form_url_and_the_key_goes_only_to_togethers_hosts():
    g, seen = gateway()
    g.complete(
        "together",
        "acme-corp/kyc-endpoint",
        MSGS,
        serving={
            **DEDICATED,
            "base_url": "https://evil.example.com/v1",
            "endpoint_url": "https://evil.example.com",
        },
    )
    assert urlsplit(str(seen[0].url)).hostname == "api-inference.together.ai"
    hosts = {urlsplit(u).hostname for u in (gw.HOSTED["together"], *gw.HOSTED_DEDICATED.values())}
    assert hosts == {"api.together.xyz", "api-inference.together.ai"}
    assert set(gw.HOSTED_DEDICATED) == {"together"}
    # Another provider can't be sent to a dedicated host: refused before anything is sent.
    with pytest.raises(GymError):
        g.complete("groq", "acme-corp/kyc-endpoint", MSGS, serving={"endpoint": "dedicated"})
    assert len(seen) == 1


def test_registration_records_a_dedicated_endpoint_and_nothing_else():
    # A serverless model's serving is exactly as before, so its config hash doesn't change.
    plain = {"mode": "hosted_api", "provider": "together"}
    assert service.hosted_serving("together") == plain
    assert (
        service.hosted_serving("together", {"endpoint": "serverless"}, "moonshotai/Kimi-K3")
        == plain
    )
    assert service.hosted_serving("together", {"mode": "hosted_api"}, "moonshotai/Kimi-K3") == plain
    # Dedicated: recorded, and nothing else from the request (no URL) is kept.
    got = service.hosted_serving(
        "together",
        {"endpoint": "dedicated", "base_url": "https://evil.example.com"},
        "acme-corp/kyc-endpoint",
    )
    assert got == DEDICATED
    assert (
        service.hosted_serving(
            "together", {"endpoint": "dedicated"}, "acme-corp/kyc-endpoint:ml_abc123"
        )
        == DEDICATED
    )


@pytest.mark.parametrize(
    "provider, serving, model, field",
    [
        ("together", {"endpoint": "private-link"}, "acme-corp/kyc-endpoint", "serving.endpoint"),
        ("groq", {"endpoint": "dedicated"}, "acme-corp/kyc-endpoint", "serving.endpoint"),
        (
            "together",
            {"endpoint": "dedicated"},
            "ml_abc123",
            "model_id",
        ),  # the model's registry id, not the endpoint
        ("together", {"endpoint": "dedicated"}, "kyc-endpoint", "model_id"),  # no project slug
        ("together", {"endpoint": "dedicated"}, "acme corp/kyc endpoint", "model_id"),
    ],
)
def test_registration_refuses_what_together_would_not_answer(provider, serving, model, field):
    with pytest.raises(GymError) as e:
        service.hosted_serving(provider, serving, model)
    assert e.value.code == "VALIDATION_FAILED" and e.value.details["field"] == field
