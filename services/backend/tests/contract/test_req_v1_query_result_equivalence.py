import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring.kinds import KINDS, grade, problems


@pytest.fixture
def replay_control():
    rows = [
        {"id": "one", "value": "first"},
        {"id": "one", "value": "first"},
        {"id": "two", "value": "second"},
    ]
    snapshot = {"table": "records", "columns": ["id", "value"], "rows": rows}
    doc = {
        "snapshot": snapshot,
        "snapshot_sha256": jcs_sha256(snapshot),
        "query": "SELECT * FROM records",
    }
    config = {
        "kind": "query_result_equivalence",
        "config": {
            "key_columns": ["id"],
            "from_key": "expected.list.value",
            "field": "checks.list.value",
        },
    }
    key = {"expected": {"list": {"value": rows}}}
    return config, key, {"query_replays": {"expected.list.value": doc}}


def run(control, rows):
    config, key, context = control
    evidence = {"final": {"checks": {"list": {"value": rows}}}}
    return grade(config, evidence, key, context=context)


def test_req_v1_query_equivalence_preserves_multiplicity_and_ignores_order(replay_control):
    config, key, _ = replay_control
    assert config["kind"] in KINDS and not problems(config)
    rows = key["expected"]["list"]["value"]
    assert run(replay_control, rows[::-1])["verdict"] == "pass"
    changed = run(
        replay_control, [{"id": "one", "value": "wrong"}, {"id": "three", "value": "extra"}]
    )
    assert changed["verdict"] == "fail"
    assert changed["actual"] == {"missing": 2, "extra": 1, "differing": 1}


@pytest.mark.parametrize(
    "query",
    [
        "DELETE FROM records",
        "SELECT random() FROM records",
        "SELECT CURRENT_TIMESTAMP FROM records",
    ],
)
def test_req_v1_query_replay_refuses_writes_and_unstable_values(replay_control, query):
    replay_control[2]["query_replays"]["expected.list.value"]["query"] = query
    assert run(replay_control, [])["verdict"] == "blocked"


def test_req_v1_replay_snapshot_and_case_truth_are_both_verified(replay_control):
    _, key, context = replay_control
    replay = context["query_replays"]["expected.list.value"]
    replay["snapshot"]["rows"] = [{"id": "different", "value": "value"}]
    assert run(replay_control, [])["verdict"] == "blocked"
    replay["snapshot_sha256"] = jcs_sha256(replay["snapshot"])
    assert run(replay_control, key["expected"]["list"]["value"])["verdict"] == "blocked"
