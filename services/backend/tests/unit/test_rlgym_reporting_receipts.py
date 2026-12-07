"""M1 contract qualification with invented evidence and injected transport."""

import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from anvil.rlgym.common import sha
from anvil.rlgym.plugins import contract
from anvil.rlgym.results import benchmark, reporting_attachment
from anvil.rlgym.results import reporting_receipts as rr
from anvil.rlgym.results import step_evidence as steps

SHA = "e" * 64
INPUT = {"version": "fixture-v1"}
PAIRINGS = (
    "triage-03-trigger:diag-trigger-policy",
    "triage-06-decision:diag-disposition-policy",
    "triage-06-decision:diag-decision-rationale",
    "triage-07-handoff-content:diag-handoff-content",
)


@pytest.fixture
def fixture(tmp_path):
    fixture_protocol = None
    baseline = rr.Baseline(
        workspace="isolated",
        suite_id="suite-v12",
        suite_sha256=SHA,
        protocol_sha256=contract.jcs_sha256(fixture_protocol),
        task_id="task-r9",
        task_revision=9,
        rubric_sha256=SHA,
        environment="env-v7",
        spec_sha256=SHA,
        seed_sha256=SHA,
    )
    suite = {"id": baseline.suite_id, "suite_sha256": SHA}
    episode = {
        "id": "episode-fixture",
        "workspace_id": baseline.workspace,
        "run_id": "disposable",
        "case_id": "C-fixture",
        "task_id": baseline.task_id,
        "task_revision": 9,
        "kind": "case",
        "state": "scored",
        "attempt": 1,
        "tries": 1,
        "bundle_ref": "in-memory",
        "sealed_sha256": SHA,
    }
    identity = {"episode_id": "engine-fixture", "reset_generation": 1}
    args, output = (
        {"fixture": "SAFE"},
        {"status": "completed", "records": [{"fixture": "RAW_QA_TEXT"}]},
    )
    visible = "Observation: " + json.dumps({"output": output})
    sealed = {
        "episode_id": episode["id"],
        "manifest_sha256": SHA,
        "try": 1,
        "studio_trace_reset": identity,
        "environment_state": {"studio_sealed": {"generation": 1, "sealed_sha256": SHA}},
        "call_log": [
            {
                **identity,
                "operation_id": "fixture.read",
                "sequence": 1,
                "arguments_sha256": contract.jcs_sha256(args),
                "output_sha256": contract.jcs_sha256(output),
            }
        ],
        "transcript": [
            {
                "tool": "fixture.read",
                "step": 1,
                "args": args,
                "studio_trace_identity": identity,
                "observation": {"sequence": 1, "ok": True, "output": output},
            }
        ],
        "agent_log": {"turns": [{"observation_shown": visible, "observation_cut": False}]},
        "tool_events": [{"tool": "fixture.read", "ok": True}],
    }
    data = SimpleNamespace(
        ws=baseline.workspace,
        run={"id": episode["run_id"]},
        manifest_sha256=SHA,
        pass_row={"id": "pass-fixture"},
        bundle=lambda _: sealed,
        cases=[episode],
        c=SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchall=list)),
        attempt_codes=dict,
        metric_receipts={},
        manifest={
            "suite": suite,
            "environment": {
                "version_id": baseline.environment,
                "spec_sha256": SHA,
                "seed_sha256": SHA,
            },
            "tasks": [
                {"task_id": baseline.task_id, "revision": 9, "scoring": {"rule_sha256": SHA}}
            ],
            "enterprise_metrics": fixture_protocol,
        },
    )
    configurations = {}
    for number, pair in enumerate(PAIRINGS):
        step_id, diag = pair.split(":")
        prompt = number >= 2
        plugin = {
            "id": "promptfoo" if prompt else "gorules-zen",
            "version": "1.1.0" if prompt else "1.0.0",
            "image": f"sha256:{SHA}",
            "calls_model": False,
            "entrypoint": ["fixture"],
            "timeout_seconds": 2,
            "settings_schema": {"type": "object"},
        }
        rule = f"Invented rubric {number}" if prompt else {"graph": number}
        settings = (
            {"judge": "mock-judge", "rubric": rule, "target": "output.rationale"}
            if prompt
            else {"rule": number}
        )
        pin = rr.Pin(
            case_id=episode["case_id"],
            step_id=step_id,
            diagnostic_id=diag,
            block_id=f"{diag}:fixture",
            plugin_id=plugin["id"],
            plugin_version=plugin["version"],
            image_sha256=SHA,
            rule_sha256=contract.jcs_sha256(rule),
            config_sha256=contract.jcs_sha256(settings),
            plugin_manifest_sha256=contract.jcs_sha256(plugin),
            artifact_sha256=contract.jcs_sha256(rule),
            input_contract="fixture-v1",
            input_contract_sha256=contract.jcs_sha256(INPUT),
            intended_judge="gpt-6.2-sol" if prompt else None,
            fixture_provider="mock-judge" if prompt else None,
        )
        configurations[diag] = pin, plugin, settings, rule
    pins = rr.PinManifest(
        schema_id="rlgym.disposable-reporting-pins.v1",
        mode="provider_free_fixture",
        baseline=baseline,
        pins=[p[0] for p in configurations.values()],
    )
    return rr.Bundle.create(tmp_path / "bundle", pins), data, episode, sealed, configurations


