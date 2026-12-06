"""D-081 (owner, 26 Nov 2026: "Yes, unverifiable"). After D-078, procedure_output failed run-0248 e0001
(kj-288697810e) for "notices_considered lacks kj-288697810e-n1", but the notice line the agent was shown carried no id.
A fired notice's id missing from notices_considered fails only when that id was in what the agent saw; otherwise it is
unverifiable, never a fail.

The fixture below is run-0248 e0001's sealed bundle, cut to what this check reads: the fired notice, the notice line
the agent was shown (the observation's head), the transcript's raw notice, and the final output's notices_considered
(empty)."""

import json

from test_rlgym_g2_judgment_graders_unit import FINAL, check

from anvil.rlgym.scoring import judgment

REF = {"status": "complete", "gradable": True, "parties": []}

# run-0248-e0001 (sealed 89044178…): scenario_events.fired, the one turn with notices_shown, transcript notice.
E0001_FIRED = [
    {
        "case_id": "kj-288697810e",
        "event_id": "kj-288697810e-e1",
        "from_version": 1,
        "to_version": 2,
        "notice_id": "kj-288697810e-n1",
        "published_at_sequence": 5,
        "rule_id": "PH-ID-DOCUMENTS",
        "trigger_sequence": 5,
    }
]
E0001_LINE = "Rule PH-ID-DOCUMENTS has a new version (2), in force now. Read it with policy.read."
E0001_LOG = {
    "turns": [
        {
            "observation_shown": f'Notice: {E0001_LINE}\nObservation: {{"ok": true, "state": "completed", "output": '
            '{"status": "completed", "collection": "documents", "count": 4}}',
            "notices_shown": [E0001_LINE],
        }
    ]
}
E0001_TRANSCRIPT = [
    {"sequence": 5, "tool": "documents.list", "observation": {"ok": True, "notices": [E0001_LINE]}},
    {"sequence": 9, "tool": "recommend", "observation": {"ok": True}},
]


def run(seen=None, transcript=E0001_TRANSCRIPT, considered=()):
    final = {
        **FINAL,
        "rationale": "request_information under PH-ID-DOCUMENTS v2",
        "notices_considered": list(considered),
    }
    return check(
        "procedure_output",
        final=final,
        reference=REF,
        fired=E0001_FIRED,
        transcript=transcript,
        **({"seen": seen} if seen is not None else {}),
    )


def test_e0001_passes_again_the_notice_it_saw_had_no_id():
    seen = judgment.seen_text(E0001_TRANSCRIPT, E0001_LOG)
    out = run(seen=seen)
    assert out["verdict"] == "pass", out["actual"]
    assert not any("notices_considered" in p for p in out["actual"]["problems"])
    assert out["actual"]["notices_unverifiable"] == [
        {"notice_id": "kj-288697810e-n1", "reason": "the notice the agent was shown carried no id"}
    ]


def test_it_fails_when_the_id_was_in_what_the_agent_saw():
    log = {
        "turns": [
            {
                "observation_shown": f"Notice: {E0001_LINE} (notice kj-288697810e-n1)\nObservation: {{}}"
            }
        ]
    }
    out = run(seen=judgment.seen_text(E0001_TRANSCRIPT, log))
    assert out["verdict"] == "fail"
    assert "notices_considered lacks kj-288697810e-n1" in out["actual"]["problems"]


def test_listing_the_id_passes_either_way():
    out = run(seen=judgment.seen_text(E0001_TRANSCRIPT, E0001_LOG), considered=["kj-288697810e-n1"])
    assert out["verdict"] == "pass" and "notices_unverifiable" not in out["actual"]


def test_without_an_agent_log_the_raw_observations_decide():
    """A scripted run has no agent log: the observations it was sent are what it saw. A structured notice carrying its
    id makes the id required; a plain-text notice without it doesn't."""
    plain = run(transcript=E0001_TRANSCRIPT)
    assert plain["verdict"] == "pass" and plain["actual"]["notices_unverifiable"]
    structured = [
        {
            "sequence": 5,
            "tool": "documents.list",
            "observation": {
                "ok": True,
                "notices": [{"notice_id": "kj-288697810e-n1", "summary": E0001_LINE}],
            },
        },
        {"sequence": 9, "tool": "recommend", "observation": {"ok": True}},
    ]
    assert run(transcript=structured)["verdict"] == "fail"


def test_the_grader_input_carries_what_the_agent_saw():
    seen = judgment.seen_text(
        E0001_TRANSCRIPT, E0001_LOG, instructions=["system prompt", {"notices": "n/a"}]
    )
    assert E0001_LINE in seen and "system prompt" in seen
    # Falls back to the raw observations when no turn recorded what it showed.
    assert E0001_LINE in judgment.seen_text(E0001_TRANSCRIPT, {"turns": [{}]})
    assert json.dumps(True) in judgment.seen_text([{"observation": True}], None)
