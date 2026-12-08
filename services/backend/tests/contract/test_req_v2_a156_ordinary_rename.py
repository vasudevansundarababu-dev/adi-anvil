"""The actor projection is reversible at the trusted harness boundary only."""

from copy import deepcopy

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import ordinary_rename


@pytest.fixture
def renamed():
    aliases = {
        "collections": {"payment": "entity_one", "case": "entity_two"},
        "fields": {
            "payment": {"status": "p_state", "amount": "p_sum"},
            "case": {"status": "c_state", "identifier": "c_ref"},
        },
        "tools": {"read:payment.amount": "agent_tool", "route:request": "agent_route"},
        "operations": {"native.read-payment": "native_alias", "case.route": "route_alias"},
        "clauses": {"RULE-ONE": "policy_blue"},
    }
    spec = {
        "schema": {
            "collections": [
                {"name": name, "fields": [{"name": field} for field in fields]}
                for name, fields in aliases["fields"].items()
            ]
        },
        "operations": [
            {"operation_id": "native.read-payment", "collections": ["payment"]},
            {"operation_id": "case.route", "collections": ["case"]},
        ],
    }
    rows = {
        "payment": [{"status": "ready", "amount": 10}],
        "case": [{"identifier": "RENAMED-CASE"}],
    }
    declared = {
        "schema_version": "studio.ordinary-rename.v1",
        "case_id": "RENAMED-CASE",
        "seed_id": "a" * 64,
        "actor_collections_sha256": jcs_sha256(rows),
        "environment_spec_sha256": jcs_sha256(spec),
        "source": {
            "source_dataset_version_id": "dataset-12",
            "source_snapshot_sha256": "b" * 64,
            "source_coverage_sha256": "c" * 64,
            "source_case_id": "DATA-CASE",
            "source_actor_collections_sha256": "d" * 64,
            "split": "eval",
            "seed_id": "e" * 64,
        },
        "aliases": aliases,
    }
    sealed = {**declared, "sha256": jcs_sha256(declared)}
    mapping = {
        "read:payment.amount": {"operation_id": "native.read-payment"},
        "route:request": {"operation_id": "case.route"},
    }
    return sealed, spec, rows, mapping


def projection(renamed):
    sealed, spec, rows, mapping = renamed
    return ordinary_rename.resolve(
        sealed,
        case_id="RENAMED-CASE",
        seed_id="a" * 64,
        spec=spec,
        actor_collections=rows,
        mapping=mapping,
    )


def test_req_v2_a156_render_typed_fields_and_tools_with_canonical_inverse(renamed):
    view = projection(renamed)
    assert view.public_text("Read payment.amount using read:payment.amount under RULE-ONE.") == (
        "Read entity_one.p_sum using agent_tool under policy_blue."
    )
    assert view.public_operations(
        [
            {
                "operation_id": "read:payment.amount",
                "input_schema": {
                    "type": "object",
                    "properties": {"amount": {"type": "number"}},
                    "required": ["amount"],
                },
            }
        ]
    ) == [
        {
            "operation_id": "agent_tool",
            "input_schema": {
                "type": "object",
                "properties": {"p_sum": {"type": "number"}},
                "required": ["p_sum"],
            },
        }
    ]
    reply = {
        "ok": True,
        "output": {
            "status": "completed",
            "records": [{"status": "ready", "amount": 12}],
            "cites": ["RULE-ONE", "payment.amount"],
        },
    }
    assert view.public_observation("read:payment.amount", reply) == {
        "ok": True,
        "output": {
            "status": "completed",
            "records": [{"p_state": "ready", "p_sum": 12}],
            "cites": ["policy_blue", "entity_one.p_sum"],
        },
    }
    assert (
        view.canonical_observation(
            "read:payment.amount", view.public_observation("read:payment.amount", reply)
        )
        == reply
    )
    assert view.canonical_action({"tool": "agent_tool", "args": {"p_sum": 12}}) == {
        "tool": "read:payment.amount",
        "args": {"amount": 12},
    }


