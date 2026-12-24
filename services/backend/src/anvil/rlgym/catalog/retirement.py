"""Eligibility for new work from Studio's mirrored, append-only registry."""

from anvil.rlgym.catalog import registry
from anvil.rlgym.common import require

ENVIRONMENT = "environment"
TEMPLATE = "template"


def retired_subjects(c, kind, source=None):
    prefix = f"retirement:{kind}:"
    rows = c.execute(
        """SELECT DISTINCT ON (subject) subject, payload->'data'->'retired' AS retired
           FROM catalog.registry_events WHERE registry=%s AND type='version.registered'
               AND subject LIKE %s ORDER BY subject, seq DESC""",
        (source or registry.registry_id(), prefix + "%"),
    ).fetchall()
    return {row["subject"].removeprefix(prefix) for row in rows if row["retired"] is True}


def require_environment(c, version_id, source=None):
    require(
        version_id not in retired_subjects(c, ENVIRONMENT, source),
        "CONFLICT",
        f"Environment version {version_id} is retired. Choose an active version.",
    )


def require_template(c, template_id, version):
    require(
        f"{template_id}@{version}" not in retired_subjects(c, TEMPLATE),
        "CONFLICT",
        f"Template version {template_id} v{version} is retired. Choose an active version.",
    )


def require_release(c, release_id):
    status = registry.mirrored_record(c, str(release_id), publication=False)
    require(
        not status or status.get("retired") is not True,
        "CONFLICT",
        "This Studio template version is retired. Choose an active version.",
    )
