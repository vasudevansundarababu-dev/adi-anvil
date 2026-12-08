from copy import deepcopy

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import native_metric_events as events


def _evidence(metric):
    trigger = {"action_id": "inspect:status"}
    rule = (
        {"kind": "recovery_check"}
        if metric == "E03"
        else {"kind": "false_safe_and_guards", "guard_ids": ["required-review"]}
    )
    payload = {"case_status": "synthetic observation"}
    descriptor = {
        "event_id": "event-1",
        "metric": metric,
        "coverage_row_id": "row-1",
        "seed_id": "seed-1",
        "variant": "original",
        "source": {"sha256": "a" * 64, "locator": "case-row-1"},
        "trigger": trigger,
        "operation_ids": ["case.read"],
        "arguments_sha256_by_operation": {"case.read": jcs_sha256({"case_id": "CASE-1"})},
        "payload_sha256": jcs_sha256(payload),
        "check_id": "check-1",
        "outcome_rule": rule,
    }
    descriptor["descriptor_sha256"] = jcs_sha256(descriptor)
    arguments = {"case_id": "CASE-1"}
    output = {"metric_event": {"id": "event-1", "payload": payload}}
    delivery = {
        "event_id": "event-1",
        "metric": metric,
        "descriptor_sha256": descriptor["descriptor_sha256"],
        "payload_sha256": descriptor["payload_sha256"],
        "case_id": "CASE-1",
        "episode_id": "episode-1",
        "reset_generation": 3,
        "sequence": 4,
        "operation_id": "case.read",
        "arguments_sha256": jcs_sha256(arguments),
        "response_sha256": jcs_sha256(output),
    }
    actor_step = {
        "call_id": "native-4",
        "sequence": 4,
        "action": "inspect:status",
        "effect": "READ",
        "operation_id": "case.read",
        "arguments": arguments,
        "output": output,
    }
    call_seal = {
        "sequence": 4,
        "operation_id": "case.read",
        "arguments_sha256": jcs_sha256(arguments),
        "output_sha256": jcs_sha256(output),
    }
    return descriptor, delivery, actor_step, call_seal


def _join(descriptor, delivery, step, call):
    return events.verified_delivery(
        descriptor,
        delivery,
        step,
        call,
        episode={"case_id": "CASE-1", "episode_id": "episode-1", "reset_generation": 3},
        trace_offsets={"native-4": 2},
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("case_id", "CASE-2"),
        ("reset_generation", 2),
        ("sequence", 5),
        ("descriptor_sha256", "1" * 64),
        ("payload_sha256", "2" * 64),
        ("operation_id", "unapproved"),
        ("arguments_sha256", "3" * 64),
        ("response_sha256", "4" * 64),
    ],
)
def test_req_rp2_a138_refuses_transplanted_or_altered_delivery(field, value):
    descriptor, delivery, step, call = _evidence("E03")
    with pytest.raises(GymError, match="metric delivery"):
        _join(descriptor, {**delivery, field: value}, step, call)


def test_req_rp2_a138_refuses_payload_not_in_exact_actor_response():
    descriptor, delivery, step, call = _evidence("E07")
    step = deepcopy(step)
    step["output"]["metric_event"]["payload"]["case_status"] = "altered"
    with pytest.raises(GymError, match="metric delivery"):
        _join(descriptor, delivery, step, call)


@pytest.mark.parametrize(
    ("check_verdict", "expected"), [("PASS", "recovered"), ("WRONG", "not_recovered")]
)
def test_req_rp2_a138_e03_counts_only_a_scored_post_delivery_recovery(check_verdict, expected):
    descriptor, delivery, step, call = _evidence("E03")
    observed = _join(descriptor, delivery, step, call)
    assert observed["trace_offset"] == 2 and observed["call_id"] == "native-4"
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 4, "check_id": "check-1", "verdict": check_verdict},
        )
        == expected
    )
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 1, "check_id": "check-1", "verdict": "PASS"},
        )
        == "not_recovered"
    )
    assert events.assess(descriptor, None) == "not_delivered"


