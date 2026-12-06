"""Prompt caching (owner: "Yes, build caching"): the Anthropic adapter marks the system prompt and the latest turn
with cache_control when the model version's params.prompt_caching is on, keeps every earlier turn byte-identical
(append-only), reads the cache token counts, and the meter prices cache writes, cache reads and Haiku 5.5's
<=100K / >100K prompt tiers from the approval's fields. No real API is called."""

import json
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.common import GymError
from anvil.rlgym.live import approvals
from anvil.rlgym.live import gateway as gw

KEY = "sk-" + "test-not-a-real-key-0000"
LONG = "Rules. " * 400  # well above the 512-token minimum
MSGS = [
    {"role": "system", "content": LONG},
    {"role": "user", "content": "Task."},
    {"role": "assistant", "content": '{"tool": "a"}'},
    {"role": "user", "content": "Observation: {}"},
]
USAGE = {
    "input_tokens": 40,
    "output_tokens": 10,
    "cache_creation_input_tokens": 300,
    "cache_read_input_tokens": 2000,
}


def run(messages, caching, model="claude-haiku-5-5", provider="anthropic"):
    seen = []

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(
            200,
            json={
                "id": "m",
                "content": [{"type": "text", "text": "{}"}],
                "usage": USAGE,
                "stop_reason": "end_turn",
            },
        )

    g = gw.Gateway(
        transport=httpx.MockTransport(handler),
        credentials={p: SecretStr(KEY) for p in gw.PROVIDERS},
        vertex=("proj", "us-east5"),
    )
    out = g.complete(provider, model, messages, max_output_tokens=16, prompt_caching=caching)
    return seen[0], out


def strip_markers(body):
    """The request with cache markers removed and text blocks flattened back to strings."""

    def flat(content):
        if isinstance(content, list):
            return "".join(b["text"] for b in content)
        return content

    b = dict(body)
    b["system"] = flat(b.get("system"))
    b["messages"] = [{"role": m["role"], "content": flat(m["content"])} for m in b["messages"]]
    return b


def test_without_the_flag_the_request_is_as_before():
    body, out = run(MSGS, False)
    assert body["system"] == LONG and body["messages"] == MSGS[1:]
    assert "cache_control" not in json.dumps(body)


def test_with_the_flag_system_and_latest_turn_carry_the_marker():
    body, _ = run(MSGS, True)
    assert body["system"] == [
        {"type": "text", "text": LONG, "cache_control": {"type": "ephemeral"}}
    ]
    last = body["messages"][-1]["content"]
    assert last == [
        {"type": "text", "text": "Observation: {}", "cache_control": {"type": "ephemeral"}}
    ]
    for m in body["messages"][:-1]:
        assert "cache_control" not in json.dumps(m)
    assert json.dumps(body).count("cache_control") == 2  # within the API's 4 breakpoints


def test_request_content_is_identical_apart_from_markers():
    plain, _ = run(MSGS, False)
    cached, _ = run(MSGS, True)
    assert strip_markers(cached) == strip_markers(plain)


def test_earlier_turns_render_the_same_on_the_next_call():
    first, _ = run(MSGS, True)
    nxt = MSGS + [
        {"role": "assistant", "content": '{"tool": "b"}'},
        {"role": "user", "content": "Observation: 2"},
    ]
    second, _ = run(nxt, True)

    def no_marker(m):
        return [{k: v for k, v in b.items() if k != "cache_control"} for b in m["content"]]

    # Append-only: every turn of the first request reappears unchanged (markers aside) as a prefix of the second.
    assert [no_marker(m) for m in first["messages"]] == [
        no_marker(m) for m in second["messages"][: len(first["messages"])]
    ]
    assert first["system"] == second["system"]


def test_below_the_minimum_no_marker_is_sent():
    short = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Say OK."}]
    body, _ = run(short, True)
    assert "cache_control" not in json.dumps(body)
    assert gw.cache_minimum("claude-haiku-5-5") == 512
    assert gw.cache_minimum("claude-haiku-4-5") == 4096


def test_vertex_claude_gets_the_same_markers():
    body, _ = run(MSGS, True, provider="vertex")
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_cache_tokens_are_read():
    _, out = run(MSGS, True)
    assert (out.tokens_in, out.cache_write_tokens, out.cache_read_tokens, out.tokens_out) == (
        40,
        300,
        2000,
        10,
    )
    assert out.prompt_tokens == 2340


# --- the meter ------------------------------------------------------------------------------------------------

OLD = {"price_in_per_mtok_usd": Decimal("1"), "price_out_per_mtok_usd": Decimal("1")}
HAIKU = {
    "price_in_per_mtok_usd": Decimal("0.10"),
    "price_out_per_mtok_usd": Decimal("0.50"),
    "price_cache_write_per_mtok_usd": Decimal("0.125"),
    "price_cache_read_per_mtok_usd": Decimal("0.01"),
    "tier_threshold_tokens": 100000,
    "price_in_above_per_mtok_usd": Decimal("0.50"),
    "price_out_above_per_mtok_usd": Decimal("2.50"),
    "price_cache_write_above_per_mtok_usd": Decimal("0.625"),
    "price_cache_read_above_per_mtok_usd": Decimal("0.05"),
}


def done(tin, tout, write=0, read=0):
    return gw.Completion(
        text="", tokens_in=tin, tokens_out=tout, cache_write_tokens=write, cache_read_tokens=read
    )


