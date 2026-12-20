"""Fixtures for the older V1-V3 flows. Evaluator configurations are no longer made from Studio's S7 bindings (owner,
20 Dec: the A-06 POST /evaluators route is gone); existing configurations stay readable for old runs, and these tests
seed them directly with the same builder."""

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import Actor, system_scope

STUDIO = Actor("studio", "service", "studio")


def seed_configuration(ws, binding):
    with system_scope(ws["id"]) as c:
        row, created = evaluators.create_from_studio(c, ws["id"], STUDIO, binding)
        return {"id": row["id"], "version": row["version"], "state": row["state"],
                "config_sha256": row["config_sha256"], "created": created}
