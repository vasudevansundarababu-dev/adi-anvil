"""Verify scripted E13 cohort differences without touching paid accounting."""

from dataclasses import dataclass
from fractions import Fraction

from anvil.rlgym.common import require
from anvil.rlgym.live import scripted_ledger
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark


@dataclass(frozen=True)
class Pricing:
    projection: dict
    pins: dict
    turns: dict
    totals: dict
    successes: int


def _rows(c, ws, run_id):
    return c.execute(
        """SELECT t.episode_id,catalog_version,turn_number,turn_count,estimated_usd,
                  tokens_in,tokens_out,transcript_sha256,replay_latency_ms,price_card_sha256,
                  tokenizer_name,tokenizer_sha256,approximate_tokenizer
           FROM systems.scripted_provider_turns t
           JOIN runs.episodes e ON (e.workspace_id,e.run_id,e.id)=(t.workspace_id,t.run_id,t.episode_id)
           WHERE t.workspace_id=%s AND t.run_id=%s AND e.kind='case'
           ORDER BY t.episode_id,catalog_version,turn_number""",
        (ws, run_id),
    ).fetchall()


def read(data, rows, view):
    """Check the canonical display against the pinned raw turn cohort and exact rate cards."""
    ledger = view["benchmark"].get("scripted_ledger") or {}
    header = view["header"].get("scripted_e13") or {}
    pinned = any(
        row.get("scripted_turns_sha256") for row in data.manifest.get("native_attempts", ())
    )
    if not pinned and ledger.get("status") != "measured" and header.get("status") != "measured":
        return None
    episode_pins = benchmark._ordinary_ledger_pins(data, rows)
    successes = sum(row["outcome"] == "passed" for row in rows)
    cards = scripted_ledger.PILOT_PRICE_CARDS
    estimates = ledger.get("estimates") or []
    by_card = {row["catalog_version"]: row for row in estimates}
    require(
        ledger == header
        and ledger.get("metric_id") == "E13"
        and ledger.get("source") == scripted_ledger.SOURCE
        and ledger.get("status") == "measured"
        and ledger.get("note") == scripted_ledger.WATERMARK
        and episode_pins
        and successes
        and len(estimates) == len(cards)
        and by_card.keys() == cards.keys()
        and ledger.get("estimate_ledger_sha256") == jcs_sha256(episode_pins),
        "HASH_MISMATCH",
        "Priced E13 needs the exact complete canonical estimate and pinned cohort",
    )
    assignments = {row["episode_id"]: (row["case_id"], row["attempt"]) for row in rows}
    records = {eid: [] for eid in episode_pins}
    grouped = {version: {} for version in cards}
    normalized = {}
    for turn in _rows(data.c, data.ws, data.run["id"]):
        eid, version = turn["episode_id"], turn["catalog_version"]
        require(
            eid in records and version in grouped,
            "HASH_MISMATCH",
            "A turn is outside the exact priced attempt cohort",
        )
        records[eid].append(turn)
        grouped[version].setdefault(eid, []).append(turn)
        slot = (*assignments[eid], version, turn["turn_number"])
        normalized[slot] = {key: turn[key] for key in scripted_ledger.TURN_FIELDS}
    require(
        all(
            scripted_ledger._turn_digest(turns) == episode_pins[eid]
            for eid, turns in records.items()
        ),
        "HASH_MISMATCH",
        "Raw scripted turns do not match their exact per-attempt usage pins",
    )

    transcript = {}
    totals, public_estimates = {}, []
    for version, card in cards.items():
        turns = scripted_ledger._ledger_rows(
            grouped[version], set(episode_pins), version, transcript
        )
        require(turns, "HASH_MISMATCH", "The exact four priced turn cohorts could not be verified")
        total = sum(row["estimated_usd"] for row in turns)
        tokenizer, tokenizer_hash, approximate = scripted_ledger._meter_pin(turns[0])
        expected = {
            "source": scripted_ledger.SOURCE,
            "label": f"{scripted_ledger.WATERMARK}, priced as {version} ({card.model})",
            "catalog_version": version,
            "provider": card.provider,
            "model_id": card.model,
            "price_card_sha256": card.sha256,
            "price_source_url": card.source_url,
            "price_checked_on": card.checked_on,
            "tokenizer": tokenizer,
            "tokenizer_sha256": tokenizer_hash,
            "approximate_tokenizer": approximate,
            "estimated_usd": float(total),
            "usd_per_verified_success": float(total / successes),
            "verified_successes": successes,
            "scoped_attempts": len(episode_pins),
            "turns": len(turns),
            "actual_spend_usd": 0,
        }
        require(
            all(by_card[version].get(key) == value for key, value in expected.items()),
            "HASH_MISMATCH",
            "A displayed E13 estimate differs from its exact scoped numerator or denominator",
        )
        totals[version] = total
        public_estimates.append(expected)
    return Pricing(
        {
            "metric_id": "E13",
            "source": scripted_ledger.SOURCE,
            "status": "measured",
            "estimate_ledger_sha256": ledger["estimate_ledger_sha256"],
            "estimates": public_estimates,
        },
        {assignments[eid]: digest for eid, digest in episode_pins.items()},
        normalized,
        totals,
        successes,
    )