def test_an_old_approval_prices_as_before():
    assert approvals.call_cost(OLD, done(1_000_000, 1_000_000)) == Decimal("2")


def test_an_old_approval_prices_cache_tokens_conservatively():
    # No cache prices recorded: a write at 1.25x and a read at the full input price (never cheaper than verified).
    assert approvals.call_cost(OLD, done(0, 0, write=1_000_000)) == Decimal("1.25")
    assert approvals.call_cost(OLD, done(0, 0, read=1_000_000)) == Decimal("1")


def test_tier_at_or_below_the_threshold():
    c = done(20_000, 1_000, write=10_000, read=70_000)  # prompt 100,000 tokens: the lower tier
    want = (
        Decimal(20_000) * Decimal("0.10")
        + Decimal(10_000) * Decimal("0.125")
        + Decimal(70_000) * Decimal("0.01")
        + Decimal(1_000) * Decimal("0.50")
    ) / Decimal(1_000_000)
    assert approvals.call_cost(HAIKU, c) == want


def test_tier_above_the_threshold_prices_every_token_higher():
    c = done(20_000, 1_000, write=10_000, read=70_001)
    want = (
        Decimal(20_000) * Decimal("0.50")
        + Decimal(10_000) * Decimal("0.625")
        + Decimal(70_001) * Decimal("0.05")
        + Decimal(1_000) * Decimal("2.50")
    ) / Decimal(1_000_000)
    assert approvals.call_cost(HAIKU, c) == want


def test_worst_case_uses_the_dearest_prices():
    # The cap check never under-counts: the highest input-side price and the highest output price.
    assert approvals.max_cost(HAIKU, 1_000_000, 1_000_000, caching=True) == Decimal(
        "0.625"
    ) + Decimal("2.50")
    assert approvals.max_cost(HAIKU, 1_000_000, 1_000_000) == Decimal("0.50") + Decimal("2.50")
    assert approvals.max_cost(OLD, 1_000_000, 1_000_000) == Decimal("2")  # as before
    assert approvals.max_cost(OLD, 1_000_000, 1_000_000, caching=True) == Decimal("2.25")


def test_price_fields_are_validated():
    ok = approvals.price_fields(
        {
            "price_in_per_mtok_usd": "0.10",
            "price_out_per_mtok_usd": "0.50",
            "price_cache_write_per_mtok_usd": "0.125",
            "price_cache_read_per_mtok_usd": "0.01",
            "tier_threshold_tokens": 100000,
            "price_in_above_per_mtok_usd": "0.50",
            "price_out_above_per_mtok_usd": "2.50",
        }
    )
    assert ok["tier_threshold_tokens"] == 100000 and ok["price_cache_read_per_mtok_usd"] == Decimal(
        "0.01"
    )
    assert ok["price_cache_write_above_per_mtok_usd"] is None
    assert (
        approvals.price_fields({"price_in_per_mtok_usd": 1, "price_out_per_mtok_usd": 1})[
            "tier_threshold_tokens"
        ]
        is None
    )
    with pytest.raises(GymError):  # a threshold needs the prices above it
        approvals.price_fields(
            {
                "price_in_per_mtok_usd": 1,
                "price_out_per_mtok_usd": 1,
                "tier_threshold_tokens": 100000,
            }
        )
    with pytest.raises(GymError):
        approvals.price_fields(
            {
                "price_in_per_mtok_usd": 1,
                "price_out_per_mtok_usd": 1,
                "price_cache_read_per_mtok_usd": -1,
            }
        )


def test_the_ledger_records_cache_tokens():
    rows = []

    class C:
        def execute(self, sql, params):
            rows.append((sql, params))

    a = {"id": "la-1", "provider": "anthropic", "model_id": "claude-haiku-5-5"}
    approvals.record(
        C(), "ws", a, "agent", "ok", completion=done(40, 10, 300, 2000), cost=Decimal("0.01")
    )
    sql, params = rows[0]
    assert "cache_write_tokens" in sql and "cache_read_tokens" in sql
    assert 300 in params and 2000 in params


# --- the model version flag -------------------------------------------------------------------------------------


def test_the_flag_is_a_boolean_and_false_is_the_same_as_absent():
    from anvil.rlgym.systems import service

    p = {"prompt_caching": True}
    service.check_prompt_caching(p, "anthropic", "claude-haiku-5-5")
    assert p == {"prompt_caching": True}
    p = {"prompt_caching": False}
    service.check_prompt_caching(p, "anthropic", "claude-haiku-5-5")
    assert p == {}  # one config hash with the flag off or left out (D-052)
    with pytest.raises(GymError):
        service.check_prompt_caching({"prompt_caching": "yes"}, "anthropic", "claude-haiku-5-5")
    # Owner, 26 Nov ("enable cache" for every model): on is accepted for every provider; only Claude gets markers.
    p = {"prompt_caching": True}
    service.check_prompt_caching(p, "google", "gemini-3.8-flash")
    assert p == {"prompt_caching": True}


def test_migration_keeps_approvals_final_and_is_additive():
    from anvil.config import ROOT

    sql = (ROOT / "services/backend/migrations/074_rlgym_cache_prices.sql").read_text()
    assert "CREATE OR REPLACE FUNCTION systems.live_approval_guard()" in sql
    for col in approvals.PRICE_FIELDS[2:] + ("tier_threshold_tokens",):
        assert f"NEW.{col}" in sql and f"OLD.{col}" in sql and f"ADD COLUMN {col}" in sql
    assert "DROP" not in sql.upper().replace("DROPPED", "")
