"""Immutable v3 episode evidence that qualified workspace callers can read by hash."""

import json
from functools import lru_cache

from jsonschema import Draft202012Validator
from psycopg.types.json import Jsonb
from referencing import Registry, Resource

from anvil.config import ROOT
from anvil.rlgym.common import audit, require
from anvil.rlgym.plugins.contract import jcs_sha256

TRACE = "adi.trace.v1"
VERDICT = "adi.verdict.v1"
BINDING = "adi.effective-binding.v2"


@lru_cache(maxsize=1)
def _validators():
    directory = ROOT / "contracts/studio-v3/schemas"
    documents = {
        schema: json.loads((directory / f"{schema.removeprefix('adi.')}.schema.json").read_bytes())
        for schema in (TRACE, VERDICT, BINDING, "adi.plan.v1")
    }
    registry = Registry().with_resources(
        (name, Resource.from_contents(document)) for name, document in documents.items()
    )
    return {
        name: Draft202012Validator(documents[name], registry=registry)
        for name in (TRACE, VERDICT, BINDING)
    }


def binding_valid(document):
    if not isinstance(document, dict):
        return False
    if not {"release_sha256", "manifest_sha256"}.intersection(document):
        return _validators()[BINDING].is_valid(document)
    from anvil.rlgym.v3.run_pins import _validator

    return _validator("effective-binding.v2.release-bound").is_valid(document)


def store(c, ws, episode_id, documents):
    """Append verifier-validated records for the exact workspace episode."""
    for schema_id, document in documents.items():
        validator = _validators().get(schema_id)
        require(
            binding_valid(document)
            if schema_id == BINDING
            else validator and validator.is_valid(document),
            "VALIDATION_FAILED",
            f"Invalid episode document {schema_id}",
        )
        digest = jcs_sha256(document)
        saved = c.execute(
            """INSERT INTO runs.episode_records(workspace_id,episode_id,schema_id,record_sha256,document)
               SELECT e.workspace_id,e.id,%s,%s,%s FROM runs.episodes e
                 WHERE e.workspace_id=%s AND e.id=%s
               ON CONFLICT (episode_id,schema_id) DO NOTHING
               RETURNING record_sha256""",
            (schema_id, digest, Jsonb(document), ws, episode_id),
        ).fetchone()
        if not saved:
            saved = c.execute(
                """SELECT record_sha256 FROM runs.episode_records
                     WHERE workspace_id=%s AND episode_id=%s AND schema_id=%s""",
                (ws, episode_id, schema_id),
            ).fetchone()
            require(
                saved and saved["record_sha256"] == digest,
                "CONFLICT",
                "Episode record is immutable",
            )


def _disclose(ctx, row):
    require(
        jcs_sha256(row["document"]) == row["record_sha256"],
        "HASH_MISMATCH",
        "Episode record failed its stored digest",
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "episode.record.viewed",
        row["episode_id"],
        details={"schema_id": row["schema_id"], "sha256": row["record_sha256"]},
    )
    return {
        "schema_id": row["schema_id"],
        "sha256": row["record_sha256"],
        "document": row["document"],
    }


def list_run(ctx, run_id, episode_id, after, limit):
    require(
        ctx.c.execute(
            "SELECT 1 FROM runs.runs WHERE workspace_id=%s AND id=%s", (ctx.ws, run_id)
        ).fetchone(),
        "NOT_FOUND",
        "Run not found",
    )
    ids = ctx.c.execute(
        """SELECT id FROM runs.episodes
             WHERE workspace_id=%s AND run_id=%s AND id>%s AND (%s::text IS NULL OR id=%s)
             ORDER BY id LIMIT %s""",
        (ctx.ws, run_id, after, episode_id, episode_id, limit + 1),
    ).fetchall()
    require(episode_id is None or ids, "NOT_FOUND", "Episode not found in this run")
    page = [row["id"] for row in ids[:limit]]
    records = ctx.c.execute(
        """SELECT episode_id,schema_id,record_sha256,document FROM runs.episode_records
             WHERE workspace_id=%s AND episode_id=ANY(%s) ORDER BY schema_id""",
        (ctx.ws, page),
    ).fetchall()
    grouped = {eid: {} for eid in page}
    for row in records:
        grouped[row["episode_id"]][row["schema_id"]] = _disclose(ctx, row)
    return {
        "run_id": run_id,
        "episodes": [
            {
                "episode_id": eid,
                "records": grouped[eid],
                "unavailable": {
                    schema_id: "No verified record was saved for this episode"
                    for schema_id in (TRACE, VERDICT, BINDING)
                    if schema_id not in grouped[eid]
                },
            }
            for eid in page
        ],
        "next_after": page[-1] if len(ids) > limit else None,
    }


def by_hash(ctx, digest):
    row = ctx.c.execute(
        """SELECT episode_id,schema_id,record_sha256,document FROM runs.episode_records
             WHERE workspace_id=%s AND record_sha256=%s ORDER BY episode_id LIMIT 1""",
        (ctx.ws, digest),
    ).fetchone()
    require(row, "NOT_FOUND", "Episode record not found")
    return _disclose(ctx, row)


def store_admission_bindings(c, ws, run_id, qualified):
    """Pin every scheduled episode to its exact model and attempt before worker dispatch."""
    rows = c.execute(
        """SELECT id,case_id,system_id,system_version,attempt FROM runs.episodes
           WHERE workspace_id=%s AND run_id=%s ORDER BY id""",
        (ws, run_id),
    ).fetchall()
    require(rows, "ADMISSION_REFUSED", "A governed run must contain a scheduled episode")
    require(
        all(row["case_id"] in qualified.truth.case_digests for row in rows),
        "ADMISSION_REFUSED",
        "A scheduled case is outside the frozen grading inputs",
    )
    documents = {
        row["id"]: qualified.for_episode(row["system_id"], row["system_version"], row["attempt"])
        for row in rows
    }
    for episode, binding in documents.items():
        store(c, ws, episode, {BINDING: binding})
    return {episode: jcs_sha256(binding) for episode, binding in documents.items()}


def bound_episode(c, ws, episode, expected):
    row = c.execute(
        """SELECT document,record_sha256 FROM runs.episode_records
           WHERE workspace_id=%s AND episode_id=%s AND schema_id=%s""",
        (ws, episode["id"], BINDING),
    ).fetchone()
    require(
        row and expected and jcs_sha256(row["document"]) == row["record_sha256"] == expected,
        "CONTENT_BLOCKED",
        "The admitted episode has no matching sealed effective binding",
    )
    binding = row["document"]
    require(
        binding["model"]
        == {"system_id": episode["system_id"], "version": episode["system_version"]}
        and binding["attempt"] == episode["attempt"],
        "CONTENT_BLOCKED",
        "The sealed binding does not describe this model and attempt",
    )
    return binding