def _exact(side, version):
    value = side.totals[version]
    return {
        "estimated_usd": str(value),
        "verified_successes": side.successes,
        "usd_per_verified_success": str(Fraction(value) / side.successes),
    }


def _comparison(before, after):
    return {
        "before": before.projection,
        "after": after.projection,
        "exact_target": {
            key: {"before": _exact(before, key), "after": _exact(after, key)}
            for key in before.totals
        },
    }


def _verify_final_turn(before, after, case_id, attempt, witnesses, verified_counts):
    from types import SimpleNamespace

    from anvil.rlgym.live import approvals

    require(
        before.turns.keys() == after.turns.keys(),
        "CONTENT_BLOCKED",
        "Outcome comparison needs the same priced turn roster",
    )
    left, right = witnesses
    number = left["turn_number"]
    old, new = left["transcript_sha256"], right["transcript_sha256"]
    require(
        number == right["turn_number"]
        and old != new
        and before.pins.keys() == after.pins.keys()
        and {slot for slot in before.pins if before.pins[slot] != after.pins[slot]}
        == {(case_id, attempt)},
        "CONTENT_BLOCKED",
        "Only the selected attempt's priced final submission may change",
    )
    selected = {
        (case_id, attempt, catalog_version, number)
        for catalog_version in scripted_ledger.PILOT_PRICE_CARDS
    }
    require(
        selected <= before.turns.keys(),
        "CONTENT_BLOCKED",
        "The final submission needs each exact model's priced turn",
    )
    for slot, prior in before.turns.items():
        later = after.turns[slot]
        expected = {**prior, "transcript_sha256": new}
        if slot in selected and verified_counts is not None:
            left_counts, right_counts = verified_counts
            expected.update(tokens_in=right_counts[0], tokens_out=right_counts[1])
            card = scripted_ledger.PILOT_PRICE_CARDS[slot[2]].prices()
            old_cost, new_cost = (
                approvals.call_cost(
                    card, SimpleNamespace(tokens_in=counts[0], tokens_out=counts[1])
                )
                for counts in (left_counts, right_counts)
            )
            require(
                (prior["tokens_in"], prior["tokens_out"]) == left_counts
                and after.totals[slot[2]] - before.totals[slot[2]] == new_cost - old_cost,
                "CONTENT_BLOCKED",
                "Diagnostic pricing must match the independently tokenized terminal transcript",
            )
        require(
            prior == later
            if slot not in selected
            else (
                prior["turn_count"] == prior["turn_number"] == number
                and prior["replay_latency_ms"] == 0
                and prior["transcript_sha256"] == old
                and later == expected
            ),
            "CONTENT_BLOCKED",
            "Outcome pricing can change only the terminal transcript digest, at the same prices and clock",
        )


