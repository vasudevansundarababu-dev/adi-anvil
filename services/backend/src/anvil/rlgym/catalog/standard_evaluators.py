"""Workspace confirmations for exact standard evaluator versions."""

from anvil.rlgym.common import require
from anvil.rlgym.scoring.basic_registry import qualify, version_registry


def confirmations(c, workspace_id):
    rows = c.execute(
        """SELECT evaluator_sha256, actor_id, actor_name, confirmed_at
           FROM catalog.standard_evaluator_confirmations WHERE workspace_id=%s""",
        (workspace_id,),
    ).fetchall()
    return {row["evaluator_sha256"]: row for row in rows}


def cards(ctx):
    saved = confirmations(ctx.c, ctx.ws)
    return [
        {
            **version,
            "qualification": qualify(version, saved.get(version["sha256"])),
            "confirmation": saved.get(version["sha256"]),
        }
        for version in version_registry()
    ]


def confirm(ctx, body):
    require(set(body) == {"evaluator_sha256"}, "VALIDATION_FAILED", "Choose an evaluator fingerprint")
    digest = body["evaluator_sha256"]
    version = next((row for row in version_registry() if row["sha256"] == digest), None)
    require(version, "CONFLICT", "The evaluator fingerprint changed. Reload the card and review the examples again.")
    require(
        qualify(version)["passed"],
        "CONFLICT",
        "An example or planted fault returned a different result than expected.",
    )
    row = ctx.c.execute(
        """INSERT INTO catalog.standard_evaluator_confirmations
           (workspace_id, evaluator_sha256, actor_id, actor_name) VALUES (%s,%s,%s,%s)
           ON CONFLICT (workspace_id, evaluator_sha256) DO NOTHING
           RETURNING evaluator_sha256, actor_id, actor_name, confirmed_at""",
        (ctx.ws, digest, ctx.actor.id, ctx.actor.name),
    ).fetchone()
    require(row, "CONFLICT", "These examples are already confirmed. Reload the card to see the confirmation.")
    return row