def test_req_v2_a156_harness_verbs_stay_stable_while_plan_and_check_restore_exact_refs(renamed):
    view = projection(renamed)
    assert view.canonical_action(
        {
            "tool": "submit_plan",
            "args": {
                "steps": [
                    {
                        "action": "agent_tool",
                        "means": {"tool_id": "native_alias"},
                        "depends_on": [],
                    }
                ]
            },
        }
    ) == {
        "tool": "submit_plan",
        "args": {
            "steps": [
                {
                    "action": "read:payment.amount",
                    "means": {"tool_id": "native.read-payment"},
                    "depends_on": [],
                }
            ]
        },
    }
    assert view.canonical_action(
        {
            "tool": "submit_check",
            "args": {
                "facts_used": ["entity_one.p_sum"],
                "clauses": ["policy_blue"],
                "value": 47,
            },
        }
    ) == {
        "tool": "submit_check",
        "args": {"facts_used": ["payment.amount"], "clauses": ["RULE-ONE"], "value": 47},
    }
    with pytest.raises(GymError):
        view.canonical_action({"tool": "read:payment.amount", "args": {}})
    with pytest.raises(GymError):
        view.canonical_action({"tool": "agent_tool", "args": {"c_state": "unknown"}})


@pytest.mark.parametrize(
    "changed",
    ["digest", "case", "map_collision", "real_tool", "changed_spec", "changed_rows", "self_source"],
)
def test_req_v2_a156_invalid_rename_never_becomes_an_actor_projection(renamed, changed):
    sealed, spec, rows, mapping = deepcopy(renamed)
    if changed == "digest":
        sealed["sha256"] = "0" * 64
    if changed == "case":
        sealed["case_id"] = "another-case"
    if changed == "map_collision":
        sealed["aliases"]["tools"]["route:request"] = "agent_tool"
    if changed == "real_tool":
        sealed["aliases"]["tools"]["route:request"] = "read:payment.amount"
    if changed == "changed_spec":
        spec["operations"][0]["operation_id"] = "another.read"
    if changed == "changed_rows":
        rows["payment"][0]["amount"] = 1
    if changed == "self_source":
        sealed["source"]["source_case_id"] = "RENAMED-CASE"
    if changed != "digest":
        sealed["sha256"] = jcs_sha256(
            {key: value for key, value in sealed.items() if key != "sha256"}
        )
    with pytest.raises(GymError):
        projection((sealed, spec, rows, mapping))


def test_req_v2_a156_actor_sends_only_aliases_while_native_and_grade_receive_exact_canonical_refs(
    renamed,
):
    import json
    from collections import deque
    from types import SimpleNamespace

    from anvil.rlgym.live.agent import live_agent

    replies = deque(
        [
            {"tool": "agent_tool", "args": {"p_sum": 13}},
            {"final": {"decision": "complete", "clauses": ["policy_blue"]}},
        ]
    )
    messages_seen = []

    def provider(messages):
        body = json.dumps(messages)
        for canonical in (
            "native.read-payment",
            "read:payment.amount",
            "payment.amount",
            "RULE-ONE",
        ):
            assert canonical not in body
        messages_seen.append(body)
        return SimpleNamespace(text=json.dumps(replies.popleft()))

    policy = live_agent(
        provider,
        "Use read:payment.amount to compare payment.amount under RULE-ONE.",
        [
            {
                "operation_id": "read:payment.amount",
                "input_schema": {
                    "type": "object",
                    "properties": {"amount": {"type": "number"}},
                    "required": ["amount"],
                },
            }
        ],
        max_tool_calls=3,
        output_schema={"properties": {"decision": {}, "clauses": {}}},
        presentation=projection(renamed),
    )
    assert next(policy) == {"tool": "read:payment.amount", "args": {"amount": 13}}
    result = policy.send({"ok": True, "output": {"record": {"amount": 13}, "cites": ["RULE-ONE"]}})
    assert result == {"final": {"decision": "complete", "clauses": ["RULE-ONE"]}}
    assert "p_sum" in messages_seen[1] and "policy_blue" in messages_seen[1]


