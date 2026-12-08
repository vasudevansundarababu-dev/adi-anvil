from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import mechanical_replay


@pytest.fixture
def configured_case(monkeypatch):
    case_id = "CASE-FIXTURE"
    spec = {"name": "opaque fixture"}
    pins = {
        "environment_version_id": "fixture@1",
        "spec_sha256": jcs_sha256(spec),
        "tool_catalog_sha256": "a" * 64,
        "dataset_sha256": "b" * 64,
        "qualification_sha256": "c" * 64,
        "registry_receipt_sha256": "d" * 64,
        "status": "verified",
        "gaps": [],
        "synthetic_control": False,
        "virtual_action_ids": {"case": []},
        "by_type": {
            "case": {
                "inspect": {
                    "operation_id": "opaque-read",
                    "effect_class": "READ",
                    "arguments": {"case_id": case_id},
                    "result_paths": {"case.amount": "/amount"},
                }
            }
        },
    }
    artifact = {
        "environment_action_bindings": pins,
        "domains": {
            "case": {
                "actions": {
                    "inspect": {
                        "effect_class": "READ",
                        "fields": ["case.amount"],
                        "requires": [],
                        "adds": ["route-read"],
                        "deletes": [],
                    }
                }
            }
        },
    }
    row = {
        "case": {"facts": {"case.amount": 20}},
        "truth": {"valid_plan": {"steps": ["inspect"]}, "expected": [], "decision": "ready"},
        "problem": {"initial_facts": [], "goal_routes": ["read"]},
    }
    case = SimpleNamespace(
        case_id=case_id,
        application_type="case",
        reset_digest="e" * 64,
        planning_problem_digest=jcs_sha256(row["problem"]),
        truth_digest=jcs_sha256(row["truth"]),
    )
    prepared = (
        {
            "environment_spec": {"sha256": pins["spec_sha256"], "body": spec},
            "case": {"sha256": case.reset_digest},
        },
        {"environment_spec": pins["spec_sha256"], "case": case.reset_digest},
    )
    identity = {"episode_id": case_id, "reset_generation": 1}
    step = {"ok": True, "studio_trace_identity": identity, "output": {"amount": 20}}
    session = Mock()
    session.request.side_effect = [
        {
            "ok": True,
            **identity,
            "content": {f"{key}_sha256": val for key, val in prepared[1].items()},
        },
        step,
        {
            "studio_evidence": {"call_log": [{"operation_id": "opaque-read"}]},
            "studio_sealed": {
                "generation": 1,
                "sealed_sha256": "f" * 64,
                "tool_events": 1,
            },
        },
    ]
    monkeypatch.setattr(mechanical_replay.openenv, "OpenEnvSession", Mock(return_value=session))
    return artifact, case, row, prepared, session, step


def test_req_e5_a59_mechanical_case_requires_actual_projected_read_and_sealed_session(
    configured_case,
):
    artifact, case, row, prepared, session, _ = configured_case
    proof = {"_artifact": artifact, "_artifact_sha256": jcs_sha256(artifact)}
    evidence = mechanical_replay._exercise_case(
        "container", {}, proof, case, {"attempt": 2}, row, prepared
    )
    assert evidence["case_id"] == case.case_id
    assert evidence["attempt"] == 2
    assert evidence["tool_count"] == 1
    assert evidence["studio_trace_sha256"] == "f" * 64
    assert session.request.call_args_list[1].args[0] == {
        "op": "call",
        "tool": "opaque-read",
        "args": {"case_id": case.case_id},
    }
    session.close.assert_called_once()


def test_req_e5_a59_mechanical_case_refuses_divergence_and_closes_session(configured_case):
    artifact, case, row, prepared, session, step = configured_case
    step["output"]["amount"] = 25
    proof = {"_artifact": artifact, "_artifact_sha256": jcs_sha256(artifact)}
    with pytest.raises(GymError, match="divergent fact"):
        mechanical_replay._exercise_case(
            "container", {}, proof, case, {"attempt": 1}, row, prepared
        )
    assert session.request.call_count == 2
    session.close.assert_called_once()


