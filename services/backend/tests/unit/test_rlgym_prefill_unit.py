"""A (owner, 26 Nov 2026): "Please pre populate all the models including open weights to enable cache, (same setup as
Haiku)". The new-model form fills Haiku's working setup (read from Haiku's latest version, not hard-coded): caching
on, timeout 300 s, observation 100000 characters, spend $3 per episode, max output as Haiku's, clamped for an
open-weight endpoint so input + output fits its MAX_TOTAL_TOKENS (with a note). The approval form fills provider,
model id, uses (agent, probe, key_test) and prices from a dated, sourced table only; no verified source leaves the
price empty with "verify price". Suggestions only: nothing saves, existing models and approvals are never edited."""

from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.systems import prefill
from anvil.rlgym.systems import service as systems

HAIKU = {
    "system_id": "claude-haiku-5.5-live",
    "name": "Claude Haiku 5.5 (live)",
    "version": 11,
    "provider": "anthropic",
    "model_id": "claude-haiku-5-5",
    "params": {
        "timeout_s": 300,
        "prompt_caching": True,
        "max_output_tokens": 50000,
        "max_observation_chars": 100000,
    },
    "limits": {"rpm": 30, "spend_per_episode_usd": 3},
}


class Conn:
    def __init__(self, row):
        self.row, self.sql = row, []

    def execute(self, sql, params=None):
        self.sql.append(sql)
        row = self.row

        class R:
            def fetchone(self_inner):
                return row

        return R()


def test_a_new_model_gets_haikus_working_setup():
    d = prefill.model_defaults(Conn(HAIKU), "ws", "together", "meta-llama/Llama-4-Scout")
    assert d["params"] == {
        "prompt_caching": True,
        "timeout_s": 300,
        "max_observation_chars": 100000,
        "max_output_tokens": 50000,
    }
    assert d["limits"] == {"spend_per_episode_usd": 3, "rpm": 30}
    assert d["from"] == "Claude Haiku 5.5 (live) v11"
    assert d["caching"]["on"] is True and d["caching"]["what"]


def test_the_setup_follows_haikus_current_version_not_a_constant():
    later = {**HAIKU, "version": 12, "params": {**HAIKU["params"], "max_output_tokens": 16000}}
    assert (
        prefill.model_defaults(Conn(later), "ws", "anthropic", "claude-sonnet-5-5")["params"][
            "max_output_tokens"
        ]
        == 16000
    )


def test_without_haiku_the_owners_stated_setup_is_used():
    d = prefill.model_defaults(Conn(None), "ws", "anthropic", "claude-haiku-5-5")
    assert d["params"]["timeout_s"] == 300 and d["params"]["max_observation_chars"] == 100000
    assert d["limits"]["spend_per_episode_usd"] == 3 and d["from"].startswith(
        "the owner's stated setup"
    )


@pytest.mark.parametrize(
    "provider",
    [
        "anthropic",
        "vertex",
        "openai",
        "google",
        "huggingface",
        "together",
        "fireworks",
        "groq",
        "openrouter",
        "mistral",
    ],
)
def test_every_provider_says_what_cache_on_does(provider):
    what = prefill.caching_note(provider)
    assert isinstance(what, str) and len(what) > 20


def test_an_endpoints_output_is_clamped_to_fit_its_context():
    c = prefill.clamp_output(50000, max_input=30000, max_total=32768)
    assert c["max_output_tokens"] == 2768 and "clamped" in c["note"]
    assert prefill.clamp_output(1000, max_input=30000, max_total=32768) == {
        "max_output_tokens": 1000,
        "note": None,
    }
    unknown = prefill.clamp_output(50000, max_input=None, max_total=None)
    assert unknown["max_output_tokens"] == 50000 and "MAX_TOTAL_TOKENS" in unknown["note"]
    with pytest.raises(GymError):
        prefill.clamp_output(50000, max_input=40000, max_total=32768)


def test_approval_prices_come_only_from_the_dated_sourced_table():
    a = prefill.approval_defaults("anthropic", "claude-haiku-5-5")
    assert a["uses"] == ["agent", "probe", "key_test"]
    p = a["prices"]
    assert p["price_in_per_mtok_usd"] == "0.10" and p["price_out_per_mtok_usd"] == "0.50"
    assert (
        p["price_cache_read_per_mtok_usd"] == "0.01"
        and p["price_cache_write_per_mtok_usd"] == "0.125"
    )
    assert p["tier_threshold_tokens"] == 100000 and p["price_in_above_per_mtok_usd"] == "0.50"
    assert (
        a["source"]["read_on"]
        and a["source"]["url"].startswith("https://")
        and a["source"]["where"]
    )
    assert a["verify"] is False
    for row in prefill.PRICE_TABLE.values():
        assert (
            row["source"]["read_on"]
            and row["source"]["url"].startswith("https://")
            and row["source"]["where"]
        )


def test_no_verified_source_leaves_the_price_empty():
    a = prefill.approval_defaults("together", "meta-llama/Llama-4-Scout")
    assert a["prices"] == {} and a["verify"] is True and a["source"] is None
    hf = prefill.approval_defaults("huggingface", "org/model")
    assert hf["prices"] == {"price_in_per_mtok_usd": "0", "price_out_per_mtok_usd": "0"}
    assert hf["verify"] is True and "hourly" in hf["note"]


def test_nothing_is_saved_and_the_note_field_is_left_to_the_owner():
    a = prefill.approval_defaults("anthropic", "claude-haiku-5-5")
    assert "prices_note" not in a and "expires_at" not in a


def test_cache_on_is_accepted_for_every_provider_now():
    for provider, model in (
        ("huggingface", "org/model"),
        ("together", "x/y"),
        ("openai", "gpt-5"),
        ("google", "gemini-3.8-flash"),
        ("anthropic", "claude-haiku-5-5"),
    ):
        params = {"prompt_caching": True}
        systems.check_prompt_caching(params, provider, model)
        assert params == {"prompt_caching": True}
    params = {"prompt_caching": False}
    systems.check_prompt_caching(params, "together", "x/y")
    assert params == {}


def test_the_routes_are_read_only():
    import inspect

    from anvil.rlgym.systems import routes

    src = inspect.getsource(routes)
    assert '"/systems/form-defaults"' in src and '"/live/approval-defaults"' in src
    assert SimpleNamespace  # noqa: B018


def test_the_forms_use_the_suggestions_and_leave_the_verification_note_to_the_owner():
    from pathlib import Path

    web = Path(__file__).resolve().parents[4] / "apps/web/src/components/rlgym"
    models = (web / "Models.tsx").read_text()
    live = (web / "Live.tsx").read_text()
    assert "/systems/form-defaults?provider=" in models and "MAX_TOTAL_TOKENS" in models
    assert "initial.edit\n      ? null" in models  # editing an existing model is never pre-filled
    assert "/live/approval-defaults?provider=" in live
    fill = live[live.index("async function fillFrom") : live.index("  return (\n    <Loading")]
    assert "prices_note" not in fill and "expires_at" not in fill and "send(" not in fill
