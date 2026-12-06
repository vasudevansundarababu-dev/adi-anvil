"""D-194 A (owner, 29 Nov 2026: "we should try A first then C"): reader v2 accepts a final answer sent without its
{"final": …} wrapper only when the reply is exactly one JSON object whose top-level keys are exactly the output fields.

Known cases, from run-0256 (gpt-oss):
- e0101-like: exactly the 8 output fields, no wrapper → accepted, graded in full, flagged;
- e0106-like: the 8 fields plus "reason" → refused (an extra key);
- e0105-like: its own field names, two missing → refused;
- a missing key, prose around the object, a code fence, a nested object, an array, no schema → refused;
- the wrapper itself → as before, unflagged.
The sealed bundle is never changed; a re-score reads the same rule from the sealed raw turns.
"""

import copy
import json
from types import SimpleNamespace

import pytest

from anvil.rlgym.live import agent, final_reader

SCHEMA = {
    "type": "object",
    "required": ["recommendation", "rules_applied", "assessments", "notices_considered"],
    "properties": {
        k: {}
        for k in (
            "recommendation",
            "rules_applied",
            "assessments",
            "notices_considered",
            "risk_rating",
            "officer_verification",
            "audit_trail",
            "rationale",
        )
    },
}
FIELDS = agent.output_field_names(SCHEMA)
ANSWER = {
    "recommendation": "request_information",
    "rules_applied": ["R-1"],
    "assessments": [],
    "notices_considered": [],
    "risk_rating": {"level": "low"},
    "officer_verification": True,
    "audit_trail": [],
    "rationale": "r",
}


def test_exactly_the_output_fields_is_accepted():
    assert final_reader.exact_final(json.dumps(ANSWER, indent=2), FIELDS) == ANSWER
    assert (
        final_reader.exact_final("\n  " + json.dumps(ANSWER) + "  \n", FIELDS) == ANSWER
    )  # whitespace only


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({**ANSWER, "reason": "extra"}),  # e0106: an extra key
        json.dumps({k: v for k, v in ANSWER.items() if k != "rationale"}),  # a missing key
        json.dumps(
            {"recommendation": "x", "conclusion": "y", "principle": "z"}
        ),  # e0105: its own field names
        "Here is my answer: " + json.dumps(ANSWER),  # prose plus an object
        json.dumps(ANSWER) + "\nThat is my decision.",  # an object plus prose
        "```json\n" + json.dumps(ANSWER) + "\n```",  # a code fence is not exactly one object
        json.dumps({"answer": ANSWER}),  # nested under another key
        json.dumps([ANSWER]),  # an array
        json.dumps(ANSWER)[:-1],  # broken JSON
        "",
    ],
)
def test_anything_else_stays_unreadable(text):
    assert final_reader.exact_final(text, FIELDS) is None


def test_without_output_fields_only_the_wrapper_counts():
    assert final_reader.exact_final(json.dumps(ANSWER), []) is None


def _run(replies, schema=SCHEMA):
    it = iter(replies)
    log = {}
    policy = agent.live_agent(
        lambda m: SimpleNamespace(text=next(it), finish_reason="end_turn"),
        "Review.",
        [],
        log=log,
        max_tool_calls=10,
        output_schema=schema,
    )
    return next(policy), log


def test_the_live_agent_takes_the_unwrapped_answer_and_records_the_slip():
    out, log = _run([json.dumps(ANSWER)])
    assert out == {"final": ANSWER}
    assert log["final_wrapper_missing"] == {
        "turn": 1,
        "reader": final_reader.VERSION,
        "source": "the reply itself (reader v2)",
    }
    assert log["turns"][0]["parsed"] == "final_unwrapped" and "nudge" not in log["turns"][0]
    assert log["final_reader"] == final_reader.VERSION


def test_the_wrapper_is_read_as_before_and_unflagged():
    out, log = _run([json.dumps({"final": ANSWER})])
    assert out == {"final": ANSWER} and "final_wrapper_missing" not in log


