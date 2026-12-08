from copy import deepcopy

import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import ordinary_query_replays, query_result_equivalence

_CHECK = "overlap"
_CASE = "case-1"
_FIELD = "history.overlap"


def _scope(rows):
    truth = {"case_id": _CASE, "expected": [{"check_id": _CHECK, "applies": True, "value": rows}]}
    selector = {
        "operation_id": "read.history",
        "primary_key": "case_id",
        "record_id": _CASE,
        "column": "overlap",
        "field": _FIELD,
    }
    config = {
        "key_columns": ["id"],
        "field": "checks.overlap.value",
        "from_key": "expected.overlap.value",
    }
    snapshot = {
        "collections": {
            "history": [
                {"case_id": "other-case", "overlap": [{"id": "foreign"}]},
                {"case_id": _CASE, "overlap": rows},
            ],
        },
    }
    env = {
        "environment_version_id": "ordinary@1",
        "dataset_sha256": jcs_sha256(snapshot),
        "by_type": {
            "transaction-review": {
                f"read:{_FIELD}": {
                    "operation_id": "read.history",
                    "effect_class": "READ",
                    "arguments_by_case": {_CASE: {"id": _CASE}},
                    "result_fields": {
                        _FIELD: {
                            "collection": "history",
                            "column": "overlap",
                            "primary_key": "case_id",
                            "value_type": "json",
                        },
                    },
                }
            }
        },
    }
    receipt = {
        "kind": "native_record_array",
        "selector": selector,
        "environment_version_id": env["environment_version_id"],
        "dataset_snapshot_sha256": env["dataset_sha256"],
        "key_columns": config["key_columns"],
        "output_path": config["field"],
        "truth_path": config["from_key"],
        "relation": {"collection": "history", "columns": ["case_id", "overlap"]},
    }
    receipt["receipt_sha256"] = jcs_sha256(receipt)
    inputs = {"row_type": "transaction-review", "query_replays": {_CHECK: receipt}}
    envelope = {
        "evaluator_configs": [
            {"check_id": _CHECK, "kind": "query_result_equivalence", "config": config}
        ]
    }
    return inputs, env, envelope, truth, snapshot, config


@pytest.mark.parametrize("observed", [[], [{"id": "one", "status": "open"}]])
def test_req_rp2_a175_native_array_replays_from_exact_same_case(observed):
    inputs, env, envelope, truth, snapshot, config = _scope(observed)
    replays, invalid = ordinary_query_replays.prepare(
        inputs, env, envelope, truth, lambda _: snapshot
    )
    assert not invalid
    replay = replays[config["from_key"]]
    assert bool(query_result_equivalence.verified_reference(config, replay, observed)) == bool(
        observed
    )
    evidence = {"final": {"checks": {"overlap": {"value": observed}}}}
    assert (
        query_result_equivalence.grade(
            config,
            evidence,
            {"expected": {"overlap": {"value": observed}}},
            {"query_replays": replays},
        )["verdict"]
        == "pass"
    )


@pytest.mark.parametrize(
    "tamper",
    [
        "wrong_record",
        "wrong_operation",
        "wrong_bound_operation",
        "duplicate_case",
        "missing_case",
        "null_records",
        "unverified_snapshot",
        "changed_truth",
    ],
)
def test_req_rp2_a175_native_array_refuses_unverified_absence_and_foreign_read(tamper):
    inputs, env, envelope, truth, snapshot, _ = deepcopy(_scope([]))
    receipt = inputs["query_replays"][_CHECK]
    if tamper == "wrong_record":
        receipt["selector"]["record_id"] = "other-case"
    elif tamper == "wrong_operation":
        receipt["selector"]["operation_id"] = "read.foreign"
    elif tamper == "wrong_bound_operation":
        env["by_type"]["transaction-review"][f"read:{_FIELD}"]["arguments_by_case"][_CASE]["id"] = (
            "other-case"
        )
    elif tamper == "duplicate_case":
        snapshot["collections"]["history"].append({"case_id": _CASE, "overlap": []})
    elif tamper == "missing_case":
        snapshot["collections"]["history"].pop()
    elif tamper == "null_records":
        snapshot["collections"]["history"][1]["overlap"] = None
    elif tamper == "unverified_snapshot":
        snapshot["collections"]["history"][1]["overlap"] = [{"id": "unexpected"}]
    elif tamper == "changed_truth":
        truth["expected"][0]["value"] = [{"id": "injected"}]
    if tamper != "unverified_snapshot":
        env["dataset_sha256"] = receipt["dataset_snapshot_sha256"] = jcs_sha256(snapshot)
    receipt.pop("receipt_sha256")
    receipt["receipt_sha256"] = jcs_sha256(receipt)
    replays, invalid = ordinary_query_replays.prepare(
        inputs, env, envelope, truth, lambda _: snapshot
    )
    assert not replays
    assert len(invalid) == 1 and invalid[0]["check_id"] == _CHECK
