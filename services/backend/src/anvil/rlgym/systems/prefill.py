"""Pre-filled model and approval forms (owner, 26 Nov 2026: "Please pre populate all the models including open weights
to enable cache, (same setup as Haiku)").

Suggestions only. The new-model form gets Haiku's working setup, read from Haiku's latest version in the workspace
(not a constant): caching on, timeout, observation length, max output, rpm, spend per episode. For an open-weight
endpoint the max output is clamped so input + output fits the endpoint's MAX_TOTAL_TOKENS, with a note. The approval
form gets provider, model id, the uses (agent, probe, key_test) and prices from PRICE_TABLE only, a dated table with a
source per row; without a verified source the price stays empty and the form says "verify price". Nothing here saves
anything: the owner checks the values, fills "Where and when you verified the prices", and saves; existing models
and approvals are never edited.
"""

from anvil.rlgym.common import GymError

REFERENCE_SYSTEM = "claude-haiku-5.5-live"
# The owner's stated setup (coordinator, 26 Nov), used only when the workspace has no Haiku reference version.
STATED = {
    "params": {
        "prompt_caching": True,
        "timeout_s": 300,
        "max_observation_chars": 100000,
        "max_output_tokens": 16000,
    },
    "limits": {"spend_per_episode_usd": 3, "rpm": 30},
}

# What "cache on" does, per provider. The agent's conversation is append-only (each call resends the history and adds
# the newest turn), so a provider that caches a shared prefix can reuse it. Only Anthropic (and Claude on Vertex) is
# sent anything for it; for the others caching is the provider's own and cached tokens are metered here at the full
# input price (never under-counted).
_CACHE = {
    "anthropic": "Marks the system prompt and the latest turn with cache_control, as Haiku does; each call reads the "
    "conversation so far from the cache. Cache writes and reads are metered at the approval's cache prices.",
    "vertex": "Claude on Vertex: marks the system prompt and the latest turn with cache_control, as on Anthropic. "
    "Cache writes and reads are metered at the approval's cache prices.",
    "openai": "OpenAI caches long prompt prefixes on its side automatically; no flag is sent. Cache on keeps the "
    "conversation append-only so the prefix is reused. Cached tokens are metered here at the full input price.",
    "google": "Gemini's implicit caching reuses repeated prefixes on models that support it; no flag is sent. Cache on "
    "keeps the conversation append-only. Cached tokens are metered here at the full input price.",
    "huggingface": "A TGI endpoint reuses a shared prompt prefix on the server when its prefix caching is on (TGI 3 "
    "turns it on by default); nothing is sent. The endpoint is billed by the hour, so caching saves time, not money.",
}
_CACHE_HOSTED = (
    "Any prompt caching is {name}'s own, for the models where it offers it; no flag is sent. Cache on keeps the "
    "conversation append-only so a cached prefix can be reused. Check {name}'s documentation for this model; cached "
    "tokens are metered here at the full input price."
)
_NAMES = {
    "together": "Together",
    "fireworks": "Fireworks",
    "groq": "Groq",
    "openrouter": "OpenRouter",
    "mistral": "Mistral",
    "mock": "the controlled mock",
}

# Prices per million tokens (USD), as strings (the approval stores decimals). Every row names where it was read and
# when; the approver still verifies against the live pricing page and records that in "Where and when you verified".
_SKILL = {
    "where": "claude-api skill (Claude Code 2.1.328): shared/models.md (input/output, Haiku 5.5's tiers) and "
    "shared/prompt-caching.md (cache reads 0.1x on Haiku, 0.05x on Opus 5.5 and Sonnet 5.5, 0.025x on Fable 5.2; "
    "5-minute cache writes 1.25x)",
    "url": "https://platform.claude.com/docs/en/about-claude/pricing",
    "read_on": "2026-11-26",
}
PRICE_TABLE = {
    ("anthropic", "claude-haiku-5-5"): {
        "prices": {
            "price_in_per_mtok_usd": "0.10",
            "price_out_per_mtok_usd": "0.50",
            "price_cache_write_per_mtok_usd": "0.125",
            "price_cache_read_per_mtok_usd": "0.01",
            "tier_threshold_tokens": 100000,
            "price_in_above_per_mtok_usd": "0.50",
            "price_out_above_per_mtok_usd": "2.50",
            "price_cache_write_above_per_mtok_usd": "0.625",
            "price_cache_read_above_per_mtok_usd": "0.05",
        },
        "source": _SKILL,
    },
    ("anthropic", "claude-sonnet-5-5"): {
        "prices": {
            "price_in_per_mtok_usd": "2",
            "price_out_per_mtok_usd": "10",
            "price_cache_write_per_mtok_usd": "2.50",
            "price_cache_read_per_mtok_usd": "0.10",
        },
        "source": _SKILL,
    },
    ("anthropic", "claude-opus-5-5"): {
        "prices": {
            "price_in_per_mtok_usd": "4",
            "price_out_per_mtok_usd": "20",
            "price_cache_write_per_mtok_usd": "5",
            "price_cache_read_per_mtok_usd": "0.20",
        },
        "source": _SKILL,
    },
    ("anthropic", "claude-fable-5-2"): {
        "prices": {
            "price_in_per_mtok_usd": "8",
            "price_out_per_mtok_usd": "40",
            "price_cache_write_per_mtok_usd": "10",
            "price_cache_read_per_mtok_usd": "0.20",
        },
        "source": _SKILL,
    },
}
DEFAULT_USES = ["agent", "probe", "key_test"]
# A vLLM endpoint reports only its whole context (max_model_len). The prompt is kept within this many tokens (KYC
# Judgment's conversation with the ~40000-character policy library; the owner's 65,536-token minimum context), and
# the output gets the rest. Editable in the form.
VLLM_INPUT_RESERVE = 65536


