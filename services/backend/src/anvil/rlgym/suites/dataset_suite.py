"""Readiness and stable suite pins for arrived V4 projects."""

from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import datasets, environment_readiness, eval_readiness
from anvil.rlgym.common import audit, emit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suites import dataset_safety
from anvil.rlgym.v3.archive import require_writable_project
from anvil.rlgym.zen_grading import readiness as library
from anvil.rlgym.zen_grading import service as zen

DEFAULT_SCORING_PROFILE = {"id": "default", "version": 1}
SUITE_ID = "benchmark"


def dataset_pin(c, ws, suite_version):
    row = c.execute(
        """SELECT d.id,d.version,d.sha256,d.document,p.document AS suite
           FROM suites.dataset_pins p JOIN catalog.dataset_versions d
             ON d.id=p.dataset_version_id AND d.workspace_id=p.workspace_id
           WHERE p.workspace_id=%s AND p.suite_version_id=%s""",
        (ws, suite_version),
    ).fetchone()
    if row:
        require(
            jcs_sha256(row["document"]) == row["sha256"],
            "HASH_MISMATCH",
            "The dataset version failed verification",
        )
        require(
            row["suite"]["dataset"]["sha256"] == row["sha256"],
            "HASH_MISMATCH",
            "The suite does not match the dataset fingerprint",
        )
    return row


def _parts(ctx, project, dataset_id, *, request_pin=None):
    release, _ = datasets.project_scope(ctx, project)
    pin = request_pin if request_pin is not None else eval_readiness._project(ctx, project)
    tasks = ctx.c.execute(
        """SELECT id,task_id,revision,package_sha256 FROM projects.task_imports
           WHERE workspace_id=%s AND project_id=%s AND state <> 'superseded'
           ORDER BY task_id,revision""",
        (ctx.ws, project),
    ).fetchall()
    expected = {(task["task_id"], task["revision"]) for task in pin["tasks"]}
    tasks_ready = (
        bool(expected) and {(row["task_id"], row["revision"]) for row in tasks} == expected
    )
    environment, _ = environment_readiness.dataset_environment(ctx, release)
    if environment:
        environment = {
            key: environment[key] for key in ("id", "version", "spec_sha256", "image_digest")
        }
    data = (
        ctx.c.execute(
            """SELECT id,version,sha256,document FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s AND id=%s""",
            (ctx.ws, project, dataset_id),
        ).fetchone()
        if dataset_id
        else None
    )
    if library.applies(ctx.c, ctx.ws, project):
        state = zen._state(ctx.c, ctx.ws, project)
        work = library.rule_blockers(ctx.c, ctx.ws, project, state)
        version = library.derived_set(state["plan"], zen._intake(state["library"])) if not work else None
        checks = library.dataset_part(ctx.c, ctx.ws, project, data, state, pin)
        data_pin = {key: data[key] for key in ("id", "version", "sha256")} if data else None
        data_ready = bool(data and jcs_sha256(data["document"]) == data["sha256"]
                          and data["document"]["bank"]["release_id"] == release and checks["ready"])
        return {
            "project": {"ready": True, "pin": {"id": project, "export_sha256": pin["export_sha256"]}},
            "template": {"ready": True, "pin": pin["template"]},
            "tasks": {"ready": tasks_ready, "pin": tasks},
            "environment": {"ready": bool(environment), "pin": environment},
            "dataset": {"ready": data_ready, "pin": data_pin, "work": checks.get("work", [])},
            "eval set": {"ready": bool(version),
                         "pin": {k: v for k, v in version.items() if k != "mapping"} if version else None,
                         "work": work},
            "constant answer": checks,
            "scoring profile": {"ready": True, "pin": DEFAULT_SCORING_PROFILE},
        }
    evals = (eval_readiness._status(ctx, project, dataset_id, pin) if request_pin is not None
             else eval_readiness.status(ctx, project, dataset_id))
    version = evals["version"]
    job = evals["job"] or {}
    receipt = job.get("receipt") or {}
    proof = receipt.get("dataset_readiness") or {}
    verified = proof.get("receipt") or {}
    proofs = {entry["case_id"]: entry for entry in verified.get("cases", [])}
    dataset_ready = bool(
        data
        and environment
        and jcs_sha256(data["document"]) == data["sha256"]
        and data["document"]["bank"]["release_id"] == release
        and job.get("sha256") == jcs_sha256(receipt)
        and proof.get("sha256") == jcs_sha256(verified)
        and verified.get("export_sha256") == pin["export_sha256"]
        and verified.get("dataset_sha256") == data["sha256"]
        and verified.get("environment_id") == environment["id"]
        and verified.get("environment_digest") == environment["image_digest"]
        and verified.get("environment_spec_sha256") == environment["spec_sha256"]
        and {case["case_id"] for case in data["document"]["cases"]} == proofs.keys()
        and all(
            entry["answers"] and entry.get("proof_sha256") and not entry["failures"]
            for entry in proofs.values()
        )
    )
    evals_ready = bool(
        version
        and dataset_ready
        and receipt.get("status") == "Ready"
        and receipt.get("eval_set_sha256") == version["sha256"]
        and not receipt.get("work")
    )
    return {
        "project": {"ready": True, "pin": {"id": project, "export_sha256": pin["export_sha256"]}},
        "template": {"ready": True, "pin": pin["template"]},
        "tasks": {"ready": tasks_ready, "pin": tasks},
        "environment": {"ready": bool(environment), "pin": environment},
        "dataset": {
            "ready": dataset_ready,
            "pin": {
                **{key: data[key] for key in ("id", "version", "sha256")},
                "readiness_sha256": proof["sha256"],
            }
            if dataset_ready
            else ({key: data[key] for key in ("id", "version", "sha256")} if data else None),
        },
        "eval set": {
            "ready": evals_ready,
            "pin": {
                "id": version["id"], "sha256": version["sha256"],
                **({"readiness_sha256": job["sha256"]} if receipt.get("mapping") and evals_ready else {}),
            } if version else None,
            "work": receipt.get("work", []) if receipt else [],
        },
        "scoring profile": {"ready": True, "pin": DEFAULT_SCORING_PROFILE},
        **_constant_answer_part(ctx, project, dataset_id),
    }