def drive(pin, attempt, shown, settings, rule):
    job = {
        "schema": contract.JOB,
        "episode_id": attempt.episode_id,
        "run_id": attempt.run_id,
        "blocks": [{"id": pin.block_id, "criterion_id": pin.diagnostic_id, "settings": settings}],
        "evidence": dict(shown),
    }
    if pin.plugin_id == "promptfoo":
        job["judge_answers"] = {pin.block_id: {"pass": True}}
        job["evidence"]["output"] = {"rationale": "invented persisted text"}
    else:
        job["files"] = {pin.rule_sha256: rule}
    return job


def record(fixture, diag, status, invocation_count, change=None):
    bundle, data, episode, _, configs = fixture
    pin, plugin, settings, rule = configs[diag]

    def derive(pin, attempt, shown):
        assert list(shown) == ["1"] and "RAW_QA_TEXT" in shown["1"]
        job = drive(pin, attempt, shown, settings, rule)
        return change(job) if change else job

    def invoke(args, payload, _timeout):
        invocation_count.append(1)
        assert args[args.index("--network") + 1] == "none"
        block = json.loads(payload)["blocks"][0]
        return (
            0,
            json.dumps(
                {
                    "schema": contract.RESULT,
                    "results": [
                        {
                            "block_id": block["id"],
                            "verdict": status,
                            "detail": "PRIVATE_INJECTED_DETAIL",
                        }
                    ],
                }
            ).encode(),
            b"",
        )

    return bundle.record(
        data, episode, pin, plugin, derive, [1], artifact=rule, input_contract=INPUT, invoke=invoke
    )