def caching_note(provider):
    return _CACHE.get(provider) or _CACHE_HOSTED.format(name=_NAMES.get(provider, provider))


def _reference(c, ws):
    return c.execute(
        """SELECT s.name, v.version, v.params, v.limits FROM systems.systems s
           JOIN systems.system_versions v ON v.workspace_id=s.workspace_id AND v.system_id=s.system_id
           WHERE s.workspace_id=%s AND s.system_id=%s ORDER BY v.version DESC LIMIT 1""",
        (ws, REFERENCE_SYSTEM),
    ).fetchone()


def model_defaults(c, ws, provider, model_id=None):
    """The new-model form's suggested settings: Haiku's latest version's setup with caching on."""
    ref = _reference(c, ws)
    if ref:
        p, lim = ref.get("params") or {}, ref.get("limits") or {}
        params = {
            "prompt_caching": True,
            "timeout_s": p.get("timeout_s", STATED["params"]["timeout_s"]),
            "max_observation_chars": p.get(
                "max_observation_chars", STATED["params"]["max_observation_chars"]
            ),
            "max_output_tokens": p.get("max_output_tokens", STATED["params"]["max_output_tokens"]),
        }
        limits = {
            "spend_per_episode_usd": lim.get(
                "spend_per_episode_usd", STATED["limits"]["spend_per_episode_usd"]
            ),
            "rpm": lim.get("rpm", STATED["limits"]["rpm"]),
        }
        source = f"{ref['name']} v{ref['version']}"
    else:
        params, limits = dict(STATED["params"]), dict(STATED["limits"])
        source = "the owner's stated setup (no Haiku version in this workspace)"
    return {
        "params": params,
        "limits": limits,
        "from": source,
        "caching": {"on": True, "what": caching_note(provider)},
        "note": "Suggested values: check them before saving. Nothing is saved until you save.",
    }


def clamp_output(max_output, max_input=None, max_total=None):
    """An open-weight endpoint serves at most MAX_TOTAL_TOKENS per call (input + output); with its MAX_INPUT_TOKENS the
    room left for output is the difference. Unknown limits keep the value and say so."""
    if not max_total:
        return {
            "max_output_tokens": max_output,
            "note": "Enter the endpoint's MAX_INPUT_TOKENS and MAX_TOTAL_TOKENS (its settings, or Test now, which reads "
            "/info) to check that input + output fits.",
        }
    room = int(max_total) - int(max_input or 0)
    if room <= 0:
        raise GymError(
            "VALIDATION_FAILED",
            "MAX_INPUT_TOKENS leaves no room for output within MAX_TOTAL_TOKENS",
            {"max_input": max_input, "max_total": max_total},
        )
    if int(max_output) <= room:
        return {"max_output_tokens": int(max_output), "note": None}
    return {
        "max_output_tokens": room,
        "note": f"Max output clamped from {max_output} to {room}: the endpoint's MAX_TOTAL_TOKENS {max_total} minus "
        f"MAX_INPUT_TOKENS {max_input or 0}.",
    }


def approval_defaults(provider, model_id):
    """The approval form's suggestions for one model: provider, exact id, uses, and prices only from PRICE_TABLE."""
    row = PRICE_TABLE.get((provider, model_id))
    out = {"provider": provider, "model_id": model_id, "uses": list(DEFAULT_USES)}
    if row:
        return {
            **out,
            "prices": dict(row["prices"]),
            "source": dict(row["source"]),
            "verify": False,
            "note": None,
        }
    if provider == "huggingface":
        return {
            **out,
            "prices": {"price_in_per_mtok_usd": "0", "price_out_per_mtok_usd": "0"},
            "source": None,
            "verify": True,
            "note": "An Inference Endpoint is billed by the hour: enter the hourly price from the endpoint's page "
            "(verify price). Token prices are 0.",
        }
    return {
        **out,
        "prices": {},
        "source": None,
        "verify": True,
        "note": "No verified price source in the RL Gym for this model: verify price on the provider's pricing page.",
    }
