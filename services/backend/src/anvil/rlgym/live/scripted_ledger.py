"""Provider-free turn evidence for the ordinary saved-suite rehearsal."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import urlsplit

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

SOURCE = "scripted_ledger"
WATERMARK = "dry-run estimate, scripted provider"
SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_INTEGER = 2_147_483_647


@dataclass(frozen=True)
class PriceCard:
    provider: str
    model: str
    checked_on: str
    source_url: str
    input_per_million: Decimal
    output_per_million: Decimal
    above: tuple[int, Decimal, Decimal] | None = None
    catalog_version: str = ""

    def __post_init__(self):
        source = urlsplit(self.source_url)
        try:
            checked = date.fromisoformat(self.checked_on)
        except ValueError:
            checked = None
        require(
            bool(self.provider and self.model)
            and checked is not None
            and checked.isoformat() == self.checked_on
            and source.scheme == "https"
            and bool(source.hostname)
            and not any((source.username, source.password, source.query, source.fragment)),
            "CONTENT_BLOCKED",
            "Scripted pricing requires the exact model and dated provider source",
        )
        amounts = (self.input_per_million, self.output_per_million)
        if self.above:
            threshold, high_input, high_output = self.above
            require(
                type(threshold) is int and threshold > 0, "CONTENT_BLOCKED", "Invalid price tier"
            )
            amounts += (high_input, high_output)
        require(
            all(isinstance(rate, Decimal) and rate.is_finite() and rate >= 0 for rate in amounts),
            "CONTENT_BLOCKED",
            "Scripted pricing requires nonnegative finite rates",
        )

    def prices(self):
        prices = {
            "price_in_per_mtok_usd": self.input_per_million,
            "price_out_per_mtok_usd": self.output_per_million,
        }
        if self.above:
            threshold, high_input, high_output = self.above
            prices.update(
                tier_threshold_tokens=threshold,
                price_in_above_per_mtok_usd=high_input,
                price_out_above_per_mtok_usd=high_output,
            )
        return prices

    @property
    def sha256(self):
        return jcs_sha256(
            {
                "catalog_version": self.catalog_version,
                "provider": self.provider,
                "model": self.model,
                "checked_on": self.checked_on,
                "source_url": self.source_url,
                "prices": {key: str(value) for key, value in self.prices().items()},
            }
        )


# A-135. Versioned rate cards for the scoped local benchmark pilot.
PILOT_PRICE_CARDS = {
    card.catalog_version: card
    for card in (
        PriceCard(
            "anthropic",
            "claude-haiku-5-5",
            "2026-12-08",
            "https://platform.claude.com/docs/en/about-claude/pricing",
            Decimal("0.10"),
            Decimal("0.50"),
            (100_000, Decimal("0.50"), Decimal("2.50")),
            catalog_version="claude-haiku-5.5-live@12",
        ),
        PriceCard(
            "together",
            "deepseek-ai/DeepSeek-V4.1-Flash",
            "2026-12-08",
            "https://www.together.ai/models/deepseek-v4-1-flash",
            Decimal("0.30"),
            Decimal("1.20"),
            catalog_version="deep-seek@1",
        ),
        PriceCard(
            "together",
            "moonshotai/Kimi-K3.1-Pro",
            "2026-12-08",
            "https://www.together.ai/blog/kimi-k3-1-pro-api",
            Decimal("2.00"),
            Decimal("10.00"),
            catalog_version="moon-shot-kimi@1",
        ),
        PriceCard(
            "together",
            "Qwen/Qwen4-Max",
            "2026-12-08",
            "https://www.together.ai/blog/qwen4-max",
            Decimal("1.50"),
            Decimal("4.50"),
            catalog_version="qwen-4-max@1",
        ),
    )
}


@dataclass(frozen=True)
class ScriptedTurn:
    number: int
    turn_count: int
    tokens_in: int
    tokens_out: int
    latency_ms: int
    transcript_sha256: str
    tokenizer_sha256: str
    price: PriceCard
    tokenizer_name: str = ""
    approximate_tokenizer: bool = False

    def __post_init__(self):
        require(
            all(
                type(value) is int and 0 <= value <= MAX_INTEGER
                for value in (
                    self.number,
                    self.turn_count,
                    self.tokens_in,
                    self.tokens_out,
                    self.latency_ms,
                )
            )
            and 1 <= self.number <= self.turn_count
            and isinstance(self.transcript_sha256, str)
            and SHA256.fullmatch(self.transcript_sha256)
            and isinstance(self.tokenizer_sha256, str)
            and SHA256.fullmatch(self.tokenizer_sha256)
            and isinstance(self.price, PriceCard)
            and self.price == PILOT_PRICE_CARDS.get(self.price.catalog_version)
            and isinstance(self.tokenizer_name, str)
            and bool(self.tokenizer_name.strip())
            and type(self.approximate_tokenizer) is bool,
            "CONTENT_BLOCKED",
            "Scripted turn evidence requires bounded counts, replay timing and pinned sources",
        )


def append(c, ws, run_id, episode_id, turn, estimate):
    # Join the immutable ordinary manifest and an actual case episode before accepting any usage.
    written = c.execute(
        """INSERT INTO systems.scripted_provider_turns
               (workspace_id, run_id, episode_id, turn_number, turn_count, billed_provider, model_id, catalog_version,
                tokens_in, tokens_out, replay_latency_ms, estimated_usd, transcript_sha256,
                tokenizer_sha256, tokenizer_name, approximate_tokenizer,
                price_card_sha256, price_checked_on, price_source_url)
           SELECT r.workspace_id,r.id,e.id,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
             FROM runs.runs r
             JOIN runs.run_manifests m ON (m.workspace_id,m.run_id)=(r.workspace_id,r.id)
             JOIN runs.episodes e ON (e.workspace_id,e.run_id)=(r.workspace_id,r.id)
            WHERE (r.workspace_id,r.id,e.id)=(%s,%s,%s)
              AND e.kind='case'
              AND r.execution_mode='controlled_mock'
              AND r.live_approvals IS NULL
              AND m.manifest @> '{"release_scope":"ordinary_qualified","provider_mode":"not_invoked",
                                   "provider_calls":0,"spent_usd":0}'::jsonb
              AND NOT m.manifest @> '{"synthetic_control":true}'::jsonb""",
        (
            turn.number,
            turn.turn_count,
            turn.price.provider,
            turn.price.model,
            turn.price.catalog_version,
            turn.tokens_in,
            turn.tokens_out,
            turn.latency_ms,
            estimate,
            turn.transcript_sha256,
            turn.tokenizer_sha256,
            turn.tokenizer_name,
            turn.approximate_tokenizer,
            turn.price.sha256,
            date.fromisoformat(turn.price.checked_on),
            turn.price.source_url,
            ws,
            run_id,
            episode_id,
        ),
    ).rowcount
    require(written == 1, "CONTENT_BLOCKED", "Scripted usage requires an ordinary rehearsal case")


TURN_FIELDS = (
    "catalog_version",
    "turn_number",
    "turn_count",
    "tokens_in",
    "tokens_out",
    "replay_latency_ms",
    "transcript_sha256",
    "tokenizer_sha256",
    "tokenizer_name",
    "approximate_tokenizer",
    "price_card_sha256",
)


def _turn_digest(rows):
    return jcs_sha256(
        sorted(
            ([row[field] for field in TURN_FIELDS] for row in rows),
            key=lambda fields: (fields[0], fields[1]),
        )
    )


def pin(turns):
    """Bind the verified replay usage to the immutable ordinary run manifest."""
    return _turn_digest(
        {
            "catalog_version": row.price.catalog_version,
            "turn_number": row.number,
            "turn_count": row.turn_count,
            "tokens_in": row.tokens_in,
            "tokens_out": row.tokens_out,
            "replay_latency_ms": row.latency_ms,
            "transcript_sha256": row.transcript_sha256,
            "tokenizer_sha256": row.tokenizer_sha256,
            "tokenizer_name": row.tokenizer_name,
            "approximate_tokenizer": row.approximate_tokenizer,
            "price_card_sha256": row.price.sha256,
        }
        for row in turns
    )


def _meter_pin(turn):
    return turn["tokenizer_name"], turn["tokenizer_sha256"], turn["approximate_tokenizer"]


def _ledger_rows(turns, episodes, catalog_version, reference):
    from anvil.rlgym.live.approvals import call_cost

    if set(turns) != episodes:
        return None
    price = PILOT_PRICE_CARDS[catalog_version]
    flattened = []
    for episode_id, values in turns.items():
        numbers = [row["turn_number"] for row in values]
        if numbers != list(range(1, len(values) + 1)) or any(
            row["turn_count"] != len(values)
            or row["price_card_sha256"] != price.sha256
            or row["estimated_usd"]
            != call_cost(
                price.prices(),
                SimpleNamespace(tokens_in=row["tokens_in"], tokens_out=row["tokens_out"]),
            )
            for row in values
        ):
            return None
        transcript = [(row["transcript_sha256"], row["replay_latency_ms"]) for row in values]
        if transcript != reference.setdefault(episode_id, transcript):
            return None
        flattened.extend(values)
    return flattened if len({_meter_pin(turn) for turn in flattened}) == 1 else None


def estimates(c, ws, run_id, episode_pins, successes, *, tokenizer_pin=None):
    """Read all four estimates over the same complete ordinary replay transcript."""
    unavailable = {
        "metric_id": "E13",
        "source": SOURCE,
        "status": "unavailable",
        "note": "All four priced, tokenizer-pinned replay ledgers and verified successes are required.",
        "estimates": [],
    }
    if not episode_pins or not successes:
        return unavailable
    episode_ids = set(episode_pins)
    observed_episodes = {episode_id: [] for episode_id in episode_ids}
    groups = {version: {} for version in PILOT_PRICE_CARDS}
    turns = c.execute(
        """SELECT t.episode_id,catalog_version,turn_number,turn_count,estimated_usd,
                  tokens_in,tokens_out,transcript_sha256,replay_latency_ms,price_card_sha256,
                  tokenizer_name,tokenizer_sha256,approximate_tokenizer
           FROM systems.scripted_provider_turns t
           JOIN runs.episodes e ON (e.workspace_id,e.run_id,e.id)=(t.workspace_id,t.run_id,t.episode_id)
           WHERE t.workspace_id=%s AND t.run_id=%s AND e.kind='case'
           ORDER BY t.episode_id,catalog_version,turn_number""",
        (ws, run_id),
    ).fetchall()
    for row in turns:
        episode_id, version = row["episode_id"], row["catalog_version"]
        if version not in groups or episode_id not in observed_episodes:
            return unavailable
        observed_episodes[episode_id].append(row)
        groups[version].setdefault(episode_id, []).append(row)
    if any(_turn_digest(rows) != episode_pins[eid] for eid, rows in observed_episodes.items()):
        return unavailable
    estimates = []
    reference = {}
    for version, by_episode in groups.items():
        validated = _ledger_rows(by_episode, episode_ids, version, reference)
        if not validated:
            return unavailable
        price = PILOT_PRICE_CARDS[version]
        observed_tokenizer = _meter_pin(validated[0])
        if tokenizer_pin is not None and observed_tokenizer != tokenizer_pin:
            return unavailable
        tokenizer, tokenizer_sha256, approximate = observed_tokenizer
        total = sum(row["estimated_usd"] for row in validated)
        estimates.append(
            {
                "source": SOURCE,
                "label": f"{WATERMARK}, priced as {version} ({price.model})",
                "catalog_version": version,
                "provider": price.provider,
                "model_id": price.model,
                "tokenizer": tokenizer,
                "tokenizer_sha256": tokenizer_sha256,
                "approximate_tokenizer": approximate,
                "price_card_sha256": price.sha256,
                "price_source_url": price.source_url,
                "price_checked_on": price.checked_on,
                "estimated_usd": float(total),
                "usd_per_verified_success": float(total / successes),
                "verified_successes": successes,
                "scoped_attempts": len(episode_ids),
                "turns": len(validated),
                "actual_spend_usd": 0,
            }
        )
    return {
        **unavailable,
        "status": "measured",
        "note": WATERMARK,
        "estimate_ledger_sha256": jcs_sha256(episode_pins),
        "estimates": estimates,
    }