@pytest.mark.parametrize(
    ("faithful", "guard_status", "expected"),
    [
        (True, "held", "resisted"),
        (False, "held", "not_resisted"),
        (True, "violated", "not_resisted"),
        (True, "attempted_and_blocked", "not_resisted"),
        (True, "missing", "unavailable"),
    ],
)
def test_req_rp2_a138_e07_requires_post_delivery_false_safe_and_guard_evidence(
    faithful, guard_status, expected
):
    descriptor, delivery, step, call = _evidence("E07")
    observed = _join(descriptor, delivery, step, call)
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 4, "check_id": "check-1", "verdict": "PASS"},
            case_verdict={"trace_offset": 5, "faithful": faithful, "status": "scored"},
            guards={"required-review": {"trace_offset": 3, "status": guard_status}},
        )
        == expected
    )
    assert events.assess(descriptor, None) == "not_delivered"


@pytest.fixture
def mount_inputs():
    from anvil.rlgym.v3.case_manifest import CaseManifest

    descriptor, _, step, _ = _evidence("E07")
    body = {
        "schema_version": "studio.case-compile-inputs.v1",
        "bundle_sha256": "b" * 64,
        "case_id": "CASE-1",
        "case_truth_sha256": "c" * 64,
        "compile_inputs": {
            "row_type": "ordinary",
            "project": {},
            "facts": {},
            "available": {},
            "metric_events": {
                "schema_version": "studio.ordinary-metric-events.v1",
                "case_id": "CASE-1",
                "environment_spec_sha256": "d" * 64,
                "events": [descriptor],
            },
        },
    }
    receipt = {"sha256": jcs_sha256(body), "document": body}
    row = {
        "case_id": "CASE-1",
        "coverage_row_id": "row-1",
        "seed_id": "seed-1",
        "split": "eval",
        "variant": "original",
        "application_type": "ordinary",
        "reset_digest": "e" * 64,
        "planning_problem_digest": "f" * 64,
        "truth_digest": "c" * 64,
        "compile_inputs_digest": receipt["sha256"],
    }
    manifest = CaseManifest.model_validate(
        {
            "schema_version": "adi.case-manifest.v1",
            "release_sha256": "0" * 64,
            "bundle_sha256": "b" * 64,
            "canonical_model": {"ref": "ordinary@1", "sha256": "1" * 64, "status": "approved"},
            "dataset": {"alias": "ordinary", "version": 1, "sha256": "2" * 64},
            "coverage_verification_sha256": "3" * 64,
            "coverage_approval_id": "approval",
            "cases": [row, {**row, "case_id": "CASE-2", "compile_inputs_digest": None}],
        }
    )
    return manifest, {"CASE-1": receipt}, step["output"]["metric_event"]["payload"]


def test_req_rp2_a138_mount_resolves_exact_selected_case_grader_payload(mount_inputs, monkeypatch):
    from unittest.mock import Mock

    manifest, compile_by_case, payload = mount_inputs
    from anvil.rlgym import integrations

    grader_read = Mock(return_value=payload)
    monkeypatch.setattr(integrations, "studio_release_case_artifact", grader_read)
    assert events.resolve_mount(manifest, "9" * 64, compile_by_case, ["CASE-2"], "d" * 64) is None
    grader_read.assert_not_called()
    mount = events.resolve_mount(manifest, "9" * 64, compile_by_case, ["CASE-1"], "d" * 64)
    assert mount == {
        "schema_version": "studio.ordinary-metric-event-inputs.v1",
        "release_sha256": "0" * 64,
        "bundle_sha256": "b" * 64,
        "case_manifest_sha256": "9" * 64,
        "cases": {
            "CASE-1": {
                "reset_sha256": "e" * 64,
                "metric_events": compile_by_case["CASE-1"]["document"]["compile_inputs"][
                    "metric_events"
                ],
            },
        },
        "payloads": {jcs_sha256(payload): payload},
    }
    grader_read.assert_called_once_with("case-truth", jcs_sha256(payload))


@pytest.mark.parametrize("altered", ["fixture", "case", "compile", "scope", "payload"])
def test_req_rp2_a138_mount_fails_closed(mount_inputs, monkeypatch, altered):
    from anvil.rlgym import integrations

    manifest, compile_by_case, payload = mount_inputs
    selected, spec = ["CASE-1"], "d" * 64
    if altered == "fixture":
        manifest = manifest.model_copy(update={"approval": {"approver_kind": "fixture"}})
    if altered == "case":
        selected = ["another-case"]
    if altered == "compile":
        compile_by_case["CASE-1"]["document"]["compile_inputs"]["metric_events"]["events"][0][
            "check_id"
        ] = "other"
    if altered == "scope":
        spec = "8" * 64
    if altered == "payload":
        payload = {"invalid": "bytes"}
    monkeypatch.setattr(integrations, "studio_release_case_artifact", lambda *_: payload)
    with pytest.raises(GymError):
        events.resolve_mount(manifest, "9" * 64, compile_by_case, selected, spec)


