"""Immutable copies of Studio releases used only by the grading reader."""

import re
from dataclasses import dataclass
from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import registry
from anvil.rlgym.common import GymError, require, system_scope
from anvil.rlgym.integrations import STUB_STUDIO, registry_get
from anvil.rlgym.plugins.contract import jcs_sha256

REF = re.compile(r"([a-zA-Z0-9_-]+)@([1-9][0-9]{0,15})")
DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class ReleasedModel:
    ref: str
    sha256: str
    model: dict

    @property
    def pin(self):
        return {"ref": self.ref, "sha256": self.sha256}


def verified(ref, sha256, model):
    match = REF.fullmatch(ref) if isinstance(ref, str) else None
    require(
        match and isinstance(sha256, str) and DIGEST.fullmatch(sha256)
        and isinstance(model, dict) and type(model.get("version")) is int
        and model.get("model_id") == match[1] and model["version"] == int(match[2])
        and isinstance(model.get("entities"), list),
        "VALIDATION_FAILED", "Studio's grading link model identity is invalid",
    )
    try:
        matched = jcs_sha256(model) == sha256
    except (TypeError, ValueError):
        matched = False
    require(matched, "HASH_MISMATCH", "Studio's grading link model digest does not match")
    return ReleasedModel(ref, sha256, model)


def receive(event, key):
    """Called only after the existing Studio webhook signature has been checked."""
    reg = registry.registry_id()
    require(event.get("source") == "studio" and reg != STUB_STUDIO,
            "CONFLICT", "The RL Gym is not following this Studio registry")
    try:
        event_id = str(UUID(event["id"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        event_id = None
    body = event.get("canonical_model")
    require(event_id and key == f"registry:{event_id}" and isinstance(body, dict)
            and set(body) == {"ref", "sha256", "model"} and event.get("subject") == body["ref"],
            "VALIDATION_FAILED", "The released grading link model needs its subject and registry event key")
    released = verified(body["ref"], body["sha256"], body["model"])
    with system_scope() as c:
        c.execute(
            """INSERT INTO catalog.grading_link_models (registry, ref, model_id, version, sha256, model)
               VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (reg, released.ref, released.model["model_id"], released.model["version"],
             released.sha256, Jsonb(released.model)),
        )
        row = c.execute(
            "SELECT sha256 FROM catalog.grading_link_models WHERE registry=%s AND ref=%s", (reg, released.ref),
        ).fetchone()
        require(row and row["sha256"] == released.sha256, "CONFLICT",
                "This released grading link model already has a different digest")
        c.execute(
            """INSERT INTO catalog.grading_link_model_events (registry, id, ref)
               VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (reg, event_id, released.ref),
        )
        event_row = c.execute(
            "SELECT ref FROM catalog.grading_link_model_events WHERE registry=%s AND id=%s", (reg, event_id),
        ).fetchone()
        require(event_row and event_row["ref"] == released.ref, "CONFLICT",
                "This registry event already names a different grading link model")
    return {"sha256": released.sha256}


def for_bank(c, bank):
    """Choose once per check, from the followed registry and bank's model family."""
    match = REF.fullmatch(bank.get("model_ref") or "")
    require(match, "CONTENT_BLOCKED", "The pinned bank does not name a model family")
    reg = registry.registry_id()
    row = c.execute(
        """SELECT ref, sha256, model FROM catalog.grading_link_models
           WHERE registry=%s AND model_id=%s AND version >= %s ORDER BY version DESC LIMIT 1""",
        (reg, match[1], int(match[2])),
    ).fetchone()
    require(row, "CONTENT_BLOCKED", "Studio has not delivered a released grading link model for this bank")
    try:
        return verified(row["ref"], row["sha256"], row["model"])
    except GymError as error:
        if error.code not in {"HASH_MISMATCH", "VALIDATION_FAILED"}:
            raise
        return fetch_exact(row["ref"], row["sha256"], reg)


def fetch_exact(ref, sha256, reg):
    """Safety net for a known pin when its local artifact is unavailable."""
    require(isinstance(ref, str) and REF.fullmatch(ref) and isinstance(sha256, str) and DIGEST.fullmatch(sha256),
            "HASH_MISMATCH", "The stored grading link model pin is invalid")
    body = registry_get(f"/v4/canonical-models/{ref}", params={"sha256": sha256}, base=reg)
    require(isinstance(body, dict) and body.get("ref") == ref and body.get("sha256") == sha256,
            "HASH_MISMATCH", "Studio returned a different grading link model pin")
    return verified(ref, sha256, body.get("model"))
