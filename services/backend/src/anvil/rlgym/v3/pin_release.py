"""Snapshot the references a project releases before the deletion removes them."""

from anvil.rlgym.catalog.registry import registry_id
from anvil.rlgym.common import all_workspaces, emit, set_scope, system_scope

CLEARANCE_TOPIC = "studio.version_clearance"


def _still_pinned(c, workspace, subject):
    if subject.startswith("retirement:environment:"):
        identity = subject.removeprefix("retirement:environment:")
        return c.execute(
            """SELECT 1 FROM suites.suite_versions
               WHERE workspace_id=%s AND planned_on_env_version=%s
               UNION ALL SELECT 1 FROM suites.suite_bindings
               WHERE workspace_id=%s AND pinned_version_id=%s LIMIT 1""",
            (workspace, identity, workspace, identity),
        ).fetchone()
    key, version = subject.removeprefix("retirement:template:").rsplit("@", 1)
    return c.execute(
        """SELECT 1 FROM projects.projects
           WHERE workspace_id=%s AND template_id=%s AND template_version::text=%s
           UNION ALL SELECT 1 FROM projects.project_template_moves m JOIN projects.projects p
           USING (workspace_id, project_id)
           WHERE m.workspace_id=%s AND p.template_id=%s AND m.from_version::text=%s
           UNION ALL SELECT 1 FROM projects.v4_export_snapshots
           WHERE workspace_id=%s AND document #>> '{template,key}'=%s
             AND document #>> '{template,version}'=%s LIMIT 1""",
        (workspace, key, version, workspace, key, version, workspace, key, version),
    ).fetchone()


def enqueue_version_clearances():
    """One signed assertion per Studio retirement across this Gym's workspace scopes."""
    with system_scope() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended('studio-version-clearance', 0))")
        events = c.execute(
            """SELECT latest.subject, latest.event_id FROM (
                   SELECT DISTINCT ON (subject) subject, event_id, payload
                   FROM catalog.registry_events
                   WHERE registry=%s AND type='version.registered' AND subject LIKE 'retirement:%%'
                     AND payload->>'source'='studio' AND payload->'data' ? 'retired'
                   ORDER BY subject, seq DESC
               ) latest
               WHERE latest.payload #> '{data,retired}' = 'true'::jsonb
                 AND NOT EXISTS (SELECT 1 FROM infra.outbox WHERE topic=%s AND key=latest.event_id)""",
            (registry_id(), CLEARANCE_TOPIC),
        ).fetchall()
        workspaces = all_workspaces(c) if events else []
        for event in events:
            pinned = False
            for workspace in workspaces:
                set_scope(c, workspace["id"])
                if _still_pinned(c, workspace["id"], event["subject"]):
                    pinned = True
                    break
            if not pinned:
                emit(c, None, CLEARANCE_TOPIC, event["event_id"], {
                    "schema": "adi.version-clearance.v1",
                    "source": "rlgym",
                    "subject": event["subject"],
                    "retirement_id": event["event_id"],
                }, destination="studio")


def snapshot(c, ws, pid):
    return c.execute(
        """
        SELECT jsonb_build_object(
            'schema', 'adi.project-pins-released.v1',
            'source', 'rlgym',
            'workspace', (SELECT slug FROM admin.workspaces WHERE id = %(ws)s),
            'project_id', p.project_id,
            'export_sha256s', ARRAY(
                SELECT trim(export_sha256) FROM projects.project_exports
                WHERE workspace_id = %(ws)s AND project_id = %(pid)s ORDER BY export_sha256
            ),
            'tasks', ARRAY(
                SELECT jsonb_build_object('id', task_id, 'revision', revision)
                FROM projects.task_imports WHERE workspace_id = %(ws)s AND project_id = %(pid)s
                ORDER BY task_id, revision
            ),
            'templates', ARRAY(
                SELECT DISTINCT jsonb_strip_nulls(jsonb_build_object(
                    'key', key, 'version', version, 'release_id', release_id
                ))
                FROM (
                    SELECT p.template_id AS key, p.template_version AS version, NULL::text AS release_id
                    UNION ALL
                    SELECT p.template_id, m.from_version, NULL::text
                    FROM projects.project_template_moves m
                    WHERE m.workspace_id = %(ws)s AND m.project_id = %(pid)s
                    UNION ALL
                    SELECT document #>> '{template,key}', (document #>> '{template,version}')::int,
                           document #>> '{template,release_id}'
                    FROM projects.v4_export_snapshots
                    WHERE workspace_id = %(ws)s AND project_id = %(pid)s
                ) versions WHERE key IS NOT NULL AND version IS NOT NULL
                ORDER BY 1
            ),
            'environments', ARRAY(
                SELECT planned_on_env_version FROM suites.suite_versions
                WHERE workspace_id = %(ws)s AND project_id = %(pid)s
                UNION
                SELECT b.pinned_version_id FROM suites.suite_bindings b
                JOIN suites.suite_versions s ON s.id = b.suite_version_id AND s.workspace_id = b.workspace_id
                WHERE s.workspace_id = %(ws)s AND s.project_id = %(pid)s AND b.pinned_version_id IS NOT NULL
                ORDER BY 1
            )
        ) AS notice FROM projects.projects p
        WHERE p.workspace_id = %(ws)s AND p.project_id = %(pid)s
        FOR UPDATE
        """,
        {"ws": ws, "pid": pid},
    ).fetchone()


def enqueue(c, ws, notice):
    project_id = notice["project_id"]
    emit(
        c, ws, "studio.pins_released", project_id,
        {field: notice[field] for field in (
            "schema", "source", "workspace", "project_id", "templates", "environments",
        )},
        destination="studio",
    )
    if notice["export_sha256s"] or notice["tasks"]:
        emit(
            c, ws, "forge.pins_released", project_id,
            {field: notice[field] for field in (
                "schema", "source", "workspace", "project_id", "export_sha256s", "tasks",
            )},
            destination="forge",
        )
