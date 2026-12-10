"""Bind the Authoring export to the exact task reserved before compilation."""

from uuid import UUID

from anvil.rlgym import integrations
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

_FIELDS = {
    "schema_version",
    "family",
    "studio_template_version_id",
    "template_sha256",
    "task_id",
    "revision",
    "logical_alias",
}


def verify_import(activation, source, tables, tasks):
    ordinary = tables.get("ordinary_compile") or {}
    expected = ordinary.get("task_reservation_ref")
    observed = source.get("task_reservation_sha256")
    if expected is None and observed is None:
        return
    require(
        isinstance(expected, dict) and expected == {"sha256": observed} and observed,
        "HASH_MISMATCH",
        "The Authoring export lacks the exact compiled task reservation",
    )
    reservation = integrations.authoring_task_reservation(observed)
    template = activation["envelope"]["template"]
    task = reservation.get("task_id") if isinstance(reservation, dict) else None
    try:
        task_id = str(UUID(task)) if isinstance(task, str) else None
    except ValueError:
        task_id = None
    require(
        isinstance(reservation, dict)
        and reservation.keys() == _FIELDS
        and jcs_sha256(reservation) == observed
        and reservation["schema_version"] == "adi.forge.task-reservation.v1"
        and reservation["family"] == ordinary.get("family")
        and reservation["studio_template_version_id"] == str(activation["template_version_id"])
        and reservation["template_sha256"] == template["sha256"]
        and type(reservation["revision"]) is int
        and reservation["revision"] == 1
        and task_id
        and task == task_id
        and isinstance(reservation["logical_alias"], str)
        and reservation["logical_alias"].strip()
        and reservation["logical_alias"] != task_id,
        "HASH_MISMATCH",
        "The prospectively reserved task does not match the exact Studio compilation",
    )
    protocol_cases = activation["protocol"].get("cases") or []
    require(
        len(tasks) == 1
        and protocol_cases
        and all(
            row.get("task_id") == task_id
            and type(row.get("revision")) is int
            and row["revision"] == 1
            for row in [tasks[0], *protocol_cases]
        ),
        "HASH_MISMATCH",
        "The export and signed metric protocol must use the concrete reserved task ID and revision",
    )
