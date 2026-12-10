from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import owner_paid


def context():
    return SimpleNamespace(
        ws=owner_paid.WORKSPACE_ID,
        actor=SimpleNamespace(id=owner_paid.OPERATOR_ID, kind="person", profile="admin"),
    )


def body():
    return {
        "activation_id": "a3cedf47-95d1-4a11-810e-36a40a6db043",
        "attempts": 4,
        "budget_usd": 50,
        "dry_run": False,
        "dry_run_id": "run-0041",
        "episode_timeout_min": 10,
        "infra_retries": 0,
        "memory_snapshot": "none",
        "model_set": {
            "members": [
                {"system_id": name, "system_version": 2}
                for name in ("claude-haiku-5.5-live", "deep-seek", "moon-shot-kimi", "qwen-4-max")
            ]
        },
        "name": "UC1 owner suite four-model pilot (A262)",
        "plan_sha256": owner_paid.PLAN_SHA256,
        "project_id": owner_paid.PROJECT_ID,
        "release_sha256": owner_paid.MANIFEST_PINS["release_sha256"],
        "suite_sha256": owner_paid.SUITE_SHA256,
        "suite_version_id": owner_paid.SUITE_ID,
    }


def enable(monkeypatch):
    monkeypatch.setenv("ANVIL_RLGYM_OWNER_PAID_PLAN_SHA256", owner_paid.PLAN_SHA256)
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "false")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setenv("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setattr(owner_paid.config, "single_operator_live", lambda _: True)


def test_exact_paid_launch_only(monkeypatch):
    enable(monkeypatch)
    ctx = context()
    owner_paid.require_request(ctx, body())
    owner_paid.require_correlation(owner_paid.LAUNCH_KEY)
    for field, value in (
        ("budget_usd", 51),
        ("attempts", 3),
        ("suite_version_id", "foreign-suite"),
        ("dry_run_id", "run-0018"),
        ("model_set", {}),
        ("activation_id", "foreign-activation"),
    ):
        with pytest.raises(GymError):
            owner_paid.require_request(ctx, {**body(), field: value})
    assert jcs_sha256(body()) == owner_paid.REQUEST_SHA256
    with pytest.raises(GymError):
        owner_paid.require_correlation("f" * 48)
    ctx.actor.id = "foreign-person"
    with pytest.raises(GymError):
        owner_paid.require_request(ctx, body())
    ctx.actor.id = owner_paid.OPERATOR_ID
    monkeypatch.setenv("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED", "false")
    with pytest.raises(GymError):
        owner_paid.require_request(ctx, body())


def test_exact_money_scope(monkeypatch):
    enable(monkeypatch)
    models = [
        {
            "system_id": name,
            "version": 2,
            "config_sha256": config,
            "live": {"approval_id": approval, "per_run_cap_usd": float(run_cap)},
            "spend_per_episode_usd": float(episode_cap),
        }
        for name, (config, approval, run_cap, episode_cap) in owner_paid.MODEL_PINS.items()
    ]
    owner_paid.require_models(models)
    mutated = deepcopy(models)
    mutated[0]["live"]["approval_id"] = "replacement"
    with pytest.raises(GymError):
        owner_paid.require_models(mutated)
    mutated = deepcopy(models)
    mutated[0]["spend_per_episode_usd"] = 0.5
    with pytest.raises(GymError):
        owner_paid.require_models(mutated)


def test_native_reference_rechecks_every_attempt_and_rejects_corrupt_evidence(monkeypatch):
    from anvil.rlgym.results import benchmark, report
    from anvil.rlgym.scoring import service as scoring

    suite = {
        "id": owner_paid.SUITE_ID,
        "project_id": owner_paid.PROJECT_ID,
        "suite_sha256": owner_paid.SUITE_SHA256,
    }
    cases = [f"case-{index}" for index in range(16)]
    pins = {**owner_paid.MANIFEST_PINS, "bundle_sha256": "a" * 64}
    doc = {
        "run_id": owner_paid.REFERENCE_ID,
        "suite": {"id": suite["id"], "sha256": suite["suite_sha256"]},
        "release_scope": "ordinary_qualified",
        "provider_mode": "not_invoked",
        "provider_calls": 0,
        "provider_free_verifiers": {"gorules-zen": owner_paid.RULE_VERIFIER},
        "spent_usd": 0,
        "execution_mode": "controlled_mock",
        "attempts": 4,
        "suite_scope": {
            "cases": [{"case_id": case_id} for case_id in cases],
            "owner_task_binding_sha256": owner_paid.OWNER_BINDING_SHA256,
        },
        "native_attempts": [],
        **pins,
    }
    episodes, bundles = [], {}
    verdict = {"case": {"status": "scored", "case_pass": True}}
    for case_id in cases:
        for attempt in range(1, 5):
            eid = f"{case_id}-{attempt}"
            native = {
                "case_id": case_id,
                "attempt": attempt,
                "studio_trace_sha256": jcs_sha256(eid),
                "verdict_sha256": jcs_sha256(verdict),
            }
            doc["native_attempts"].append(
                {
                    "case_id": case_id,
                    "attempt": attempt,
                    "studio_trace_sha256": native["studio_trace_sha256"],
                    "native_evidence_sha256": jcs_sha256(native),
                    "case_pass": True,
                    "grading_status": "scored",
                }
            )
            episodes.append(
                {
                    "id": eid,
                    "bundle_ref": eid,
                    "case_id": case_id,
                    "attempt": attempt,
                    "state": "scored",
                    "system_id": "scripted-reference",
                    "system_version": 1,
                    "cost_usd": 0,
                    "passed": True,
                    "score": 100,
                }
            )
            bundles[eid] = {
                "episode_id": eid,
                "provider_mode": "not_invoked",
                "ordinary_native_observation": native,
                "ordinary_native_observation_sha256": jcs_sha256(native),
                "governed_verdict": verdict,
            }
    digest = jcs_sha256(doc)
    for bundle in bundles.values():
        bundle["manifest_sha256"] = digest
    data = SimpleNamespace(
        ws=owner_paid.WORKSPACE_ID,
        manifest=doc,
        manifest_sha256=digest,
        run={
            "id": owner_paid.REFERENCE_ID,
            "project_id": suite["project_id"],
            "suite_version_id": suite["id"],
            "created_by": owner_paid.OPERATOR_ID,
            "state": "completed",
            "execution_mode": "controlled_mock",
        },
        pass_row={"reason": "initial", "finished_at": True},
        cases=episodes,
        episodes=episodes,
        refused_ids=set(),
    )
    ctx = context()
    ctx.c = None
    monkeypatch.setattr(owner_paid, "REFERENCE_SHA256", digest)
    monkeypatch.setattr(report, "Data", lambda *_: data)
    monkeypatch.setattr(scoring, "read_sealed", lambda episode: bundles[episode["bundle_ref"]])
    assert owner_paid.require_reference(ctx, suite, pins) == owner_paid.REFERENCE_ID
    bundles[episodes[-1]["id"]]["ordinary_native_observation_sha256"] = "f" * 64
    assert not benchmark._verified_native_grade(data, episodes[-1], doc["native_attempts"][-1])
    with pytest.raises(GymError, match="64 sealed attempts"):
        owner_paid.require_reference(ctx, suite, pins)
    data.episodes = episodes[0:63]
    with pytest.raises(GymError, match="64 sealed attempts"):
        owner_paid.require_reference(ctx, suite, pins)


def test_owner_start_checks_correlation_then_proof_before_first_write(monkeypatch):
    from unittest.mock import Mock

    from anvil.rlgym.runs import service as runs
    from anvil.rlgym.v3 import (
        episode_deadline_profile,
        governed_run,
        governed_worker,
        ordinary_worker_inputs,
    )

    class WriteBoundary(Exception):
        pass

    enable(monkeypatch)
    ctx = context()
    ctx.c = Mock()
    frozen = {
        "owner_paid": True,
        "models": [{"live": True}],
        "manifest": SimpleNamespace(release_sha256="release", bundle_sha256="bundle"),
        "suite": {"id": owner_paid.SUITE_ID},
        "environment": {
            "id": "ordinary-a206-aml-uc1-review-timing@1",
            "image_digest": episode_deadline_profile.IMAGE_DIGEST,
            "spec_sha256": episode_deadline_profile.SPEC_SHA256,
        },
        "suite_scope": {},
        "protocol": {},
        "binding": SimpleNamespace(evaluator_registry_sha256="registry"),
        "case_preflight_sha256": "proof",
    }
    check = {
        "passed": True,
        "_governed": frozen,
        "items": [],
        "live_approval_provenance": {
            "operator_id": owner_paid.OPERATOR_ID,
            "approval_ids": sorted(pin[1] for pin in owner_paid.MODEL_PINS.values()),
        },
        "projected_usd": 49.92,
        "episodes": 256,
    }
    boundary = Mock(side_effect=WriteBoundary)
    reference = Mock(return_value=owner_paid.REFERENCE_ID)
    monkeypatch.setattr(runs, "_next_id", boundary)
    monkeypatch.setattr(governed_worker, "provider_available", lambda _: True)
    monkeypatch.setattr(governed_run, "_worker_document", lambda _: {})
    monkeypatch.setattr(owner_paid, "require_reference", reference)
    monkeypatch.setattr(ordinary_worker_inputs, "qualification_digest", lambda *_: "proof")
    with pytest.raises(GymError, match="owner launch key"):
        governed_run.start(ctx, body(), check, launch_key="f" * 48)
    boundary.assert_not_called()
    reference.assert_not_called()
    with pytest.raises(WriteBoundary):
        governed_run.start(ctx, body(), check, launch_key=owner_paid.LAUNCH_KEY)
    reference.assert_called_once()
    boundary.assert_called_once()
    ctx.c.execute.assert_not_called()


def test_second_key_requires_the_completed_exact_first_run():
    from unittest.mock import Mock

    ctx = context()
    doc = {
        "run_id": "run-0042",
        "plan_sha256": owner_paid.PLAN_SHA256,
        "dry_run_manifest_sha256": owner_paid.REFERENCE_SHA256,
        "idempotency_key": owner_paid.LAUNCH_KEY,
        "suite": {"id": owner_paid.SUITE_ID, "sha256": owner_paid.SUITE_SHA256},
        "suite_scope": {"owner_task_binding_sha256": owner_paid.OWNER_BINDING_SHA256},
    }
    first = {
        "state": "running",
        "created_by": ctx.actor.id,
        "project_id": owner_paid.PROJECT_ID,
        "suite_version_id": owner_paid.SUITE_ID,
        "execution_mode": "live",
        "manifest": doc,
        "manifest_sha256": jcs_sha256(doc),
    }
    ctx.c = Mock()
    ctx.c.execute.return_value.fetchone.return_value = first
    with pytest.raises(GymError, match="first owner benchmark must be finished"):
        owner_paid.require_correlation(owner_paid.SECOND_LAUNCH_KEY, ctx)
    first["state"] = "completed"
    owner_paid.require_correlation(owner_paid.SECOND_LAUNCH_KEY, ctx)
    doc["idempotency_key"] = owner_paid.SECOND_LAUNCH_KEY
    assert owner_paid.is_live_scope(ctx.ws, doc)
    with pytest.raises(GymError, match="first owner benchmark must be finished"):
        owner_paid.require_correlation(owner_paid.SECOND_LAUNCH_KEY, ctx)
