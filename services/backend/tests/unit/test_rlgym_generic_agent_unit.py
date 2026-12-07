"""E2E rehearsal (30 Nov): the generic controlled stand-in works on any environment's offered operations and answers in
the template's output fields with placeholders. It never sees a reference and never decides from the data."""

from anvil.rlgym.systems import mock_provider as mp

OPS = [
    {
        "operation_id": "application.read",
        "effect": "read",
        "input_schema": {"properties": {"application_id": {"type": "string"}}},
    },
    {"operation_id": "policy.read", "effect": "read", "input_schema": {"properties": {}}},
    {"operation_id": "decision.write", "effect": "write", "input_schema": {"properties": {}}},
]
SCHEMA = {
    "type": "object",
    "required": ["decision", "reasons", "amount_ok", "details"],
    "properties": {
        "decision": {"type": "string", "enum": ["approve", "refer", "decline"]},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "amount_ok": {"type": "boolean"},
        "details": {
            "type": "object",
            "properties": {"score": {"type": ["integer", "null"]}, "kind": {"const": "loan"}},
        },
        "optional": {"type": "string"},
    },
}


def run(policy):
    actions, obs = [], None
    while True:
        a = policy.send(obs) if actions else next(policy)
        actions.append(a)
        if "final" in a:
            return actions
        obs = {"ok": True, "output": {"records": []}}


def test_reads_each_offered_read_operation_once_then_answers_in_the_output_fields():
    actions = run(
        mp.agent(
            mp.GENERIC, "task", "k", application_id="app-1", operations=OPS, output_schema=SCHEMA
        )
    )
    assert [a.get("tool") for a in actions[:-1]] == ["application.read", "policy.read"]
    assert actions[0]["args"] == {"application_id": "app-1"} and actions[1]["args"] == {}
    assert actions[-1]["final"] == {
        "decision": "approve",
        "reasons": [],
        "amount_ok": False,
        "details": {"score": 0, "kind": "loan"},
    }


def test_never_writes_and_is_deterministic_and_bounded():
    many = [{"operation_id": f"r{i}.read", "effect": "read"} for i in range(20)] + OPS
    a = run(mp.agent(mp.GENERIC, "task", "k1", operations=many, output_schema=SCHEMA))
    b = run(mp.agent(mp.GENERIC, "task", "k2", operations=many, output_schema=SCHEMA))
    assert a == b and len(a) == mp.GENERIC_MAX_READS + 1
    assert all(x.get("tool") != "decision.write" for x in a)


def test_without_operations_or_schema_it_still_ends_and_is_a_known_profile():
    actions = run(mp.agent(mp.GENERIC, "task", "k"))
    assert actions == [{"final": {"note": "no output schema offered"}}]
    assert mp.GENERIC in mp.PROFILES