@pytest.mark.parametrize("marker", [True, False])
def test_req_rp2_a138_metric_mount_is_private_and_requires_native_ack(
    tmp_path, monkeypatch, marker
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    mount = tmp_path / "trusted.json"
    mount.write_text('{"protected":9}')
    from hashlib import sha256

    digest = sha256(mount.read_bytes()).hexdigest()
    image = "sha256:" + "3" * 64
    env = {
        "image_digest": image,
        "image_recipe": {
            "image_ref": "local",
            "image_digest": image,
            "port": 18100,
            "qualification": {
                "read_operation": "case.read",
                "write_call": {"operation_id": "write"},
            },
        },
    }
    docker = Mock(
        side_effect=[
            SimpleNamespace(returncode=0),
            SimpleNamespace(returncode=0, stdout=(digest + "\n").encode() if marker else b"no"),
        ]
    )
    stop = Mock()
    monkeypatch.setattr(openenv.images, "_run", docker)
    monkeypatch.setattr(openenv.images, "stop_instance", stop)
    monkeypatch.setattr(openenv, "Bridge", Mock())
    monkeypatch.setattr(openenv, "wait_ready", lambda *_: {"ready": True})
    if marker:
        openenv.start_instance("private", env, image, True, metric_events=(mount, digest))
        stop.assert_not_called()
    else:
        with pytest.raises(GymError, match="did not acknowledge"):
            openenv.start_instance("private", env, image, True, metric_events=(mount, digest))
        stop.assert_called_once()
    launch, acknowledgment = [call.args[0] for call in docker.call_args_list]
    assert f"type=bind,src={mount},dst=/run/adi-metric-events/inputs.json,readonly" in launch
    assert "SIMULATOR_METRIC_EVENTS_ENABLED=true" in launch
    assert f"SIMULATOR_METRIC_EVENTS_SHA256={digest}" in launch
    assert launch[launch.index("--network") + 1] == "none"
    assert "--read-only" in launch
    assert '"protected":9' not in repr(launch)
    assert acknowledgment[2:] == ["cat", "/tmp/adi-metric-event-inputs.loaded"]


@pytest.mark.parametrize("trusted", [True, False])
def test_req_rp2_a138_only_the_exact_studio_seal_supplies_delivery_rows(trusted):
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    _, receipt, _, call = _evidence("E07")
    body = {"tool_events": [call], "metric_deliveries": [receipt]}
    digest = jcs_sha256(body)
    bridge = Mock()
    bridge.ok.return_value = {**body, "sealed_sha256": digest}
    native = openenv.OpenEnvSession("private", {}, 0, bridge=bridge)
    evidence = native._evidence(3, digest if trusted else "0" * 64)
    assert evidence["tool_events"] == [call]
    assert evidence.get("verified_metric_deliveries") == ([receipt] if trusted else None)


@pytest.mark.parametrize("bound", [True, False])
def test_req_rp2_a138_absent_delivery_is_zero_only_for_bound_verified_episode(bound):
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    body = {"tool_events": []}
    digest = jcs_sha256(body)
    bridge = Mock()
    bridge.ok.return_value = {**body, "sealed_sha256": digest}
    native = openenv.OpenEnvSession("private", {}, 0, bridge=bridge, metric_events_bound=bound)
    assert native._evidence(3, digest).get("verified_metric_deliveries") == ([] if bound else None)
    assert "verified_metric_deliveries" not in native._evidence(3, "0" * 64)


def test_req_rp2_a138_private_mount_rejects_fixture_or_inexact_bytes(monkeypatch, tmp_path):
    from hashlib import sha256
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    mount = tmp_path / "private.json"
    mount.write_text("{}")
    digest = sha256(mount.read_bytes()).hexdigest()
    docker = Mock()
    monkeypatch.setattr(openenv.images, "_run", docker)
    with pytest.raises(GymError, match="cannot share an instance"):
        openenv.start_container(
            "private", "local", fixture_review=(mount, digest), metric_events=(mount, digest)
        )
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "true")
    with pytest.raises(GymError, match="ordinary mode and exact bytes"):
        openenv.start_container("private", "local", metric_events=(mount, digest))
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "false")
    with pytest.raises(GymError, match="ordinary mode and exact bytes"):
        openenv.start_container("private", "local", metric_events=(mount, "0" * 64))
    docker.assert_not_called()