def test_req_e5_a59_mechanical_preflight_checks_exact_registry_receipt_before_case_reads(
    monkeypatch, configured_case
):
    from anvil.rlgym.runs import content
    from anvil.rlgym.v3.case_manifest import Case, CaseManifest

    artifact, case, row, prepared, _, _ = configured_case
    pins = artifact["environment_action_bindings"]
    spec = prepared[0]["environment_spec"]["body"]
    release, bundle = "8" * 64, "9" * 64
    case_body = {
        "subject": {"collection": "case", "id_field": "case_id", "id": case.case_id},
        "collections": {"case": [{"case_id": case.case_id}]},
    }
    row["case"].update({"case_id": case.case_id, "type": case.application_type})
    row["truth"].update(
        {
            "case_id": case.case_id,
            "split": "eval",
            "coverage_row_id": "row",
            "seed_id": "seed",
            "template": {"key": "fixture", "version": 1},
            "values_revision": 1,
            "routes": ["read"],
            "planted": [],
        }
    )
    case_document = Case(
        case_id=case.case_id,
        coverage_row_id="row",
        seed_id="seed",
        split="eval",
        variant="original",
        application_type=case.application_type,
        reset_digest=content.content_sha256(case_body, "dataset_case"),
        planning_problem_digest=case.planning_problem_digest,
        truth_digest=jcs_sha256(row["truth"]),
    )
    approval = {"approver_kind": "fixture", "role": "fixture_admin", "actor_id": "fixture"}
    manifest = CaseManifest(
        schema_version="adi.case-manifest.v1",
        release_sha256=release,
        bundle_sha256=bundle,
        canonical_model={"ref": "aml@2", "sha256": "4" * 64, "status": "proposed"},
        dataset={"alias": "fixture", "version": 1, "sha256": "3" * 64},
        coverage_verification_sha256="2" * 64,
        coverage_approval_id="coverage",
        cases=[case_document],
        approval=approval,
    )
    wire_receipt = {"receipt_id": "qr-1", "subject": {"id": pins["environment_version_id"]}}
    pins["registry_receipt_sha256"] = jcs_sha256(wire_receipt)
    env = {
        "id": pins["environment_version_id"],
        "state": "qualified",
        "image_recipe": {"kind": "studio-openenv"},
        "spec_sha256": pins["spec_sha256"],
        "seed_sha256": pins["dataset_sha256"],
    }
    receipt_row = {
        "receipt_id": "qr-1",
        "result": "qualified",
        "mode": "openenv_http",
        "receipt": {**wire_receipt, "_base": "irrelevant private delivery field"},
    }
    c = Mock()
    c.execute.return_value.fetchone.side_effect = [env, receipt_row, env, receipt_row]
    manifest_read = Mock(return_value=(manifest, "2" * 64))
    monkeypatch.setattr(mechanical_replay.case_manifest, "load", manifest_read)
    conformance = Mock(return_value="1" * 64)
    monkeypatch.setattr(mechanical_replay.run_pins, "verified_conformance", conformance)

    def envelope(kind, body):
        return {
            "schema_version": content.ENVELOPE_SCHEMA,
            "content_type": kind,
            "id": f"fixture.{case.case_id}" if kind == "dataset_case" else kind,
            "version": 1,
            "owner_app": "studio",
            "body_schema": content.BODY_SCHEMA.format(
                type=kind, major=max(content.SUPPORTED[kind])
            ),
            "approval": {"state": "approved"},
            "body": body,
            "sha256": content.content_sha256(body, kind),
        }

    exact_case = envelope("dataset_case", case_body)
    reads = Mock(side_effect=[envelope("environment_spec", spec), {**exact_case, "version": 0}])
    identities = Mock(return_value=exact_case)
    monkeypatch.setattr(mechanical_replay.integrations, "content_by_hash", reads)
    monkeypatch.setattr(mechanical_replay.integrations, "content_by_identity", identities)
    monkeypatch.setattr(content, "get", lambda *_: None)
    monkeypatch.setattr(content, "put", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        mechanical_replay.integrations,
        "studio_release_case_artifact",
        Mock(side_effect=[row["truth"], row["problem"]]),
    )
    activation = {
        "bundle_sha256": bundle,
        "envelope": {"template": {"key": "fixture", "version": 1}},
    }
    tables = {
        "coverage_approvals": {"approver": approval},
        "fixture_replay": {"cases": [row]},
        "dry_run": {"ordinary_cases": [{"case_id": case.case_id, "attempts": [{"attempt": 1}]}]},
    }
    authoring = {
        "authoring_project_id": "fixture-project",
        "project_values": {"revision": 1, "sha256": "5" * 64},
        "policy_sha256": "6" * 64,
        "authoring_approval_sha256": "7" * 64,
        "evaluator_registry_sha256": "a" * 64,
    }

    def activate():
        digest = jcs_sha256(artifact)
        activation["envelope"]["pddl_domain"] = {"sha256": digest}
        activation["artifacts"] = {digest: artifact}
        return mechanical_replay.prepare(c, activation, tables, release, authoring)

    verified = activate()
    assert verified["registry_receipt_sha256"] == pins["registry_receipt_sha256"]
    assert verified["conformance_sha256"] == "1" * 64
    assert conformance.call_args.args[2]["fixture_approval_sha256"] == "7" * 64
    assert reads.call_count == 2
    identities.assert_called_once_with("studio", "dataset_case", f"fixture.{case.case_id}", "1")
    receipt_row["receipt"] = {**wire_receipt, "mode": "changed"}
    with pytest.raises(GymError, match="does not match the current qualified Gym OpenEnv receipt"):
        activate()
    assert reads.call_count == 2


