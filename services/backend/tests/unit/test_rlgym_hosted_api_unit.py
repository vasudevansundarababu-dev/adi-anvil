"""Hosted API providers (owner, 26 Nov: "And Hosted API u keep it ready"): OpenAI-compatible chat completions at a
FIXED base URL per provider (Together, Fireworks, Groq, OpenRouter), each with its own key name. No free-form URL, so
a key can only go to its own provider. Pricing is per token on the approval. No real call: fake transport."""

import json

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.common import GymError
from anvil.rlgym.live import gateway as gw

EXPECTED = {
    "together": ("https://api.together.xyz/v1/chat/completions", "TOGETHER_API_KEY"),
    "fireworks": ("https://api.fireworks.ai/inference/v1/chat/completions", "FIREWORKS_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
}
MSGS = [{"role": "system", "content": "Protocol."}, {"role": "user", "content": "Task."}]


def gateway():
    seen = []

    def handler(r):
        seen.append(r)
        return httpx.Response(
            200,
            json={
                "id": "c1",
                "model": "meta-llama/x",
                "choices": [{"message": {"content": '{"tool": "a"}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 5},
            },
        )

    g = gw.Gateway(
        transport=httpx.MockTransport(handler),
        credentials={p: SecretStr(f"key-for-{p}") for p in gw.PROVIDERS},
    )
    return g, seen


@pytest.mark.parametrize("provider", sorted(EXPECTED))
def test_each_provider_posts_to_its_fixed_url_with_its_own_key(provider):
    g, seen = gateway()
    out = g.complete(
        provider,
        "meta-llama/x",
        MSGS,
        max_output_tokens=16000,
        timeout_s=300,
        serving={"endpoint_url": "https://evil.example.com"},
    )  # a URL in serving is never used
    url, key_name = EXPECTED[provider]
    assert str(seen[0].url) == url
    assert seen[0].headers["authorization"] == f"Bearer key-for-{provider}"
    body = json.loads(seen[0].content)
    assert body["model"] == "meta-llama/x" and body["max_tokens"] == 16000
    assert body["messages"] == MSGS and "tools" not in body
    assert (out.text, out.tokens_in, out.tokens_out) == ('{"tool": "a"}', 100, 5)
    assert gw.KEY_NAMES[provider] == key_name
    assert gw.HOSTED[provider] == url.rsplit("/chat/completions", 1)[0]


def test_no_provider_takes_a_free_form_url():
    assert all(u.startswith("https://") for u in gw.HOSTED.values())
    with pytest.raises(GymError):
        gateway()[0].complete("other-host", "m", MSGS)


def test_key_check_lists_models_at_the_same_host():
    for provider, (url, _) in EXPECTED.items():
        check_url, headers = gw.CHECK_URLS[provider]
        assert check_url == url.rsplit("/chat/completions", 1)[0] + "/models"
        assert headers("k") == {"Authorization": "Bearer k"}


def test_hosted_models_validate_without_a_revision():
    from anvil.rlgym.systems import service

    assert service.HOSTED <= service.PROVIDERS
    assert service.hosted_serving("together") == {"mode": "hosted_api", "provider": "together"}


def test_migration_076_widens_the_provider_lists_only():
    from anvil.config import ROOT

    sql = (ROOT / "services/backend/migrations/076_rlgym_hosted_providers.sql").read_text()
    for p in EXPECTED:
        assert f"'{p}'" in sql
    assert "provider_keys_provider_check" in sql and "live_approvals_provider_check" in sql
    assert "DELETE" not in sql.upper() and "UPDATE" not in sql.upper()
