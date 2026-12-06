from copy import deepcopy

import pytest

from anvil.rlgym.common import sha
from anvil.rlgym.runs.launch_watchdog import (
    LaunchWindowError,
    claim_window,
    observed_run,
    require_api_owner,
    verify_frozen_run,
)


@pytest.fixture
def launch():
    run = {
        "workspace_id": "test-workspace",
        "created_by": "test-operator",
        "suite_version_id": "test-suite",
        "budget_usd": 54,
        "attempts": 2,
        "episode_timeout_s": 600,
        "infra_retries": 2,
        "execution_mode": "live",
        "name": "Browser default",
    }
    manifest = {
        "suite": {"suite_sha256": "test-suite-digest"},
        "data_plan": {"case_ids": ["case-a", "case-b"]},
        "enterprise_metrics": {"profile": "test-profile"},
        "models": [
            {"config_sha256": "test-model-digest", "live": {"approval_id": "test-approval"}}
        ],
        "execution_mode": "live",
    }
    exposures = [
        {"case_id": "case-a", "prompt_id": "test-prompt", "attempt": 1},
        {"case_id": "case-a", "prompt_id": "test-prompt", "attempt": 2},
    ]
    plan = {
        "body": {
            "suite_version_id": "test-suite",
            "budget_usd": 54,
            "attempts": 2,
            "episode_timeout_min": 10,
            "infra_retries": 2,
            "name": "Window display label",
        },
        "suite_sha256": "test-suite-digest",
        "case_ids": ["case-a", "case-b"],
        "protocol_sha256": sha(manifest["enterprise_metrics"]),
        "model_config_sha256": "test-model-digest",
        "approval_id": "test-approval",
        "planned_safety": deepcopy(exposures),
    }
    return [run, {"manifest": manifest, "manifest_sha256": sha(manifest)}, exposures, 6, plan]


def verify(launch):
    return verify_frozen_run(*launch, workspace_id="test-workspace", operator_id="test-operator")


@pytest.mark.parametrize("label", ["Browser default", "Custom owner label", "Window display label"])
def test_display_name_is_informational(launch, label):
    launch[0]["name"] = label
    assert verify(launch) == launch[1]["manifest_sha256"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("workspace_id", "other-workspace"),
        ("created_by", "other-operator"),
        ("suite_version_id", "other-suite"),
        ("budget_usd", 55),
        ("attempts", 1),
        ("episode_timeout_s", 300),
        ("infra_retries", 3),
        ("execution_mode", "controlled_mock"),
    ],
)
def test_wrong_run_rejected_even_with_window_label(launch, field, value):
    launch[0]["name"] = launch[4]["body"]["name"]
    launch[0][field] = value
    with pytest.raises(LaunchWindowError):
        verify(launch)


@pytest.mark.parametrize(
    "field", ["suite_sha256", "protocol_sha256", "model_config_sha256", "approval_id", "case_ids"]
)
def test_wrong_frozen_pins_rejected(launch, field):
    launch[4][field] = ["case-b", "case-a"] if field == "case_ids" else "other-pin"
    with pytest.raises(LaunchWindowError):
        verify(launch)


def test_tampered_manifest_rejected(launch):
    launch[1]["manifest"]["unexpected"] = True
    with pytest.raises(LaunchWindowError, match="manifest"):
        verify(launch)


def test_wrong_safety_assignment_rejected(launch):
    launch[2][1]["case_id"] = "case-b"
    with pytest.raises(LaunchWindowError, match="Safety"):
        verify(launch)


def test_wrong_episode_count_rejected(launch):
    launch[3] = 5
    with pytest.raises(LaunchWindowError, match="episode count"):
        verify(launch)


def test_delayed_first_readback_and_repeated_snapshot(launch):
    run = launch[0]
    baseline = {"records": 8, "judge": 0}
    assert observed_run([], baseline, baseline) is None
    current = {"records": 9, "judge": 0}
    assert observed_run([run], baseline, current) is run
    assert observed_run([run], baseline, current) is run


@pytest.mark.parametrize(("rows", "records", "judges"), [([1, 2], 10, 0), ([], 9, 0), ([1], 9, 1)])
def test_conflicting_snapshot_rejected(rows, records, judges):
    with pytest.raises(LaunchWindowError):
        observed_run(rows, {"records": 8, "judge": 0}, {"records": records, "judge": judges})


@pytest.mark.parametrize(
    "current", [{"pid": 2, "started": "first"}, {"pid": 1, "started": "second"}]
)
def test_stale_watchdog_cannot_stop_replacement(current):
    owner = {"pid": 1, "started": "first"}
    require_api_owner(owner, owner)
    with pytest.raises(LaunchWindowError, match="ownership"):
        require_api_owner(current, owner)


def test_exclusive_window_releases_on_close(tmp_path):
    path = tmp_path / "launch.lock"
    with path.open("a+") as owner, path.open("a+") as contender:
        claim_window(owner)
        with pytest.raises(LaunchWindowError, match="different watchdog"):
            claim_window(contender)
    with path.open("a+") as owner:
        claim_window(owner)
