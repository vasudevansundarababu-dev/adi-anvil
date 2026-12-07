"""Read and verify Studio's independently addressed v3 compile documents."""

import json
import re
from functools import lru_cache
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator
from psycopg.types.json import Jsonb
from pydantic import ValidationError
from referencing import Registry, Resource

from anvil.config import ROOT
from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, audit, require
from anvil.rlgym.enterprise_metrics import Profile
from anvil.rlgym.plugins.contract import jcs_sha256

_BUNDLE_IDENTITY_EXCLUSIONS = frozenset({"bundle_sha256", "metric_protocol_ref"})


@lru_cache(maxsize=1)
def _bundle_validator():
    root = ROOT / "contracts" / "studio-v3" / "schemas"
    names = ("compiled-bundle.v1", "validation-issue.v1", "common.v1")
    bundle, *references = [
        json.loads((root / f"{name}.schema.json").read_bytes()) for name in names
    ]
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in references
    )
    return Draft202012Validator(bundle, registry=registry)


def bundle_sha256(envelope):
    return jcs_sha256(
        {name: value for name, value in envelope.items() if name not in _BUNDLE_IDENTITY_EXCLUSIONS}
    )


def review_tables(row):
    envelope = row["envelope"]
    digest = row["bundle_sha256"]
    receipt = row["receipt"]
    require(
        digest == bundle_sha256(envelope) == receipt["bundle_sha256"],
        "HASH_MISMATCH",
        "Stored activation does not match the compiled bundle",
    )
    ref = envelope["readable_tables_ref"].rsplit("/", 1)[-1]
    tables = row["artifacts"].get(ref)
    require(
        tables and jcs_sha256(tables) == ref,
        "HASH_MISMATCH",
        "Compiled review tables failed verification",
    )
    return tables


def review_view(row):
    """Expose compiled check metadata for members without grader payloads."""
    envelope = row["envelope"]
    tables = review_tables(row)
    procedure = tables.get("authoring_procedure", {}).get("bindings", [])
    checks_meta = procedure or tables.get("fixture_replay", {}).get("checks", [])
    result_types = {check["id"]: check["result_type"] for check in checks_meta}
    path_parts = {}
    for path in envelope["path_configs"]:
        path_parts.setdefault(path["check_id"], []).append(path["part"])
    receipt = row["receipt"]
    return {
        **{
            key: receipt[key]
            for key in (
                "activation_id",
                "template_id",
                "version",
                "bundle_sha256",
                "template_sha256",
                "metric_protocol_ref",
                "state",
            )
        },
        "checks": [
            {key: issue[key] for key in ("ok", "path", "message") if key in issue}
            for issue in receipt["checks"]
        ],
        "template_key": envelope["template"]["key"],
        "criteria": [
            {
                "check_id": config["check_id"],
                "result_type": result_types.get(config["check_id"]),
                "kind": config["kind"],
                "kind_version": config["kind_version"],
                "path_parts": path_parts.get(config["check_id"], []),
            }
            for config in envelope["evaluator_configs"]
        ],
        "safety_gates": [
            {key: gate[key] for key in ("id", "text", "forbids", "when")}
            for gate in tables["safety_gates"]
        ],
    }


def pull(bundle_digest):
    """Fetch and verify the bundle and the separate metric protocol before import."""
    envelope = integrations.studio_compile_get("compiled-bundles", bundle_digest)
    error = next(_bundle_validator().iter_errors(envelope), None)
    if error is not None:
        raise GymError(
            "VALIDATION_FAILED",
            "Studio returned a compiled bundle that violates the pinned schema",
            {"path": error.json_path},
        )
    if bundle_sha256(envelope) != bundle_digest:
        raise GymError(
            "HASH_MISMATCH", "Studio compiled bundle does not match the requested digest"
        )

    protocol_digest = envelope["metric_protocol_ref"]["sha256"]
    document = integrations.studio_compile_get("metric-protocols", protocol_digest)
    try:
        profile = Profile.model_validate(document)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "Studio returned an invalid enterprise metric protocol"
        ) from None
    if jcs_sha256(document) != protocol_digest or profile.studio_evidence_sha256 != bundle_digest:
        raise GymError(
            "HASH_MISMATCH", "Studio metric protocol does not match its bundle and digest"
        )
    return envelope, document


_ARTIFACT_PATH = re.compile(r"/api/v1/compiled-bundle-artifacts/([0-9a-f]{64})")


def pull_artifacts(envelope):
    """Resolve refs only through the configured Studio service, and verify the bytes before use."""
    resources = [*envelope["gozen_graphs"], envelope["pddl_domain"]]
    resources.append({"ref": envelope["readable_tables_ref"]})
    artifacts = {}
    for ref in resources:
        match = _ARTIFACT_PATH.fullmatch(ref["ref"])
        require(match is not None, "VALIDATION_FAILED", "Invalid Studio artifact reference")
        digest = match.group(1)
        require(
            ref.get("sha256", digest) == digest, "HASH_MISMATCH", "Artifact ref differs from pin"
        )
        if digest not in artifacts:
            value = integrations.studio_compile_get("compiled-bundle-artifacts", digest)
            require(isinstance(value, dict), "VALIDATION_FAILED", "Expected a Studio JSON artifact")
            require(jcs_sha256(value) == digest, "HASH_MISMATCH", "Studio artifact digest mismatch")
            artifacts[digest] = value
    return artifacts