@pytest.mark.parametrize(
    "changed",
    [
        None,
        "foreign_case",
        "foreign_seed",
        "foreign_rows",
        "composite_snapshot",
        "invalid_component",
        "wrong_split",
        "missing_physical_tool",
        "missing_physical_operation",
    ],
)
def test_req_v2_a156_studio_composite_rename_keeps_its_verified_eval_case(renamed, changed):
    sealed, spec, rows, mapping = deepcopy(renamed)
    composite_sha = "f" * 64
    spec["operations"][0]["tool_id"] = "record.read"
    spec["operations"][1]["tool_id"] = "case.route"
    sealed["environment_spec_sha256"] = jcs_sha256(spec)
    sealed["aliases"]["tools"] = {"record.read": "physical_reader", "case.route": "physical_router"}
    if changed == "missing_physical_tool":
        del sealed["aliases"]["tools"]["record.read"]
    if changed == "missing_physical_operation":
        del sealed["aliases"]["operations"]["native.read-payment"]
    mapping["read:payment.status"] = mapping["read:payment.amount"]
    source = {
        **sealed["source"],
        "source_dataset_version_id": "23015b57-417a-4555-86e6-94f728fcab2e",
        "source_case_id": sealed["case_id"],
        "source_actor_collections_sha256": sealed["actor_collections_sha256"],
        "seed_id": sealed["seed_id"],
    }
    if changed == "foreign_case":
        source["source_case_id"] = "another-eval-case"
    if changed == "foreign_seed":
        source["seed_id"] = "2" * 64
    if changed == "foreign_rows":
        source["source_actor_collections_sha256"] = "1" * 64
    if changed == "composite_snapshot":
        source["source_snapshot_sha256"] = composite_sha
    if changed == "invalid_component":
        source["source_dataset_version_id"] = "unverified-eval-component"
    if changed == "wrong_split":
        source["split"] = "held_out"
    sealed["source"] = source
    sealed["sha256"] = jcs_sha256({key: value for key, value in sealed.items() if key != "sha256"})
    case = {
        "case_id": sealed["case_id"],
        "variant": "renamed",
        "split": "eval",
        "seed_id": sealed["seed_id"],
        "application_type": "case-type",
    }
    artifact = {
        "environment_action_bindings": {
            "dataset_sha256": composite_sha,
            "by_type": {"case-type": mapping},
        },
    }
    prepared = ({"environment_spec": {"body": spec}, "case": {"body": {"collections": rows}}}, {})
    if changed:
        with pytest.raises(GymError):
            ordinary_rename.for_case(sealed, case, prepared, artifact)
    else:
        issued = ordinary_rename.for_case(sealed, case, prepared, artifact)
        assert issued.public_text("payment.amount") == "entity_one.p_sum"
        operations = [
            {"operation_id": action, "input_schema": {"type": "object"}} for action in mapping
        ]
        projected = issued.public_operations(operations)
        assert len({item["operation_id"] for item in projected}) == len(mapping)
        for action, public in zip(mapping, projected, strict=True):
            assert (
                issued.canonical_action({"tool": public["operation_id"], "args": {}})["tool"]
                == action
            )
            assert action not in public["operation_id"]
        assert issued.public_operations(operations) == ordinary_rename.for_case(
            sealed, case, prepared, artifact
        ).public_operations(operations)
        for handle in (
            "physical_reader",
            "native_alias",
            "record.read",
            "native.read-payment",
            "read:payment.amount",
        ):
            with pytest.raises(GymError, match="Use the actor-visible operation"):
                issued.canonical_action({"tool": handle, "args": {}})
