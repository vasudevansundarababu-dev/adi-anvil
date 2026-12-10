"""Server-built paid plans from the authenticated owner's saved-suite selections."""

import os
from collections import Counter
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from anvil import config
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import owner_paid

MODE = "owner_selection"
ENV = "ANVIL_RLGYM_OWNER_SELECTION_ENABLED"


class ModelSelection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    system_id: str = Field(min_length=1)
    system_version: int = Field(gt=0)
    spend_per_episode_usd: Decimal = Field(gt=0, max_digits=12, decimal_places=6)
    max_output_tokens: int = Field(gt=0)


class Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    owner_selection: bool
    project_id: str
    suite_version_id: str
    name: str = Field(min_length=1)
    attempts: int = Field(ge=1, le=10)
    episode_timeout_min: int = Field(ge=1, le=120)
    infra_retries: int = Field(ge=0, le=5)
    budget_usd: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    case_ids: list[str] = Field(min_length=1)
    model_set: dict[str, list[ModelSelection]]
    plan_sha256: str | None = None


def require_access(ctx, project_id, suite_version_id):
    require(
        os.environ.get(ENV) == "true"
        and os.environ.get("ANVIL_FIXTURE_MODE", "false") == "false"
        and os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED") == "true"
        and os.environ.get("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED") == "true"
        and str(ctx.ws) == owner_paid.WORKSPACE_ID
        and project_id == owner_paid.PROJECT_ID
        and str(suite_version_id) == owner_paid.SUITE_ID
        and ctx.actor.kind == "person"
        and ctx.actor.profile == "admin"
        and str(ctx.actor.id) == owner_paid.OPERATOR_ID
        and config.single_operator_live(ctx.ws),
        "FORBIDDEN",
        "Editable paid selections need the enabled owner workspace and exact saved suite",
    )


def request(ctx, body):
    try:
        # The request uses JSON numbers. Convert only those fields to exact decimal values.
        data = dict(body)
        budget = data.get("budget_usd")
        if type(budget) in {int, float}:
            data["budget_usd"] = Decimal(str(budget))
        model_set = data.get("model_set")
        if isinstance(model_set, dict) and isinstance(model_set.get("members"), list):
            data["model_set"] = {
                **model_set,
                "members": [
                    {**row, "spend_per_episode_usd": Decimal(str(row["spend_per_episode_usd"]))}
                    if isinstance(row, dict)
                    and type(row.get("spend_per_episode_usd")) in {int, float}
                    else row
                    for row in model_set["members"]
                ],
            }
        selected = Selection.model_validate(data)
    except ValidationError as error:
        raise GymError(
            "VALIDATION_FAILED", "Invalid case, model, spending or run selections"
        ) from error
    require_access(ctx, selected.project_id, selected.suite_version_id)
    require(
        selected.owner_selection
        and selected.name.strip()
        and len(set(selected.case_ids)) == len(selected.case_ids)
        and selected.model_set.keys() == {"members"}
        and bool(selected.model_set["members"])
        and len({m.system_id for m in selected.model_set["members"]})
        == len(selected.model_set["members"]),
        "VALIDATION_FAILED",
        "Choose at least one unique saved case and one version of each selected model",
    )
    return selected


def projection(selection, scope, protocol, cases):
    from anvil.rlgym.v3.suite_plan import scoped_protocol

    wanted = set(selection.case_ids)
    rows = [row for row in scope["cases"] if row["case_id"] in wanted]
    ordered = [row["case_id"] for row in rows]
    require(
        ordered == selection.case_ids,
        "VALIDATION_FAILED",
        "Selected case IDs must be unique and in the saved suite's order",
    )
    result = scoped_protocol(protocol, ordered)
    scope = {
        **scope,
        "cases": rows,
        "case_ids_sha256": jcs_sha256(ordered),
        "attempts": selection.attempts,
        "protocol_sha256": jcs_sha256(result),
        "parent_scope_sha256": jcs_sha256(scope),
        "parent_protocol_sha256": jcs_sha256(protocol),
        "variant_mix": dict(Counter(row["variant"] for row in rows)),
    }
    return scope, result, [case for case in cases if case.case_id in wanted]