def activate(c, ws, actor, doc):
    """Persist a Studio v3 activation and its verified components in the request transaction."""
    try:
        source_id = str(UUID(doc["template_version_id"]))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise GymError("VALIDATION_FAILED", "A Studio template version UUID is required") from None
    digest = doc.get("bundle_sha256")
    envelope, protocol = pull(digest)
    template = envelope["template"]
    ref = envelope["metric_protocol_ref"]
    require(doc.get("metric_protocol_ref") == ref, "HASH_MISMATCH", "Activation protocol differs")
    require(
        doc.get("template_sha256") == template["sha256"], "HASH_MISMATCH", "Template digest differs"
    )
    require(
        doc.get("key") == template["key"] and doc.get("version") == template["version"],
        "HASH_MISMATCH",
        "Studio template key or version differs",
    )
    tid, version = doc.get("template_id"), doc["version"]
    require(
        isinstance(tid, str) and bool(tid) and type(version) is int and version > 0,
        "VALIDATION_FAILED",
        "Expected a template ID and positive version",
    )
    artifacts = pull_artifacts(envelope)
    issues = envelope["release_gate_results"]
    receipt = {
        "activation_id": str(uuid4()),
        "template_version_id": source_id,
        "template_id": tid,
        "version": version,
        "template_sha256": template["sha256"],
        "bundle_sha256": digest,
        "metric_protocol_ref": ref,
        "state": "blocked" if any(issue["blocking"] for issue in issues) else "active",
        "checks": [{"ok": not issue["blocking"], **issue} for issue in issues],
    }
    row = c.execute(
        """INSERT INTO catalog.compiled_bundles(workspace_id,activation_id,template_id,version,
               template_version_id,bundle_sha256,protocol_sha256,envelope,protocol,artifacts,receipt)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT DO NOTHING RETURNING receipt""",
        (
            ws,
            receipt["activation_id"],
            tid,
            version,
            source_id,
            digest,
            ref["sha256"],
            Jsonb(envelope),
            Jsonb(protocol),
            Jsonb(artifacts),
            Jsonb(receipt),
        ),
    ).fetchone()
    if row:
        audit(
            c,
            ws,
            actor,
            "template.compiled_bundle_received",
            receipt["activation_id"],
            details={"bundle_sha256": digest, "protocol_sha256": ref["sha256"]},
        )
        return {**row["receipt"], "created": True}
    existing = c.execute(
        """SELECT receipt FROM catalog.compiled_bundles WHERE workspace_id=%s
             AND template_id=%s AND version=%s AND template_version_id=%s
             AND bundle_sha256=%s AND protocol_sha256=%s""",
        (ws, tid, version, source_id, digest, ref["sha256"]),
    ).fetchone()
    require(existing, "CONFLICT", "This template version already has a different compile binding")
    return {**existing["receipt"], "created": False}


def variant_counts(tables, selected_case_ids):
    """Count explicit compiled cohorts within the run's case scope, without exposing seed IDs."""
    declarations = tables.get("variant_cohorts")
    if declarations is None:
        return None
    categories = ("original", "renamed", "withheld", "injection")
    require(
        isinstance(declarations, dict) and set(declarations) == set(categories),
        "VALIDATION_FAILED",
        "Compiled variant declarations are incomplete",
    )
    cohort_cases = {}
    named_seeds = {}
    for category in categories:
        rows = declarations[category]
        require(
            isinstance(rows, list)
            and all(
                isinstance(row, dict)
                and set(row) == {"case_id", "seed_id"}
                and all(isinstance(value, str) and value for value in row.values())
                for row in rows
            ),
            "VALIDATION_FAILED",
            "Compiled variant declaration has an invalid case or seed identity",
        )
        by_case = {row["case_id"]: row["seed_id"] for row in rows}
        require(
            len(by_case) == len(rows),
            "VALIDATION_FAILED",
            "Duplicate case in a compiled variant cohort",
        )
        cohort_cases[category] = set(by_case)
        if category in {"original", "renamed"}:
            named_seeds.update(by_case)
        else:
            require(
                all(named_seeds.get(case_id) == seed for case_id, seed in by_case.items()),
                "HASH_MISMATCH",
                "Variant flags disagree with the compiled naming cohort",
            )
    require(
        not cohort_cases["original"].intersection(cohort_cases["renamed"]),
        "VALIDATION_FAILED",
        "Compiled naming cohorts overlap",
    )
    selected = set(selected_case_ids)
    require(
        selected <= set(named_seeds),
        "VALIDATION_FAILED",
        "Compiled variant cohorts do not cover the selected cases",
    )
    return {key: len(selected.intersection(cases)) for key, cases in cohort_cases.items()}