def _constant_answer_part(ctx, project, dataset_id):
    """A suite of a project graded from the bank's library also needs the constant-answer check to pass."""
    from anvil.rlgym.zen_grading import service as zen_grading

    part = zen_grading.suite_part(ctx.c, ctx.ws, project, dataset_id) if dataset_id else None
    return {} if part is None else {"constant answer": part}


def status(ctx, project, dataset_id):
    parts = _parts(ctx, project, dataset_id)
    versions = ctx.c.execute(
        """SELECT s.id,s.version,s.suite_sha256,p.dataset_version_id,p.document FROM suites.suite_versions s
           JOIN suites.dataset_pins p ON p.suite_version_id=s.id AND p.workspace_id=s.workspace_id
           WHERE s.workspace_id=%s AND s.project_id=%s ORDER BY s.version DESC""",
        (ctx.ws, project),
    ).fetchall()
    current = dataset_safety.draft(ctx, project, dataset_id)
    pin = dataset_safety.pin(current)
    library_graded = library.applies(ctx.c, ctx.ws, project)
    latest = next(
        (row["document"] for row in versions if row["dataset_version_id"] == dataset_id), {}
    )
    parts[dataset_safety.PART] = {
        "ready": not current["enabled"]
        or (pin is not None and (library_graded or pin == latest.get(dataset_safety.PART))),
        "pin": pin,
    }
    return {
        "parts": parts,
        "library_graded": library_graded,
        "versions": versions,
        "safety": {key: current[key] for key in ("enabled", "revision")},
    }


