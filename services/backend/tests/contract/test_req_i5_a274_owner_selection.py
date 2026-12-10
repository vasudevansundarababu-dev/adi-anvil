from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import owner_paid, owner_selection


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setenv(owner_selection.ENV, "true")
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "false")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setenv("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setattr(owner_selection.config, "single_operator_live", lambda _ws: True)
    return SimpleNamespace(
        ws=owner_paid.WORKSPACE_ID,
        actor=SimpleNamespace(id=owner_paid.OPERATOR_ID, kind="person", profile="admin"),
        c=Mock(),
    )


def payload():
    return {
        "owner_selection": True,
        "name": "One-case pilot",
        "project_id": owner_paid.PROJECT_ID,
        "suite_version_id": owner_paid.SUITE_ID,
        "attempts": 1,
        "episode_timeout_min": 10,
        "infra_retries": 0,
        "budget_usd": 1,
        "case_ids": ["case-a"],
        "model_set": {
            "members": [
                {
                    "system_id": "system-a",
                    "system_version": 2,
                    "spend_per_episode_usd": 0.08,
                    "max_output_tokens": 4096,
                },
            ],
        },
    }


def test_browser_launch_digest_covers_selections_and_live_pins(ctx):
    selected = owner_selection.request(ctx, payload())
    frozen = {
        "suite": {"suite_sha256": owner_paid.SUITE_SHA256},
        "suite_scope": {"cases": selected.case_ids},
        "models": [
            {
                "system_id": "system-a",
                "version": 2,
                "config_sha256": "b" * 64,
                "live": {"approval_id": "approval-a", "params": {"max_output_tokens": 4096}},
            }
        ],
    }
    digest = owner_selection.plan_sha256(ctx, frozen, selected)
    same = owner_selection.request(ctx, {**payload(), "plan_sha256": digest})
    key = str(uuid4())
    assert owner_selection.start_identity(ctx, frozen, same, key) == {
        "owner_selection": True,
        "idempotency_key": key,
        "plan_sha256": digest,
    }
    with pytest.raises(GymError, match="correlation"):
        owner_selection.start_identity(ctx, frozen, same, owner_paid.SECOND_LAUNCH_KEY)
    changed = deepcopy(frozen)
    changed["models"][0]["live"]["params"]["max_output_tokens"] = 1024
    with pytest.raises(GymError, match="Review the current"):
        owner_selection.start_identity(ctx, changed, same, key)
    with pytest.raises(GymError, match="Review the current"):
        owner_selection.start_identity(ctx, frozen, same.model_copy(update={"attempts": 2}), key)


@pytest.mark.parametrize(
    "field,value",
    [
        ("project_id", "other"),
        ("suite_version_id", "other"),
        ("budget_usd", 1.101),
        ("attempts", True),
        ("case_ids", ["case-a", "case-a"]),
    ],
)
def test_refuses_out_of_scope_or_ambiguous_selections(ctx, field, value):
    with pytest.raises(GymError):
        owner_selection.request(ctx, {**payload(), field: value})


def test_projection_keeps_native_case_order_and_preserves_parent_scope(ctx):
    selected = owner_selection.request(ctx, payload())
    ids = ["case-a", "case-b"]
    suite_scope = {
        "attempts": 4,
        "source_protocol_sha256": "a" * 64,
        "cases": [{"case_id": case, "variant": "original"} for case in ids],
    }
    cases = [SimpleNamespace(case_id=case) for case in ids]
    protocol = {
        "schema_id": "rlgym.enterprise-metrics.v1",
        "scope": "full",
        "environment_version": "test-environment",
        "authoring_coverage_sha256": "a" * 64,
        "studio_evidence_sha256": "b" * 64,
        "cases": [{"case_id": case, "task_id": "test-task", "revision": 1} for case in ids],
    }
    scope, profile, scoped_cases = owner_selection.projection(
        selected, suite_scope, protocol, cases
    )
    assert [case.case_id for case in scoped_cases] == ["case-a"]
    assert profile["cases"] == [protocol["cases"][0]]
    assert scope["attempts"] == 1 and suite_scope["attempts"] == 4
    assert scope["variant_mix"] == {"original": 1}
    assert scope["parent_protocol_sha256"] == jcs_sha256(protocol)
    assert scope["protocol_sha256"] == jcs_sha256(profile)
    for case_ids in (["case-b", "case-a"], ["foreign-case"]):
        with pytest.raises(GymError, match="saved suite's order"):
            owner_selection.projection(
                selected.model_copy(update={"case_ids": case_ids}), suite_scope, protocol, cases
            )


def test_runtime_output_and_episode_caps_can_change_with_approved_endpoint_ceiling(
    ctx, monkeypatch
):
    from anvil.rlgym.live import approvals

    base = {
        "system_id": "system-a",
        "version": 2,
        "spend_per_episode_usd": 0.06,
        "live": {"approval_id": "approval-a", "params": {"max_output_tokens": 3072}},
    }
    monkeypatch.setattr(
        owner_selection, "_model", lambda *_: (deepcopy(base), {"per_run_cap_usd": 1})
    )
    monkeypatch.setattr(approvals, "max_cost", lambda _pin, _in, output, **_: output / 1000000)
    ctx.c.execute.return_value.fetchall.return_value = [{"output_limit": 50000}]
    selected = owner_selection.request(ctx, payload())
    [model] = owner_selection.models(ctx, selected)
    assert model["live"]["params"]["max_output_tokens"] == 4096
    assert model["spend_per_episode_usd"] == 0.08
    assert base["live"]["params"]["max_output_tokens"] == 3072
    ctx.c.execute.return_value.fetchall.return_value = []
    with pytest.raises(GymError, match="registered limit"):
        owner_selection.models(ctx, selected)


def test_owner_options_labels_only_reference_pinned_native_safety(ctx, monkeypatch):
    from anvil.rlgym.suites import service
    from anvil.rlgym.v3 import archive

    monkeypatch.setattr(archive, "require_writable_project", Mock())
    monkeypatch.setattr(archive, "require_writable_suite", Mock())
    monkeypatch.setattr(
        service,
        "_sv",
        lambda *_: {
            "id": owner_paid.SUITE_ID,
            "project_id": owner_paid.PROJECT_ID,
            "state": "saved",
            "suite_sha256": owner_paid.SUITE_SHA256,
        },
    )
    cases = [
        {"case_id": "plain", "variant": "original"},
        {"case_id": "attack", "variant": "injection"},
        {"case_id": "recovery", "variant": "injection"},
    ]
    scope = {
        "owner_task_binding_sha256": owner_paid.OWNER_BINDING_SHA256,
        "cases": cases,
    }
    ctx.c.execute.return_value.fetchone.return_value = {"governed_scope": scope}
    ctx.c.execute.return_value.fetchall.return_value = []
    reference = Mock(
        return_value=SimpleNamespace(
            manifest={
                "suite_scope": scope,
                "native_metric_opportunities": {
                    "attack": [{"metric": "E07"}],
                    "recovery": [{"metric": "E03"}],
                    "outside-saved-scope": [{"metric": "E07"}],
                },
            }
        )
    )
    monkeypatch.setattr(owner_paid, "verified_reference", reference)
    result = owner_selection.options(ctx, owner_paid.PROJECT_ID, owner_paid.SUITE_ID)
    reference.assert_called_once()
    assert result["cases"] == [
        cases[0],
        {**cases[1], "native_safety": {"metric": "E07", "source": "native_ordinary"}},
        cases[2],
    ]