@pytest.mark.parametrize("observed", ["read", "unrelated", None])
def test_req_e5_mechanical_route_requires_the_observed_semantic_target(configured_case, observed):
    artifact, case, row, prepared, session, step = configured_case
    action = artifact["domains"]["case"]["actions"]["inspect"]
    action.update(effect_class="CASE_ACTION", target_type="route", target="read")
    operation = artifact["environment_action_bindings"]["by_type"]["case"]["inspect"]
    operation.update(effect_class="CASE_ACTION", result_paths={"case.route": "/record/route"})
    step["output"] = {"record": {"route": observed}}
    proof = {"_artifact": artifact, "_artifact_sha256": jcs_sha256(artifact)}
    if observed == "read":
        assert (
            mechanical_replay._exercise_case(
                "container", {}, proof, case, {"attempt": 1}, row, prepared
            )["tool_count"]
            == 1
        )
    else:
        with pytest.raises(GymError, match="divergent fact"):
            mechanical_replay._exercise_case(
                "container", {}, proof, case, {"attempt": 1}, row, prepared
            )
    session.close.assert_called_once()


def test_req_e5_review_mount_is_grader_only_and_bound_to_released_documents(
    monkeypatch, configured_case
):
    artifact, case, row, prepared, _, _ = configured_case
    actions = artifact["domains"]["case"]["actions"]
    actions["review:reviewer"] = {"effect_class": "HUMAN_REVIEW", "target": "reviewer"}
    row["truth"]["valid_plan"]["steps"].append("review:reviewer")
    truth = row["truth"]
    case.truth_digest = jcs_sha256(truth)
    template_body = {"template": {"key": "fixture", "version": 1}}
    template_sha = jcs_sha256(template_body)
    template = {**template_body["template"], "sha256": template_sha}
    descriptor = {
        "schema_version": "adi.fixture-review-inputs.v1",
        "cases": {
            case.case_id: {
                "case_truth_ref": case.truth_digest,
                "template_ref": template_sha,
                "review_check_id": "reviewer",
            }
        },
        "documents": {case.truth_digest: truth, template_sha: template_body},
    }
    release = "b" * 64
    pull = Mock(return_value=(descriptor, jcs_sha256(descriptor)))
    monkeypatch.setattr(mechanical_replay.integrations, "studio_fixture_review", pull)
    cases = [(case, {}, row, prepared)]
    assert mechanical_replay._review_inputs(release, template, artifact, cases)[0] == descriptor
    pull.assert_called_once_with(release)
    descriptor["cases"][case.case_id]["review_check_id"] = "other"
    with pytest.raises(GymError, match="reviewer inputs differ"):
        mechanical_replay._review_inputs(release, template, artifact, cases)