def test_real_provenance_disallows_fixture_pins_and_injected_executor(fixture, tmp_path):
    fixture_bundle, data, episode, sealed, configurations = fixture
    workspace = str(uuid4())
    data.ws = episode["workspace_id"] = workspace
    data.run = {"id": "run-0002", "execution_mode": "live", "state": "completed"}
    panel = [episode["case_id"], *[f"case-{n}" for n in range(7)]]
    data.manifest.update(
        execution_mode="live",
        synthetic=True,
        data_plan={"case_ids": panel},
        content={
            "tasks": {
                "task-r9@r9": {
                    "library_revision": {"version": "4"},
                    "cases": {
                        case: {
                            "case": {
                                "content_type": "dataset_case",
                                "id": f"fixture.{case}",
                                "version": "6",
                            }
                        }
                        for case in panel
                    },
                },
            }
        },
    )
    data.manifest_sha256 = sha(data.manifest)
    data.pass_row["id"] = str(uuid4())
    episode["run_id"] = data.run["id"]
    sealed["manifest_sha256"] = data.manifest_sha256
    baseline = fixture_bundle.pins.baseline.model_copy(update={"workspace": workspace})
    root = tmp_path / "attachments"
    with pytest.raises(ValueError, match="Unapproved"):
        reporting_attachment.prepare(
            data, fixture_bundle.pins, expected_pin_sha256=fixture_bundle.pin_sha256, root=root
        )
    assert fixture_bundle.project(data, episode) == []

    def real_pins(pins):
        return rr.PinManifest(
            schema_id="rlgym.deterministic-reporting-pins.v1",
            mode="provider_free_deterministic",
            baseline=baseline,
            pins=pins,
        )

    with pytest.raises(ValueError, match="deterministic engine"):
        real_pins(fixture_bundle.pins.pins)
    pin, plugin, _, rule = configurations["diag-trigger-policy"]
    pins = real_pins([pin])
    bundle = reporting_attachment.prepare(
        data, pins, expected_pin_sha256=rr._digest(pins), root=root
    )
    with pytest.raises(ValueError, match="network-disabled runner"):
        bundle.record(
            data,
            episode,
            pin,
            plugin,
            pytest.fail,
            [1],
            artifact=rule,
            input_contract=INPUT,
            invoke=pytest.fail,
        )
    receipt = bundle.record_unassessed(data, episode, pin, "blocked")
    assert receipt.provider_mode == "not_invoked"
    assert bundle.project(data, episode)[0]["status"] == "blocked"
    compiled_scope = steps.Baseline(
        workspace=workspace,
        task_id=baseline.task_id,
        task_revision=baseline.task_revision,
        task_export="fixture",
        suite_id=baseline.suite_id,
        suite_sha256=baseline.suite_sha256,
        protocol_sha256=baseline.protocol_sha256,
        official_rubric_sha256=baseline.rubric_sha256,
        frozen_rubric_sha256=baseline.rubric_sha256,
        environment=baseline.environment,
        environment_spec_sha256=baseline.spec_sha256,
        dataset="fixture",
        dataset_version=6,
        dataset_manifest_sha256=SHA,
        library_revision=4,
    )
    compiled = steps.Manifest(
        schema_id="rlgym.uc1-step-evidence.v1",
        baseline=compiled_scope,
        positions=[
            steps.Position(
                case_id=case,
                step=number,
                checks={
                    name: steps.Check(
                        receipt=steps.Reference(criterion=name, block=f"{name}:fixture"),
                        rule=steps.Pending(kind="unavailable"),
                    )
                    for name in steps.CHECKS
                },
            )
            for case in panel
            for number in (3, 4, 5)
        ],
    )
    with pytest.raises(ValueError, match="approved scope"):
        reporting_attachment.publish(
            data,
            compiled,
            bundle,
            expected_steps_sha256=SHA,
            expected_pin_sha256=bundle.pin_sha256,
            root=root,
        )
    reporting_attachment.publish(
        data,
        compiled,
        bundle,
        expected_steps_sha256=steps.canonical_digest(compiled),
        expected_pin_sha256=bundle.pin_sha256,
        root=root,
    )
    assert reporting_attachment.load(data, root=root)[0] == compiled
    data.pass_row["id"] = str(uuid4())
    assert reporting_attachment.load(data, root=root) == (None, None)


def test_four_private_receipts_idempotent_and_separate_from_official_view(fixture, monkeypatch):
    bundle, data, episode, sealed, configs = fixture
    row = {
        "episode_id": episode["id"],
        "task_id": "task-r9",
        "task_revision": 9,
        "case_id": episode["case_id"],
        "outcome": "failed",
        "score": 50,
        "criteria": {"C2": "fail", "CF2": "pass"},
    }
    monkeypatch.setattr(benchmark.scoring, "read_sealed", lambda _: sealed)
    official = benchmark.evidence(data, [row])[0]
    invocations = []
    for diag, verdict in zip(configs, ("pass", "fail", "pass", "blocked"), strict=True):
        assert record(fixture, diag, verdict, invocations) == record(
            fixture, diag, verdict, invocations
        )
    assert len(invocations) == 4
    projected = benchmark.evidence(data, [row], reporting_bundle=bundle)[0]
    assert {k: v for k, v in projected.items() if k != "reporting_verifiers"} == official
    safe = projected["reporting_verifiers"]
    assert sum(r["assessed"] for r in safe) == 3
    assert len({r["evidence_href"] for r in safe}) == 4
    assert all(
        r["evidence_href"].endswith(f"reporting_receipt={r['receipt_sha256']}") for r in safe
    )
    assert all(
        secret not in json.dumps(safe)
        for secret in ("RAW_QA_TEXT", "PRIVATE_INJECTED_DETAIL", "Invented rubric")
    )
    with pytest.raises(ValueError, match="Conflicting"):
        record(
            fixture,
            next(iter(configs)),
            "pass",
            invocations,
            lambda job: {**job, "evidence": {"different": True}},
        )
    assert len(invocations) == 4


