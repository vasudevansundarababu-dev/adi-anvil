"""Two small fixes (coordinator, 26 Nov 2026, after Together's Qwen probe answered 403 with nothing kept to diagnose):
1. A refused provider call keeps the provider's answer: the HTTP status and up to 300 characters of its body, with
   secrets scrubbed (the key sent, bearer tokens, common key formats). Probes and key tests show it.
2. The key test stores the model ids the provider serves (names only) from the free model list it already calls, and
   the Keys page shows them under the key."""

from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.common import GymError
from anvil.rlgym.live import gateway as gw

KEY = "tgp_v1_SECRETsecretSECRETsecret1234"


def fake(handler, provider="together", key=KEY):
    return gw.Gateway(
        transport=httpx.MockTransport(handler), credentials={provider: SecretStr(key)}
    )


def test_scrub_removes_the_key_and_token_shapes():
    openai_key = "sk-" + "ant-api03-ABCDEFGHIJKLMNOP"
    text = (
        f"bad key {KEY}; Authorization: Bearer abc.def.ghi; {openai_key}; hf_ABCDEFGHIJKLMNOPQRST; "
        "AIzaSyA1234567890abcdefghijklmnopqrs; api_key=zzz123zzz"
    )
    out = gw.scrub(text, [KEY])
    for secret in (
        KEY,
        "abc.def.ghi",
        openai_key,
        "hf_ABCDEFGHIJKLMNOPQRST",
        "AIzaSyA1234567890abcdefghijklmnopqrs",
        "zzz123zzz",
    ):
        assert secret not in out
    assert "bad key" in out and "[redacted]" in out


def test_a_refused_call_keeps_the_status_and_a_scrubbed_excerpt():
    body = {
        "error": {
            "message": f"You don't have access to model Qwen/Qwen4-Max (key {KEY})",
            "type": "forbidden",
        }
    }
    g = fake(lambda r: httpx.Response(403, json=body))
    with pytest.raises(GymError) as e:
        g.complete(
            "together", "Qwen/Qwen4-Max", [{"role": "user", "content": "hi"}], max_output_tokens=8
        )
    d = e.value.details
    assert e.value.code == "LIVE_REFUSED" and d["status"] == 403
    assert (
        "access to model Qwen/Qwen4-Max" in d["excerpt"]
        and KEY not in d["excerpt"]
        and len(d["excerpt"]) <= 300
    )


def test_the_excerpt_is_at_most_300_characters():
    g = fake(lambda r: httpx.Response(500, text="x" * 5000))
    with pytest.raises(GymError) as e:
        g.complete("together", "m", [{"role": "user", "content": "hi"}], max_output_tokens=8)
    assert len(e.value.details["excerpt"]) == 300


def test_probe_details_carry_the_providers_answer(monkeypatch):
    import inspect

    from anvil.rlgym.systems import service

    src = inspect.getsource(service._live_probe)
    assert '"provider_status"' in src and '"provider_excerpt"' in src


@pytest.mark.parametrize(
    "provider,body,expected",
    [
        (
            "together",
            [
                {"id": "deepseek-ai/DeepSeek-V4.1-Flash", "type": "chat"},
                {"id": "Qwen/Qwen4-Max-Instruct"},
            ],
            ["Qwen/Qwen4-Max-Instruct", "deepseek-ai/DeepSeek-V4.1-Flash"],
        ),
        (
            "openai",
            {"object": "list", "data": [{"id": "gpt-6.2-sol"}, {"id": "gpt-6.2-mini"}]},
            ["gpt-6.2-mini", "gpt-6.2-sol"],
        ),
        (
            "anthropic",
            {"data": [{"id": "claude-haiku-5-5", "type": "model"}]},
            ["claude-haiku-5-5"],
        ),
        ("google", {"models": [{"name": "models/gemini-3.8-flash"}]}, ["gemini-3.8-flash"]),
    ],
)
def test_the_key_test_returns_the_served_model_ids(provider, body, expected):
    g = fake(lambda r: httpx.Response(200, json=body), provider=provider)
    valid, note, models = gw.check_key(g, provider, with_models=True)
    assert valid is True and models == expected


def test_a_refused_key_test_keeps_the_excerpt_and_lists_nothing():
    g = fake(lambda r: httpx.Response(401, json={"error": f"invalid key {KEY}"}))
    valid, note, models = gw.check_key(g, "together", with_models=True)
    assert valid is False and models is None and "401" in note and KEY not in note


def test_the_model_list_is_names_only_and_bounded():
    many = [{"id": f"org/model-{i}", "secret": "nope"} for i in range(900)] + [
        {"id": 5},
        {"no": "id"},
        "x" * 400,
    ]
    g = fake(lambda r: httpx.Response(200, json=many))
    _, _, models = gw.check_key(g, "together", with_models=True)
    assert len(models) == 500 and all(isinstance(m, str) and len(m) <= 200 for m in models)


def test_served_models_are_stored_and_shown_masked():
    import inspect

    from anvil.rlgym.systems import service

    assert "served_models" in inspect.getsource(service.test_key)
    assert "served_models" in inspect.getsource(service._public_key)
    root = Path(__file__).resolve().parents[4]
    sql = (root / "services/backend/migrations/079_rlgym_key_served_models.sql").read_text()
    assert "ADD COLUMN served_models jsonb" in sql and "DROP" not in sql and "UPDATE" not in sql
    assert (root / "services/backend/alembic/versions/079_rlgym_key_served_models.py").exists()
    ui = (root / "apps/web/src/components/rlgym/Models.tsx").read_text()
    assert "served_models" in ui
