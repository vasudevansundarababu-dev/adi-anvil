"""Read-only launch checks for a local operator-owned watchdog."""

import fcntl

from anvil.rlgym.common import sha


class LaunchWindowError(RuntimeError):
    """The observed launch or API process does not belong to this window."""


def observed_run(rows, baseline, current):
    """Validate one consistent read snapshot before processing an admission."""
    if len(rows) > 1:
        raise LaunchWindowError("More than one launch after the pinned run baseline")
    if current["records"] != baseline["records"] + len(rows):
        raise LaunchWindowError("Run count diverged from the launch baseline")
    if current["judge"] != baseline["judge"]:
        raise LaunchWindowError("Unexpected live judge activity")
    return rows[0] if rows else None


def require_launch_identity(run, workspace_id, operator_id, suite_version_id):
    if str(run["workspace_id"]) != str(workspace_id) or str(run["created_by"]) != str(operator_id):
        raise LaunchWindowError("Unexpected workspace or creator")
    if str(run["suite_version_id"]) != str(suite_version_id):
        raise LaunchWindowError("Unexpected suite version")


def verify_frozen_run(
    run, frozen, safety_exposures, episode_count, plan, *, workspace_id, operator_id
):
    """Verify an admitted run using server-side readback from the same snapshot."""
    body = plan["body"]
    require_launch_identity(run, workspace_id, operator_id, body["suite_version_id"])
    if (run["budget_usd"], run["attempts"], run["episode_timeout_s"], run["infra_retries"]) != (
        body["budget_usd"],
        body["attempts"],
        body["episode_timeout_min"] * 60,
        body["infra_retries"],
    ):
        raise LaunchWindowError("Unexpected budget, attempts, timeout or retry policy")

    manifest = frozen["manifest"]
    digest = frozen["manifest_sha256"]
    if sha(manifest) != digest or manifest["suite"]["suite_sha256"] != plan["suite_sha256"]:
        raise LaunchWindowError("Unexpected frozen manifest or suite digest")
    if manifest["data_plan"]["case_ids"] != plan["case_ids"]:
        raise LaunchWindowError("Unexpected frozen case selection or order")
    if sha(manifest["enterprise_metrics"]) != plan["protocol_sha256"]:
        raise LaunchWindowError("Unexpected enterprise metric protocol")

    models = manifest["models"]
    if len(models) != 1:
        raise LaunchWindowError("Expected exactly one live model")
    model = models[0]
    if (
        model["config_sha256"] != plan["model_config_sha256"]
        or model["live"]["approval_id"] != plan["approval_id"]
    ):
        raise LaunchWindowError("Unexpected model configuration or live approval")
    if run["execution_mode"] != "live" or manifest["execution_mode"] != "live":
        raise LaunchWindowError("Unexpected execution mode")
    if safety_exposures != plan["planned_safety"]:
        raise LaunchWindowError("Unexpected Safety assignment")
    if episode_count != len(plan["case_ids"]) * body["attempts"] + len(plan["planned_safety"]):
        raise LaunchWindowError("Unexpected episode count")
    return digest


def require_api_owner(api, expected):
    if expected and (api["pid"], api["started"]) != (expected["pid"], expected["started"]):
        raise LaunchWindowError("API ownership changed; stale watchdog cannot stop this process")


def claim_window(lock):
    """Keep the operator lock open until the watchdog has restored the hold."""
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise LaunchWindowError("A different watchdog owns the local launch window") from exc