def test_scope_and_sealed_provenance_fail_closed(fixture):
    bundle, data, episode, sealed, configs = fixture
    diag = next(iter(configs))
    pin = configs[diag][0]
    invocations = []
    receipt = record(fixture, diag, "pass", invocations)
    assert bundle.project(data, {**episode, "workspace_id": "wrong"}) == []
    assert bundle.project(data, {**episode, "case_id": "wrong"}) == []
    for changes in ({"tries": 2}, {"sealed_sha256": "a" * 64}, {"attempt": 2}):
        assert bundle.project(data, {**episode, **changes})[0]["status"] == "unavailable"
    data.pass_row = {"id": "other-pass"}
    assert bundle.project(data, episode)[0]["status"] == "unavailable"
    data.pass_row = {"id": "pass-fixture"}
    corrupt = deepcopy(sealed["call_log"])
    sealed["call_log"][0]["output_sha256"] = "a" * 64
    assert bundle.project(data, episode)[0]["status"] == "unavailable"
    with pytest.raises(ValueError, match="same-attempt"):
        record(fixture, diag, "pass", invocations)
    sealed["call_log"] = corrupt
    wrong = receipt.model_copy(update={"pin": pin.model_copy(update={"block_id": "wrong"})})
    bundle._path(receipt.attempt, pin).write_text(wrong.model_dump_json())
    assert bundle.project(data, episode)[0]["status"] == "unavailable" and len(invocations) == 1


def test_unassessed_states_remain_distinct(fixture):
    bundle, data, episode, _, configs = fixture
    for config, status in zip(configs.values(), ("unexercised", "not_applicable", "blocked")):
        receipt = bundle.record_unassessed(data, episode, config[0], status)
        assert receipt.provider_mode == "not_invoked"
    projected = bundle.project(data, episode)
    assert [row["status"] for row in projected] == [
        "unexercised",
        "not_applicable",
        "blocked",
        "unavailable",
    ]
    assert all(row["assessed"] == 0 and "evidence_href" not in row for row in projected)


def test_private_loader_rejects_conflicting_manifest_bad_digest_and_symlink(fixture, tmp_path):
    bundle, *_ = fixture
    with pytest.raises(ValueError, match="Stale"):
        rr.Bundle(bundle.directory, "a" * 64)
    target = bundle.directory / "pins.json"
    raw = target.read_text()
    changed = bundle.pins.model_copy(update={"pins": bundle.pins.pins[:-1]})
    with pytest.raises(ValueError, match="Conflicting"):
        rr.Bundle.create(bundle.directory, changed)
    target.write_text('{"mode":"provider_free_fixture",' + raw[1:])
    with pytest.raises(ValueError, match="Repeated"):
        rr.Bundle(bundle.directory, bundle.pin_sha256)
    target.write_text(raw)
    target.chmod(0o644)
    with pytest.raises(ValueError, match="not private"):
        rr.Bundle(bundle.directory, bundle.pin_sha256)
    target.unlink()
    other = tmp_path / "other.json"
    other.write_text(raw)
    other.chmod(0o600)
    target.symlink_to(other)
    with pytest.raises(OSError):
        rr.Bundle(bundle.directory, bundle.pin_sha256)


def test_missing_rationale_blocks_without_plugin(fixture):
    invocations = []
    receipt = record(
        fixture,
        "diag-decision-rationale",
        "pass",
        invocations,
        lambda job: {**job, "evidence": {"output": {"rationale": "  "}}},
    )
    assert (
        receipt.status == "blocked" and receipt.provider_mode == "not_invoked" and not invocations
    )