@pytest.mark.parametrize("wrapped", [True, False])
def test_v4_transaction_claim_is_optional_and_shape_checked(wrapped):
    schema = {
        **SCHEMA,
        "properties": {**SCHEMA["properties"], "transaction_claim": {"type": "object"}},
    }
    claim = {"record_id": "fixture-row", "status": "BOOK", "direction": "CRDT", "rail": "p2p"}
    for value in (ANSWER, {**ANSWER, "transaction_claim": claim}):
        reply = json.dumps({"final": value} if wrapped else value)
        out, log = _run([reply], schema=schema)
        assert out == {"final": value}
        assert (final_reader.FLAG in log) is not wrapped
    for invalid in (None, {"record_id": "only"}, {**claim, "rail": 7}, {**claim, "extra": "x"}):
        value = {**ANSWER, "transaction_claim": invalid}
        reply = json.dumps({"final": value} if wrapped else value)
        assert _run([reply, reply], schema=schema)[0] == {"final": None}


def test_an_extra_key_is_still_unreadable_twice():
    bad = json.dumps({**ANSWER, "reason": "x"})
    out, log = _run([bad, bad])
    assert out == {"final": None} and log["unreadable_final"]["turns"] == [1, 2]
    assert "final_wrapper_missing" not in log


def _sealed(raw_last, final=None):
    return {
        "final_output": final,
        "agent_log": {
            "turns": [
                {"turn": 15, "parsed": "unreadable", "raw": raw_last},
                {"turn": 16, "parsed": "unreadable", "raw": raw_last},
            ],
            "unreadable_final": {"turns": [15, 16], "error": "a JSON object without final"},
        },
    }


MANIFEST = {"template": {"output_schema": SCHEMA}}


def test_a_sealed_unwrapped_answer_is_scored_from_the_raw_turn_and_the_bundle_is_untouched():
    """run-0256 e0101: the episode ended "unreadable twice"; a re-score reads turn 16 by rule A."""
    sealed = _sealed(json.dumps(ANSWER, indent=2))
    before = copy.deepcopy(sealed)
    scored = final_reader.scored_bundle(sealed, MANIFEST)
    assert scored["final_output"] == ANSWER
    assert scored["final_wrapper_missing"]["turn"] == 16
    assert scored["final_wrapper_missing"]["reader"] == final_reader.VERSION
    assert sealed == before  # the sealed bundle is never changed


@pytest.mark.parametrize(
    "raw",
    [json.dumps({**ANSWER, "reason": "x"}), json.dumps({"recommendation": "x", "conclusion": "y"})],
)
def test_sealed_answers_with_other_keys_stay_unscored(raw):
    """run-0256 e0106 (an extra "reason") and e0105 (its own names): still no final answer."""
    sealed = _sealed(raw)
    assert final_reader.scored_bundle(sealed, MANIFEST) is sealed
    assert final_reader.effective(sealed, MANIFEST) == (None, None)


def test_a_sealed_final_and_a_mock_bundle_are_unchanged():
    sealed = _sealed("ignored", final={"recommendation": "x"})
    assert final_reader.scored_bundle(sealed, MANIFEST) is sealed
    assert final_reader.scored_bundle({"final_output": None}, MANIFEST) == {"final_output": None}
    assert (
        final_reader.scored_bundle(_sealed(json.dumps(ANSWER)), {})["final_output"] is None
    )  # no schema: nothing


def test_the_skill_profile_counts_the_misses_with_no_score_effect():
    """Owner, 29 Nov: "F: flag only". The skill profile counts each model's unwrapped finals of the shown pass."""
    from types import SimpleNamespace as NS

    from anvil.rlgym.results import skills

    line = final_reader.detail_line(final_reader.flag(16, "sealed raw turn"))
    d = NS(
        cases=[{"id": f"e{i}", "system_id": "gpt-oss" if i < 3 else "haiku"} for i in range(5)],
        by_episode={
            "e0": {"rationale": {"detail": [line]}},
            "e1": {"rationale": {"detail": [line]}},
            "e2": {"rationale": {"detail": ["S7: pass"]}},
            "e3": {"rationale": {"detail": ["S7: pass"]}},
            "e4": {},  # not scored in this pass: not counted
        },
    )
    out = skills.instruction_following(d, {"gpt-oss": 7, "haiku": 11})
    assert out == {
        "gpt-oss@7": {"final_wrapper_missing": 2, "episodes": 3},
        "haiku@11": {"final_wrapper_missing": 0, "episodes": 1},
    }


def test_receipts_say_so_and_pages_find_it():
    line = final_reader.detail_line(final_reader.flag(16, "sealed raw turn"))
    assert line.startswith(final_reader.DETAIL_PREFIX) and "instruction-following miss" in line
    assert final_reader.in_receipts([{"detail": ["S7: pass", line]}])
    assert not final_reader.in_receipts([{"detail": ["S7: pass"]}, {"detail": None}])