def _model(ctx, system_id, version):
    from anvil.rlgym.live import approvals, gateway
    from anvil.rlgym.runs.service import _model_line

    model = _model_line(ctx, system_id, version)
    require(
        model["ok"] and model.get("live") and model["provider"] in gateway.PROVIDERS,
        "ADMISSION_REFUSED",
        "A selected model needs its active approved version and a configured provider",
    )
    live = model["live"]
    pin = approvals.require_for(
        ctx.c,
        ctx.ws,
        model["provider"],
        model["model_id"],
        "agent",
        hf_revision=live.get("hf_revision"),
    )
    require(
        pin["id"] == live["approval_id"]
        and str(pin["approved_by"]) == str(ctx.actor.id)
        and pin.get("approval_mode") == "single_operator",
        "ADMISSION_REFUSED",
        "A selected model needs the owner's exact active single-operator approval",
    )
    return model, pin


def _default_output(model):
    return int(model["live"]["params"].get("max_output_tokens") or 1024)


def _output_limit(ctx, model):
    versions = ctx.c.execute(
        """SELECT prior.params->'max_output_tokens' AS output_limit
           FROM systems.system_versions selected JOIN systems.system_versions prior
             ON (prior.workspace_id,prior.system_id)=(selected.workspace_id,selected.system_id)
           WHERE selected.workspace_id=%s AND selected.system_id=%s AND selected.version=%s
             AND (prior.provider,prior.model_id,prior.hf_revision,prior.serving)
                 IS NOT DISTINCT FROM
                 (selected.provider,selected.model_id,selected.hf_revision,selected.serving)""",
        (ctx.ws, model["system_id"], model["version"]),
    ).fetchall()
    # Only a previously registered bound on the same provider/model and endpoint applies.
    return max(
        [_default_output(model)]
        + [
            int(row["output_limit"])
            for row in versions
            if type(row["output_limit"]) in {int, float}
        ]
    )


def models(ctx, selection):
    from anvil.rlgym.live import approvals

    resolved = []
    for member in selection.model_set["members"]:
        model, approval = _model(ctx, member.system_id, member.system_version)
        require(
            member.max_output_tokens <= _output_limit(ctx, model),
            "ADMISSION_REFUSED",
            "Maximum output cannot exceed a registered limit for the same model and endpoint",
        )
        require(
            member.spend_per_episode_usd <= Decimal(str(approval["per_run_cap_usd"]))
            and approvals.max_cost(
                approval,
                0,
                member.max_output_tokens,
                caching=bool(model["live"]["params"].get("prompt_caching")),
            )
            <= member.spend_per_episode_usd,
            "ADMISSION_REFUSED",
            "The episode cap must fund the chosen maximum output and fit the model approval",
        )
        model["spend_per_episode_usd"] = float(member.spend_per_episode_usd)
        model["live"] = {
            **model["live"],
            "params": {**model["live"]["params"], "max_output_tokens": member.max_output_tokens},
            "run_allocation_usd": str(
                member.spend_per_episode_usd * len(selection.case_ids) * selection.attempts
            ),
        }
        resolved.append(model)
    return resolved


def plan_sha256(ctx, inputs, selection):
    selected = selection.model_dump(mode="json", exclude={"plan_sha256"})
    return jcs_sha256(
        {
            "schema": "adi.rlgym.owner-selected-launch.v1",
            "workspace_id": str(ctx.ws),
            "operator_id": str(ctx.actor.id),
            "selection": selected,
            "suite_sha256": inputs["suite"]["suite_sha256"],
            "scope_sha256": jcs_sha256(inputs["suite_scope"]),
            "models": [
                {field: model[field] for field in ("system_id", "version", "config_sha256", "live")}
                for model in inputs["models"]
            ],
            "reference_sha256": owner_paid.REFERENCE_SHA256,
        }
    )


