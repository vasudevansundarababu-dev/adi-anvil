"""Read and verify Studio's independently addressed v3 compile documents."""

import json
from functools import lru_cache

from jsonschema import Draft202012Validator
from pydantic import ValidationError
from referencing import Registry, Resource

from anvil.config import ROOT
from anvil.rlgym import integrations
from anvil.rlgym.common import GymError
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