def create(ctx, project, dataset_id, expected_revision=None, *, request_pin=None):
    require_writable_project(ctx.c, ctx.ws, project)
    project_row = ctx.c.execute(
        """SELECT name FROM projects.projects
           WHERE workspace_id=%s AND project_id=%s FOR UPDATE""",
        (ctx.ws, project),
    ).fetchone()
    require(project_row, "NOT_FOUND", "No arrived project")
    current = dataset_safety.draft(ctx, project, dataset_id)
    if expected_revision is not None or current["revision"]:
        dataset_safety.require_revision(current, expected_revision)
    safety_pin = dataset_safety.pin(current)
    require(
        not current["enabled"] or safety_pin,
        "CONFLICT",
        "Approve the Trust & Safety prompts before saving the suite.",
    )
    from anvil.rlgym.catalog import retirement

    release, _ = datasets.project_scope(ctx, project)
    retirement.require_release(ctx.c, release)
    parts = (_parts(ctx, project, dataset_id) if request_pin is None
             else _parts(ctx, project, dataset_id, request_pin=request_pin))
    for name, part in parts.items():
        gap = next((w.get("gap") for w in part.get("work") or [] if w.get("gap")), None) if name == "constant answer" \
            else None
        require(part["ready"], "CONFLICT", f"The {name} part needs to be Ready." + (f" {gap}" if gap else ""))
    document = jsonable_encoder({name: part["pin"] for name, part in parts.items()})
    if safety_pin:
        document[dataset_safety.PART] = safety_pin
    digest = jcs_sha256(document)
    previous = ctx.c.execute(
        """SELECT s.id,s.version,s.suite_sha256 FROM suites.suite_versions s
           JOIN suites.dataset_pins p ON p.suite_version_id=s.id
           WHERE s.workspace_id=%s AND s.project_id=%s AND p.dataset_version_id=%s
           ORDER BY s.version DESC LIMIT 1""",
        (ctx.ws, project, dataset_id),
    ).fetchone()
    if previous and previous["suite_sha256"] == digest:
        return previous
    name = project_row["name"]
    ctx.c.execute(
        """INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by)
           VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (ctx.ws, project, SUITE_ID, name, ctx.actor.id),
    )
    identity = uuid4()
    ctx.c.execute(
        """INSERT INTO suites.suite_versions
           (id,workspace_id,project_id,suite_id,name,state,planned_on_env_version,created_by)
           VALUES (%s,%s,%s,%s,%s,'draft',%s,%s)""",
        (identity, ctx.ws, project, SUITE_ID, name, document["environment"]["id"], ctx.actor.id),
    )
    ctx.c.execute(
        "INSERT INTO suites.dataset_pins(suite_version_id,workspace_id,dataset_version_id,document) VALUES (%s,%s,%s,%s)",
        (identity, ctx.ws, dataset_id, Jsonb(document)),
    )
    for task in document["tasks"]:
        ctx.c.execute(
            "INSERT INTO suites.suite_tasks(suite_version_id,workspace_id,task_import_id) VALUES (%s,%s,%s)",
            (identity, ctx.ws, task["id"]),
        )
    if safety_pin:
        dataset_safety.freeze(ctx, identity, current)
    saved = ctx.c.execute(
        """UPDATE suites.suite_versions SET state='saved', suite_sha256=%s, saved_by=%s, saved_at=now(),
               version=(SELECT coalesce(max(version),0)+1 FROM suites.suite_versions
                        WHERE workspace_id=%s AND project_id=%s AND suite_id=%s)
           WHERE id=%s RETURNING id,version,suite_sha256""",
        (digest, ctx.actor.id, ctx.ws, project, SUITE_ID, identity),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "suite.created", str(identity), details={"project_id": project})
    emit(ctx.c, ctx.ws, "suite.dataset_saved", str(identity), {"project_id": project})
    return saved
