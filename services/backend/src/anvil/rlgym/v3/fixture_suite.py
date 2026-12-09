"""Build an isolated, test-only project and native suite from one verified compile receipt."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suites import service as suites


def prepare(c, ws, actor, activation_id):
    row = c.execute(
        """SELECT * FROM catalog.compiled_bundles
           WHERE workspace_id=%s AND activation_id=%s""",
        (ws, activation_id),
    ).fetchone()
    require(row, "NOT_FOUND", "Compiled activation missing in this workspace")
    require(row["receipt"]["state"] == "active", "VALIDATION_FAILED", "Studio compile gate blocked")
    bundle = row["envelope"]
    readable = row["artifacts"][bundle["readable_tables_ref"].rsplit("/", 1)[-1]]
    manifest = readable["dry_run"]
    require(
        manifest.get("synthetic_control") is True,
        "VALIDATION_FAILED",
        "Fixture declaration required",
    )
    task = manifest["task"]
    protocol = row["protocol"]
    ids = [r["case_id"] for r in manifest["ordinary_cases"]]
    declared = [(r["task_id"], r["revision"], r["case_id"]) for r in protocol["cases"]]
    require(
        ids
        and len(set(ids)) == len(ids)
        and declared == [(task["id"], task["revision"], cid) for cid in ids],
        "VALIDATION_FAILED",
        "Fixture task and ordered case scope must match the protocol",
    )
    require(
        manifest["environment_version"] == protocol["environment_version"],
        "HASH_MISMATCH",
        "Fixture environment and protocol differ",
    )
    # The bundle identity excludes its protocol back-reference. Include both pins.
    identity = {
        "activation_id": str(activation_id),
        "bundle_sha256": row["bundle_sha256"],
        "metric_protocol_ref": bundle["metric_protocol_ref"],
        "synthetic_control": True,
    }
    pid = "prj_" + jcs_sha256(identity)[:32]
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture:{ws}:{pid}",))
    existing = c.execute(
        """SELECT config,test_only FROM projects.projects WHERE workspace_id=%s AND project_id=%s""",
        (ws, pid),
    ).fetchone()
    if existing:
        require(
            existing["test_only"] and existing["config"] == identity,
            "CONFLICT",
            "Project binding differs",
        )
        saved = c.execute(
            """SELECT id,suite_id,version,suite_sha256 FROM suites.suite_versions
               WHERE workspace_id=%s AND project_id=%s AND suite_id='fixture' AND version=1""",
            (ws, pid),
        ).fetchone()
        require(saved, "CONFLICT", "Expected saved fixture suite missing")
        return {**saved, "project_id": pid}

    c.execute(
        """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,
           spec_sha256,forge_template_id,forge_version,mode,config,state,test_only)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'single_agent',%s,'ready',true)""",
        (
            ws,
            pid,
            f"Fixture {bundle['template']['key']}",
            row["template_id"],
            row["version"],
            bundle["template"]["sha256"],
            str(row["template_version_id"]),
            row["version"],
            Jsonb(identity),
        ),
    )
    task_doc = {
        "task": task,
        "case_ids": ids,
        "bundle_sha256": row["bundle_sha256"],
        "metric_protocol_ref": bundle["metric_protocol_ref"],
    }
    package = jcs_sha256(task_doc)
    actor_doc = {"task": task, "case_ids": ids, "synthetic_control": True}
    private_doc = {
        "evaluator_configs": bundle["evaluator_configs"],
        "path_configs": bundle["path_configs"],
    }
    for part, doc in (("actor", actor_doc), ("private", private_doc)):
        c.execute(
            """INSERT INTO projects.task_payloads(workspace_id,package_sha256,part,content,content_sha256)
               VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (ws, package, part, Jsonb(doc), jcs_sha256(doc)),
        )
    c.execute(
        """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,
           package_ref,package_sha256,case_selector,actor_payload,private_payload,state)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ready')""",
        (
            uuid4(),
            ws,
            pid,
            str(activation_id),
            task["id"],
            task["revision"],
            task["id"],
            f"compiled-bundles/{row['bundle_sha256']}",
            package,
            Jsonb({"case_ids": ids}),
            jcs_sha256(actor_doc),
            jcs_sha256(private_doc),
        ),
    )
    sv_id = suites.create_suite(c, ws, actor, pid, "Fixture", from_default=False)
    plan = {
        **suites.DEFAULT_PLAN,
        "sample_size": len(ids),
        "own_cases": {"case_ids": ids},
        "enterprise_metrics": protocol,
        "completeness_quotas": {"complete": 100},
        "missing_policy": "use_available",
    }
    suites._write_plan(c, ws, sv_id, plan, None)
    c.execute(
        "UPDATE suites.suite_versions SET planned_on_env_version=%s WHERE id=%s AND state='draft'",
        (protocol["environment_version"], sv_id),
    )
    saved = suites.save(c, ws, actor, sv_id)
    return {k: v for k, v in {**saved, "project_id": pid}.items() if k != "label"}
