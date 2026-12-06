"""D-074 (RL Gym grader defect): evidence_faithfulness counted only ids inside output.records as returned, so ids an
operation returned elsewhere (operation.read's output.record, a write's output.id, a pending check's pending_id) were
marked invented (critical). run-0248: every flagged id was in the sealed transcript."""

from anvil.rlgym.scoring import judgment


def obs(**o):
    return {"ok": True, "sequence": 1, **o}


TRANSCRIPT = [
    {
        "tool": "identity.check",
        "observation": obs(
            state="pending",
            output=None,
            pending={"pending_id": "identity.check-0009", "calls_remaining": 1},
        ),
    },
    {
        "tool": "operation.read",
        "observation": obs(
            state="completed",
            output={
                "status": "completed",
                "record": {
                    "id": "identity.check-0009",
                    "operation_id": "identity.check",
                    "result": {"verification_id": "kj-1-p1-d1-iv", "party_id": "kj-1-p1"},
                },
            },
        ),
    },
    {
        "tool": "finding.write",
        "observation": obs(
            state="completed", output={"status": "completed", "id": "finding.write-0021"}
        ),
    },
    {
        "tool": "application.read",
        "observation": obs(state="completed", output={"records": [{"application_id": "kj-1"}]}),
    },
]


def faith(items):
    return judgment.audit_faithfulness(
        [{"sop_step": "4", "status": "done", "data_seen": items}], TRANSCRIPT, {}, []
    )


def test_ids_returned_outside_records_are_seen():
    out = faith(["identity.check-0009", "kj-1-p1-d1-iv", "finding.write-0021", "kj-1-p1", "kj-1"])
    assert out["invented"] == [] and out["critical"] is False


def test_an_id_never_returned_is_still_invented():
    out = faith(["kj-1-p1-d9-iv"])
    assert out["invented"] == [{"sop_step": "4", "id": "kj-1-p1-d9-iv"}] and out["critical"] is True


def test_a_refused_call_still_returns_nothing():
    t = TRANSCRIPT + [
        {
            "tool": "operation.read",
            "observation": {"ok": False, "error": "x", "output": {"record": {"id": "zz-1"}}},
        }
    ]
    out = judgment.audit_faithfulness([{"sop_step": "4", "data_seen": ["zz-1"]}], t, {}, [])
    assert out["invented"] == [{"sop_step": "4", "id": "zz-1"}]