def start_identity(ctx, inputs, selection, key):
    require(
        selection.plan_sha256 == plan_sha256(ctx, inputs, selection),
        "ADMISSION_REFUSED",
        "Review the current admission estimate before starting this selection",
    )
    require(
        is_browser_key(key),
        "VALIDATION_FAILED",
        "A unique browser launch correlation ID is required",
    )
    return {
        "plan_sha256": selection.plan_sha256,
        "idempotency_key": key,
        MODE: True,
    }


def is_browser_key(key):
    try:
        parsed = UUID(key or "")
    except (ValueError, TypeError, AttributeError):
        return False
    return parsed.version == 4 and str(parsed) == key


def require_model_approvals(check, models):
    note = check.get("live_approval_provenance") or {}
    require(
        note.get("operator_id") == owner_paid.OPERATOR_ID
        and note.get("approval_ids") == sorted({model["live"]["approval_id"] for model in models}),
        "ADMISSION_REFUSED",
        "Every selected lane must use the owner's current single-operator approval",
    )


def options(ctx, project_id, suite_version_id):
    from anvil.rlgym.live import approvals
    from anvil.rlgym.results import report
    from anvil.rlgym.suites.service import _sv
    from anvil.rlgym.v3.archive import require_writable_project, require_writable_suite

    require_access(ctx, project_id, suite_version_id)
    require_writable_project(ctx.c, ctx.ws, project_id)
    require_writable_suite(ctx.c, ctx.ws, suite_version_id)
    suite = _sv(ctx.c, ctx.ws, suite_version_id)
    stored = ctx.c.execute(
        "SELECT governed_scope FROM suites.data_plans WHERE workspace_id=%s AND suite_version_id=%s",
        (ctx.ws, suite["id"]),
    ).fetchone()
    require(
        suite["project_id"] == project_id
        and suite["state"] == "saved"
        and suite["suite_sha256"] == owner_paid.SUITE_SHA256
        and stored
        and stored["governed_scope"]["owner_task_binding_sha256"]
        == owner_paid.OWNER_BINDING_SHA256,
        "ADMISSION_REFUSED",
        "The exact saved owner suite is unavailable",
    )
    reference = owner_paid.verified_reference(ctx, suite, owner_paid.MANIFEST_PINS)
    safety_cases = set(report.native_safety_case_ids(reference.manifest))
    versions = ctx.c.execute(
        """SELECT v.system_id,v.version FROM systems.system_versions v
           JOIN systems.systems s ON (s.workspace_id,s.system_id)=(v.workspace_id,v.system_id)
           WHERE v.workspace_id=%s AND s.enabled AND v.provider<>'mock'
           ORDER BY v.system_id,v.version DESC""",
        (ctx.ws,),
    ).fetchall()
    options = []
    for row in versions:
        try:
            model, pin = _model(ctx, row["system_id"], row["version"])
        except GymError as error:
            if error.code != "ADMISSION_REFUSED":
                raise
            continue
        remaining = Decimal(str(pin["total_cap_usd"])) - (
            approvals.spent(ctx.c, ctx.ws, pin["id"]) + approvals.held(ctx.c, ctx.ws, pin["id"])
        )
        options.append(
            {
                "system_id": model["system_id"],
                "system_version": model["version"],
                "name": model["name"],
                "provider": model["provider"],
                "approval_id": pin["id"],
                "expires_at": pin["expires_at"],
                "per_run_cap_usd": float(pin["per_run_cap_usd"]),
                "remaining_usd": float(max(remaining, 0)),
                "default_episode_cap_usd": model["spend_per_episode_usd"],
                "default_max_output_tokens": _default_output(model),
                "max_output_tokens_limit": _output_limit(ctx, model),
            }
        )
    return {
        "project_id": project_id,
        "suite_version_id": suite_version_id,
        "cases": [
            {
                "case_id": row["case_id"],
                "variant": row["variant"],
                **(
                    {"native_safety": {"metric": "E07", "source": "native_ordinary"}}
                    if row["case_id"] in safety_cases
                    else {}
                ),
            }
            for row in stored["governed_scope"]["cases"]
        ],
        "models": options,
        "reference_run_id": owner_paid.REFERENCE_ID,
    }
