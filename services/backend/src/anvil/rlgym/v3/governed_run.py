"""Normal v3 run dispatch. A governed project never enters the legacy launcher."""

from anvil.rlgym.common import GymError, require
from anvil.rlgym.projects.service import project_compilation
from anvil.rlgym.v3.compiled_bundle import review_tables


def fixture_approved(document):
    """These flags only come from authenticated, digest-verified Studio and Authoring evidence."""
    return (
        document.get("approver_kind") == "fixture"
        or document.get("synthetic_control") is True
        or (document.get("dry_run") or {}).get("synthetic_control") is True
        or (document.get("environment_action_bindings") or {}).get("synthetic_control") is True
        or ((document.get("coverage_approvals") or {}).get("approver") or {}).get("approver_kind")
        == "fixture"
        or ((document.get("release_approval") or {}).get("approver") or {}).get("approver_kind")
        == "fixture"
        or any(row.get("approver_kind") == "fixture" for row in document.get("approvals", ()))
    )


def proposed_model(document):
    release = document.get("v3_release_inputs") or {}
    approved = release.get("canonical_model") or document.get("canonical_model") or {}
    return approved.get("status") == "proposed"


def _check(ok, detail, inputs=None):
    return {
        "passed": ok,
        "items": [
            {"key": "governed_v3", "ok": ok, "label": "Qualified v3 binding", "detail": detail}
        ],
        "_governed": inputs,
    }


def admission(ctx, project, body):
    cfg = project["config"]
    activation = project_compilation(ctx.c, ctx.ws, project)
    if not activation or activation["receipt"]["state"] != "active":
        return _check(False, "No exact active Studio bundle is installed for this project")
    try:
        tables = review_tables(activation)
    except GymError as error:
        return _check(False, error.message)
    provenance = cfg.get("authoring_export") or {}
    if any(proposed_model(doc) for doc in (tables, activation["receipt"], provenance)):
        return _check(False, "A proposed Studio canonical model can run only through dry_run")
    if any(fixture_approved(doc) for doc in (cfg, tables, activation["receipt"], provenance)):
        return _check(False, "Fixture-approved v3 inputs can run only through dry_run")
    if (
        not provenance
        or provenance.get("template", {}).get("bundle_sha256") != activation["bundle_sha256"]
    ):
        return _check(False, "The current Authoring export is not pinned to this Studio bundle")
    return _check(
        False,
        "The governed worker has no qualified per-case plan and reset bindings for this suite",
    )


def start(ctx, body, check):
    require(
        check["passed"] and check["_governed"],
        "ADMISSION_REFUSED",
        "Normal v3 admission refused",
        items=[item for item in check["items"] if not item["ok"]],
    )
    raise GymError("ADMISSION_REFUSED", "No qualified governed worker inputs are available")
