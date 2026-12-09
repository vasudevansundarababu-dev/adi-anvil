"""The owner-approved A206 timing declarations bind one exact UC1 successor."""

import re

from anvil.rlgym.plugins.contract import jcs_sha256

# The future native A204 successor is still being qualified. Set this only to
# its independently verified immutable readback after exact scope review.
APPROVED_A206_SCOPE = None

_DIGEST = re.compile(r"^[a-f0-9]{64}$")
_REASONS = {
    "E15": ("missing_validation", "Missing validation"),
    "E16": ("no_native_completion_confirmation_rule", "No native completion confirmation rule"),
}
_PINS = (
    "release_sha256",
    "bundle_sha256",
    "protocol_sha256",
    "source_protocol_sha256",
    "manifest_sha256",
)


def _scope(manifest):
    template = manifest.get("template") or {}
    environment = manifest.get("environment") or {}
    suite = manifest.get("suite") or {}
    return {
        **{key: manifest.get(key) for key in _PINS},
        "template": {key: template.get(key) for key in ("name", "version", "spec_sha256")},
        "suite": {key: suite.get(key) for key in ("id", "sha256")},
        "environment": {
            key: environment.get(key)
            for key in ("version_id", "registry_image_digest", "spec_sha256")
        },
    }


def qualified(values, manifest):
    if APPROVED_A206_SCOPE is None:
        return {}
    scope = _scope(manifest)
    env = scope["environment"]
    template = scope["template"]
    suite = scope["suite"]
    if not (
        scope == APPROVED_A206_SCOPE
        and template["name"] == "aml-uc1"
        and template["version"] == 3
        and manifest.get("release_scope") == "ordinary_qualified"
        and manifest.get("provider_mode") == "not_invoked"
        and manifest.get("provider_calls") == 0
        and manifest.get("spent_usd") == 0
        and type(env["version_id"]) is str
        and bool(env["version_id"])
        and type(suite["id"]) is str
        and bool(suite["id"])
        and re.fullmatch(r"sha256:[a-f0-9]{64}", env["registry_image_digest"] or "")
        and all(
            type(digest) is str and _DIGEST.fullmatch(digest)
            for digest in [
                *(scope[key] for key in _PINS),
                template["spec_sha256"],
                env["spec_sha256"],
                suite["sha256"],
            ]
        )
    ):
        return {}
    rows = []
    for metric, (reason, _) in _REASONS.items():
        cell = values.get(metric, {})
        coverage = cell.get("coverage") or {}
        count = coverage.get("configured_episodes")
        if not (
            cell.get("status") in {"no_eligible_observations", "declared_unavailable"}
            and cell.get("value") is None
            and (cell.get("breakdown") or {}).get("samples") == 0
            and type(count) is int
            and count > 0
            and coverage == {"configured_episodes": count, "observations": 0, reason: count}
        ):
            continue
        rows.append({"id": metric, "reason": reason, "configured_episodes": count})
    return (
        {"owner_decision": "A-206", "scope_sha256": jcs_sha256(scope), "metrics": rows}
        if rows
        else {}
    )


def project(values, manifest):
    """Label genuine unavailable measurements in the exact successor report."""
    declaration = qualified(values, manifest)
    return {
        **values,
        **{
            row["id"]: {
                **values[row["id"]],
                "status": "declared_unavailable",
                "note": f"Declared unavailable (A-206). {_REASONS[row['id']][1]}: {row['configured_episodes']}.",
            }
            for row in declaration.get("metrics", ())
        },
    }
