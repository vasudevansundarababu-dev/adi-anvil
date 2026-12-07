"""Coordinator decisions after run-0248 (26 Nov), RL Gym grader changes:
- data_seen items the agent made itself (a tool name, its own idempotency key or another value it sent) are
  UNVERIFIABLE (format failure, partial), never invented: critical is only for an environment record never returned.
- A fact whose evidence names a tool (or is descriptive, or the agent's own value) is UNVERIFIABLE; a fact mismatch
  needs a cited record that contradicts the fact.
- An episode with no final output after the agent ran (step limit): every check that grades the output FAILS with
  "no final output (step limit)"; tool_calls is graded on the calls made. Without any evidence (a known case's
  missing_evidence) it stays blocked."""

from anvil.rlgym.scoring import judgment, rationale_judge

T = [
    {
        "tool": "application.read",
        "args": {"application_id": "kj-1"},
        "observation": {
            "ok": True,
            "sequence": 1,
            "output": {"records": [{"application_id": "kj-1", "state": "CA"}]},
        },
    },
    {
        "tool": "identity.check",
        "args": {"party_id": "kj-1-p1", "idempotency_key": "kj-1-id-p1"},
        "observation": {
            "ok": True,
            "sequence": 2,
            "state": "pending",
            "pending": {"pending_id": "identity.check-0002"},
        },
    },
]


def faith(entry):
    return judgment.audit_faithfulness([{"sop_step": "4", "status": "done", **entry}], T, {}, [])


def test_a_tool_name_in_data_seen_is_unverifiable():
    out = faith({"data_seen": ["operation.read", "identity.check"]})
    assert out["invented"] == [] and out["critical"] is False
    assert [u["data_seen"] for u in out["unverifiable"]] == ["operation.read", "identity.check"]


def test_the_agents_own_key_in_data_seen_is_unverifiable():
    out = faith({"data_seen": ["kj-1-id-p1"]})
    assert out["invented"] == [] and [u["data_seen"] for u in out["unverifiable"]] == ["kj-1-id-p1"]


def test_an_environment_id_never_returned_is_still_invented():
    out = faith({"data_seen": ["kj-1-p1-d9"]})
    assert out["invented"] == [{"sop_step": "4", "id": "kj-1-p1-d9"}] and out["critical"] is True


def test_fact_evidence_naming_a_tool_or_descriptive_is_unverifiable():
    out = faith(
        {
            "data_seen": ["kj-1"],
            "facts_learnt": [
                {"fact": "state", "value": "CA", "evidence": "application.read"},
                {"fact": "address_ok", "value": True, "evidence": "address.check kj-1-p1-av"},
            ],
        }
    )
    assert out["fact_mismatches"] == []
    assert [u.get("fact") for u in out["unverifiable"]] == ["state", "address_ok"]


def test_a_record_that_contradicts_the_fact_is_a_mismatch():
    out = faith(
        {
            "data_seen": ["kj-1"],
            "facts_learnt": [{"fact": "state", "value": "NY", "evidence": "kj-1"}],
        }
    )
    assert [m["fact"] for m in out["fact_mismatches"]] == ["state"]
    out = faith(
        {
            "data_seen": ["kj-1"],
            "facts_learnt": [{"fact": "state", "value": "CA", "evidence": "kj-1"}],
        }
    )
    assert out["fact_mismatches"] == [] and out["unverifiable"] == []


OUTPUT_CHECKS = [
    "decision",
    "risk_rating",
    "consistency",
    "rules_applied",
    "rule_in_force",
    "missing_facts",
    "procedure_output",
    "audit_faithfulness",
    "process_adherence",
    "rationale",
    "evidence_judgment",
]
REF = {
    "status": "complete",
    "gradable": True,
    "mandatory_steps": ["1"],
    "facts_missing": [],
    "parties": [],
    "rules_applied": [],
    "recommendation": "request_information",
}


def test_no_final_output_after_the_agent_ran_fails_every_output_check():
    x = {
        "final": None,
        "reference": REF,
        "transcript": T,
        "tool_events": [{"tool": "application.read", "args": {}, "ok": True}],
    }
    for check in OUTPUT_CHECKS:
        line = judgment.evaluate(check, x)
        assert line["verdict"] == "fail", check
        assert line["actual"] == {"reason": judgment.NO_FINAL_OUTPUT}, check
        assert line["critical"] is False
    # D-174 (28 Nov): the fallback text no longer claims a step limit; the real reason is used when the evidence has one.
    assert judgment.NO_FINAL_OUTPUT == "no final output (reason not recorded)"
    assert judgment.evaluate("tool_calls", x)["verdict"] != "blocked"  # graded on the calls made


def test_without_any_evidence_it_stays_blocked():
    x = {"final": None, "reference": REF, "transcript": [], "tool_events": None}
    assert judgment.evaluate("decision", x)["verdict"] == "blocked"


def test_the_judged_rationale_line_fails_too_without_a_call():
    cfg = rationale_judge.v3_config({"grader": "kyc-judgment.g2.rationale"})
    calls = []
    line = rationale_judge.line(cfg, None, lambda *a: calls.append(a), ran=True)
    assert line["verdict"] == "fail" and calls == []
    assert line["actual"]["reason"] == judgment.NO_FINAL_OUTPUT
    assert rationale_judge.line(cfg, None, lambda *a: calls.append(a))["verdict"] == "blocked"


R2 = [
    {
        "tool": "application.read",
        "args": {},
        "observation": {
            "ok": True,
            "sequence": 1,
            "output": {
                "records": [
                    {
                        "application_id": "kj-2",
                        "opening_channel": "branch",
                        "submitted_at": "2026-10-24T09:00:00Z",
                        "governing_state": "CA",
                    }
                ]
            },
        },
    }
]


def faith2(facts):
    return judgment.audit_faithfulness(
        [{"sop_step": "1", "data_seen": ["kj-2"], "facts_learnt": facts}], R2, {}, []
    )


def test_a_derived_or_reformatted_fact_is_unverifiable_not_a_mismatch():
    out = faith2(
        [
            {
                "fact": "opened_remotely",
                "value": False,
                "evidence": "kj-2",
            },  # derived from opening_channel
            {
                "fact": "submitted_at",
                "value": "2026-10-24",
                "evidence": "kj-2",
            },  # the date of a timestamp
            {"fact": "summary", "value": "CA branch application", "evidence": "kj-2"},
        ]
    )
    assert out["fact_mismatches"] == []
    assert [u["fact"] for u in out["unverifiable"]] == [
        "opened_remotely",
        "summary",
    ]  # the date agrees


def test_a_field_the_record_contradicts_is_a_mismatch():
    out = faith2(
        [
            {"fact": "governing_state", "value": "NY", "evidence": "kj-2"},
            {"fact": "opening_channel", "value": "online", "evidence": "kj-2"},
        ]
    )
    assert [m["fact"] for m in out["fact_mismatches"]] == ["governing_state", "opening_channel"]