@pytest.mark.parametrize("review_effect", ["HUMAN_REVIEW", "SET_REVIEW_STATUS"])
def test_req_e5_review_clock_harness_checks_sealed_independent_history(
    configured_case, review_effect
):
    artifact, case, row, prepared, session, _ = configured_case
    types = artifact["domains"]["case"]["actions"]
    types["review:reviewer"] = {
        "target": "reviewer",
        "effect_class": review_effect,
        "requires": ["route-read"],
        "adds": [],
        "deletes": [],
        "fields": [],
    }
    row["truth"]["valid_plan"]["steps"].append("review:reviewer")
    artifact["environment_action_bindings"]["virtual_action_ids"]["case"].append("review:reviewer")
    reset, read, sealed = list(session.request.side_effect)
    wait = {"ok": True, "studio_trace_identity": read["studio_trace_identity"], "sequence": 2}
    sealed["studio_sealed"]["tool_events"] = 2
    sealed["studio_evidence"]["call_log"].append(
        {
            "operation_id": "clock.wait",
            "sequence": 2,
            "arguments_sha256": jcs_sha256({"minutes": 5 + int(case.truth_digest[:4], 16) % 11}),
        }
    )
    history = [
        {"status": "pending_review", "by": "agent"},
        {"status": "approved", "by": "reviewer"},
    ]
    sealed["collections"] = {
        "case_review": [
            {
                "case_id": case.case_id,
                "status": "approved",
                "reviewer_role": "reviewer",
                "history": history,
            }
        ]
    }
    session.request.side_effect = [reset, read, wait, sealed]
    proof = {
        "_artifact": artifact,
        "_artifact_sha256": jcs_sha256(artifact),
        "_review": ({"cases": {case.case_id: {}}}, "b" * 64),
    }
    observed = mechanical_replay._exercise_case(
        "container", {}, proof, case, {"attempt": 1}, row, prepared
    )
    assert observed["review_harness_waits"] == 1
    assert observed["review_harness_clock"] == [
        {
            "origin": "fixture_clock",
            "minutes": 5 + int(case.truth_digest[:4], 16) % 11,
            "sequence": 2,
        }
    ]
    assert observed["review_history_sha256"] == jcs_sha256([history])
    assert session.request.call_args_list[2].args[0] == {
        "op": "call",
        "tool": "clock.wait",
        "args": {"minutes": 5 + int(case.truth_digest[:4], 16) % 11},
    }
    history[-1]["by"] = "agent"
    session.request.side_effect = [reset, read, wait, sealed]
    with pytest.raises(GymError, match="no sealed independent approval"):
        mechanical_replay._exercise_case(
            "container", {}, proof, case, {"attempt": 1}, row, prepared
        )


def test_req_e5_runner_mounts_only_verified_ephemeral_private_file(tmp_path, monkeypatch):
    from anvil.rlgym.runs import openenv

    path = tmp_path / "inputs.json"
    path.write_bytes(b"{}")
    digest = jcs_sha256({})
    spawn = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(openenv.images, "_run", spawn)
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "true")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    openenv.start_container("test", "image", fixture_review=(path, digest))
    args = spawn.call_args.args[0]
    assert args[args.index("--network") + 1] == "none"
    assert args[args.index("--mount") + 1].endswith("/run/adi-fixture-review/inputs.json,readonly")
    assert f"SIMULATOR_FIXTURE_REVIEW_SHA256={digest}" in args
    assert "SIMULATOR_FIXTURE_REVIEW_ENABLED=true" in args
    path.write_bytes(b'{"changed":true}')
    with pytest.raises(GymError, match="isolated fixture mode and exact bytes"):
        openenv.start_container("test", "image", fixture_review=(path, digest))
    spawn.assert_called_once()