def compare_outcome(before, after, *, final_change=None, verified_terminal_counts=None):
    require(
        verified_terminal_counts is None or final_change is not None,
        "CONTENT_BLOCKED",
        "The terminal transcript requires an exact comparison witness",
    )
    if before is None and after is None and final_change is None:
        return None
    require(
        before is not None and after is not None and before.successes == after.successes + 1,
        "CONTENT_BLOCKED",
        "Outcome coupling needs two priced cohorts with one fewer verified success",
    )
    if final_change is None:
        require(
            before.pins == after.pins,
            "CONTENT_BLOCKED",
            "Outcome coupling needs the same per-attempt pinned usage",
        )
    else:
        _verify_final_turn(before, after, *final_change, verified_terminal_counts)
    require(
        verified_terminal_counts is not None or before.totals == after.totals,
        "CONTENT_BLOCKED",
        "Outcome coupling needs the same exact priced numerators",
    )
    return _comparison(before, after)


def compare_price(before, after, case_id, attempt):
    require(
        before is not None
        and after is not None
        and before.successes == after.successes
        and before.turns.keys() == after.turns.keys(),
        "CONTENT_BLOCKED",
        "Direct E13 requires both exact priced cohorts and a fixed verified success count",
    )
    permitted_fields = {"tokens_in", "tokens_out", "transcript_sha256"}
    changed = {}
    for slot, left in before.turns.items():
        right = after.turns[slot]
        fields = {key for key in left if left[key] != right[key]}
        if fields:
            require(
                slot[:2] == (case_id, attempt)
                and "transcript_sha256" in fields
                and fields & {"tokens_in", "tokens_out"}
                and fields <= permitted_fields,
                "CONTENT_BLOCKED",
                "Direct E13 needs one priced transcript turn with the same clock, tokenizer and price card",
            )
            changed[slot] = left["transcript_sha256"], right["transcript_sha256"]
    require(
        len(changed) == len(scripted_ledger.PILOT_PRICE_CARDS)
        and len({slot[3] for slot in changed}) == len(set(changed.values())) == 1
        and all(before.totals[key] != after.totals[key] for key in before.totals),
        "CONTENT_BLOCKED",
        "Direct E13 needs one priced transcript turn that moves all four exact model estimates",
    )
    first = next(iter(changed))
    old, new = changed[first]
    return {
        **_comparison(before, after),
        "changed_turn": {
            "turn_number": first[3],
            "before_transcript_sha256": old,
            "after_transcript_sha256": new,
        },
    }


def compare_extra_read(before, after, slot, witness):
    """Verify the same native estimate plus the precise four extra terminal-read prices."""
    from types import SimpleNamespace

    from anvil.rlgym.live import approvals

    require(
        before is not None
        and after is not None
        and before.successes == after.successes
        and before.pins.keys() == after.pins.keys()
        and {key for key in before.pins if before.pins[key] != after.pins[key]} == {slot}
        and before.turns.keys() <= after.turns.keys(),
        "CONTENT_BLOCKED",
        "E14 requires equal verified success and the same four priced cohorts",
    )
    for key, prior in before.turns.items():
        continued = key[:2] == slot
        expected = {**prior, "turn_count": prior["turn_count"] + 1} if continued else prior
        require(
            after.turns[key] == expected,
            "CONTENT_BLOCKED",
            "A prior priced turn changed beyond one added read",
        )
    extra = after.turns.keys() - before.turns.keys()
    require(
        len(extra) == len(scripted_ledger.PILOT_PRICE_CARDS)
        and {key[:2] for key in extra} == {slot}
        and {key[2] for key in extra} == scripted_ledger.PILOT_PRICE_CARDS.keys(),
        "CONTENT_BLOCKED",
        "E14 requires exactly one new terminal read turn for each pinned model",
    )
    for key in extra:
        version, number = key[2:]
        turn = after.turns[key]
        prior = after.turns.get((*slot, version, number - 1), {})
        cost = approvals.call_cost(
            scripted_ledger.PILOT_PRICE_CARDS[version].prices(),
            SimpleNamespace(tokens_in=turn["tokens_in"], tokens_out=turn["tokens_out"]),
        )
        require(
            turn["turn_count"] == turn["turn_number"] == number
            and turn["replay_latency_ms"] == 0
            and prior.get("turn_count") == number
            and turn["transcript_sha256"] == witness["transcript_sha256"]
            and before.totals[version] + cost == after.totals[version],
            "CONTENT_BLOCKED",
            "E14 pricing needs the exact additional turn at unchanged native clock and model prices",
        )
    return _comparison(before, after)
