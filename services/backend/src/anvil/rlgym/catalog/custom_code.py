"""Custom code in the RL Gym (EVALS-DESIGN section 5; TASK-E1 part C).

Where the work comes from: the eval Make ready receipt lists each custom need (evaluator 15) with its step and
template field. An Admin drafts an evaluator for a need; models draft the card, the code, the explanation and the
examples; every check runs in the no-network grading container. Versions never change. People's steps stay with
people: the SME confirms each expected result (from Authoring, where SMEs work), the RL Admin approves, and a second
person reviews the code. Nothing here approves, confirms or reviews on anyone's behalf.
"""

import logging

from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, all_workspaces, audit, require, set_scope, system_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import custom_code, custom_drafting, custom_sandbox

log = logging.getLogger(__name__)

CONFIRMATIONS = "rlgym.custom-example-confirmations.v1"
EXAMPLES_PACKAGE = "rlgym.custom-examples-package.v1"
CELLS = ("check", "examples", "faults", "try")

# Replaced in tests: the sandbox runner and the drafting models.
sandbox = custom_sandbox.run
models = custom_drafting.drafters


def _admin(ctx):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Admin only")


def _receipts(ctx):
    """The latest eval Make ready receipt of each arrived project, with the pinned procedure."""
    return ctx.c.execute(
        """SELECT DISTINCT ON (p.project_id) p.project_id,p.name,j.export_id,j.eval_set,r.receipt
           FROM projects.projects p
           JOIN catalog.eval_readiness_jobs j ON j.workspace_id=p.workspace_id AND j.project_id=p.project_id
           JOIN catalog.eval_readiness_receipts r ON r.job_id=j.id
           WHERE p.workspace_id=%s AND p.config ? 'v4_arrival'
             AND j.export_id = p.config->'v4_arrival'->>'export_sha256'
             AND NOT EXISTS (SELECT 1 FROM catalog.zen_plans z
                             WHERE z.workspace_id=p.workspace_id AND z.project_id=p.project_id)
           ORDER BY p.project_id, j.created_at DESC, j.id DESC""",
        (ctx.ws,),
    ).fetchall()


def need_key(revision_id, step, field):
    return jcs_sha256({"revision_id": revision_id, "step": step, "field": field})


def _step(ctx, project_id, export_id, name):
    saved = ctx.c.execute(
        """SELECT document,publication FROM projects.v4_export_snapshots
           WHERE workspace_id=%s AND project_id=%s AND export_id=%s""",
        (ctx.ws, project_id, export_id),
    ).fetchone()
    require(
        saved and jcs_sha256(saved["document"]) == export_id,
        "HASH_MISMATCH",
        "The approved export failed verification",
    )
    steps = saved["publication"]["handoff"]["compiled"]["template"]["steps"]
    found = [step for step in steps if step["name"] == name]
    require(len(found) == 1, "NOT_FOUND", "The step is not in the approved procedure")
    return found[0]


def _evaluators(ctx):
    return {
        row["need_key"]: row
        for row in ctx.c.execute(
            "SELECT * FROM catalog.custom_evaluators WHERE workspace_id=%s", (ctx.ws,)
        ).fetchall()
    }


def needs(ctx):
    """Every custom need on the arrived projects' latest Make ready receipts, and its evaluator if drafted."""
    _admin(ctx)
    drafted = _evaluators(ctx)
    rows = []
    for row in _receipts(ctx):
        for item in row["receipt"].get("work") or []:
            if item.get("evaluator_id") != custom_code.EVALUATOR_ID:
                continue
            key = need_key(row["eval_set"]["revision_id"], item["step"], item["field"])
            evaluator = drafted.get(key)
            rows.append(
                {
                    "project_id": row["project_id"],
                    "project": row["name"],
                    "step": item["step"],
                    "field": item["field"],
                    "gap": item.get("gap"),
                    "evaluator_id": str(evaluator["id"]) if evaluator else None,
                    "status": _summary(ctx, evaluator["id"])["status"]
                    if evaluator
                    else "Not drafted",
                }
            )
    return {"items": rows}


def _need(ctx, project_id, step, field):
    for row in _receipts(ctx):
        if row["project_id"] != project_id:
            continue
        for item in row["receipt"].get("work") or []:
            if (
                item.get("evaluator_id") == custom_code.EVALUATOR_ID
                and item.get("step") == step
                and item.get("field") == field
            ):
                return row, item
    raise GymError("NOT_FOUND", "No such custom need on the project's latest Make ready receipt")


def create(ctx, body):
    """Admin: draft a custom evaluator for one need. The models run in the background job."""
    _admin(ctx)
    project_id, step, field = (body.get(key) for key in ("project_id", "step", "field"))
    require(
        all(isinstance(value, str) and value for value in (project_id, step, field)),
        "VALIDATION_FAILED",
        "project_id, step and field are required",
    )
    row, _item = _need(ctx, project_id, step, field)
    key = need_key(row["eval_set"]["revision_id"], step, field)
    existing = _evaluators(ctx).get(key)
    if existing:
        return {"id": str(existing["id"]), "created": False}
    definition = _step(ctx, project_id, row["export_id"], step)
    need = {
        "step": step,
        "field": field,
        "result_kind": definition["result_kind"],
        "parts": definition.get("parts", []),
        "reads": definition.get("reads", []),
        "revision_id": row["eval_set"]["revision_id"],
    }
    evaluator = ctx.c.execute(
        """INSERT INTO catalog.custom_evaluators
           (workspace_id,need_key,project_id,step,field,result_kind,need,created_by_name)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, key, project_id, step, field, need["result_kind"], Jsonb(need), ctx.actor.name),
    ).fetchone()
    _enqueue(ctx, evaluator["id"], {"kind": "model_draft"})
    audit(
        ctx.c, ctx.ws, ctx.actor, "custom_code.draft", str(evaluator["id"]), details={"step": step}
    )
    return {"id": str(evaluator["id"]), "created": True}


def _enqueue(ctx, evaluator_id, request):
    job = ctx.c.execute(
        """INSERT INTO catalog.custom_evaluator_jobs(evaluator_id,workspace_id,actor_id,actor_name,request)
           VALUES (%s,%s,%s,%s,%s)
           ON CONFLICT (evaluator_id) WHERE state IN ('queued','running') DO NOTHING RETURNING id""",
        (evaluator_id, ctx.ws, ctx.actor.id, ctx.actor.name, Jsonb(request)),
    ).fetchone()
    require(job, "CONFLICT", "A draft is already being made for this evaluator")
    return job


def _evaluator(c, ws, evaluator_id):
    row = c.execute(
        "SELECT * FROM catalog.custom_evaluators WHERE workspace_id=%s AND id=%s",
        (ws, str(evaluator_id)),
    ).fetchone()
    require(row, "NOT_FOUND", "No such custom evaluator")
    return row


def _version(c, ws, evaluator_id, version):
    row = c.execute(
        """SELECT * FROM catalog.custom_evaluator_versions
           WHERE workspace_id=%s AND evaluator_id=%s AND version=%s""",
        (ws, str(evaluator_id), int(version)),
    ).fetchone()
    require(row, "NOT_FOUND", "No such version")
    return row


def _latest_check(c, ws, evaluator_id, version):
    return c.execute(
        """SELECT receipt,sha256,actor_name,created_at FROM catalog.custom_evaluator_checks
           WHERE workspace_id=%s AND evaluator_id=%s AND version=%s ORDER BY created_at DESC, id DESC LIMIT 1""",
        (ws, str(evaluator_id), int(version)),
    ).fetchone()


def _events(c, ws, evaluator_id, version):
    return c.execute(
        """SELECT kind,item,actor_name,actor_role,details,created_at FROM catalog.custom_evaluator_events
           WHERE workspace_id=%s AND evaluator_id=%s AND version=%s ORDER BY created_at, id""",
        (ws, str(evaluator_id), int(version)),
    ).fetchall()


def readiness(version, check, events):
    """What approval needs, and what is still missing. The same rules the Approve press enforces."""
    receipt = check["receipt"] if check else None
    confirmed = {
        e["item"] for e in events if e["kind"] == "example_confirmed" and e["details"].get("agrees")
    }
    disagreed = sorted(
        e["item"]
        for e in events
        if e["kind"] == "example_confirmed" and not e["details"].get("agrees")
    )
    approved = next((e for e in events if e["kind"] == "approved"), None)
    reviewed = next((e for e in events if e["kind"] == "code_reviewed"), None)
    total = len(version["examples"])
    missing = []
    if not receipt:
        missing.append("The checks have not run.")
    else:
        if receipt["compile"] is not None or receipt["lint"]:
            missing.append("The code does not compile or breaks a lint rule.")
        if not receipt["contract"]["passed"]:
            missing.append("The contract check failed.")
        if not receipt["examples_pass"]:
            missing.append("Not every example passes.")
        if not receipt["faults_caught"]:
            missing.append("Not every planted fault is caught.")
    if disagreed:
        missing.append(
            f"The SME changed the expected result of example {', '.join(map(str, disagreed))}."
        )
    if len(confirmed) < total:
        missing.append(f"The SME has confirmed {len(confirmed)} of {total} expected results.")
    if approved is None:
        status = (
            "Needs work"
            if (not receipt or not receipt["passed"] or disagreed)
            else "Awaiting approval"
        )
    elif reviewed is None:
        status = "Awaiting code review"
    else:
        status = "Approved"
    return {
        "status": status,
        "missing": missing,
        "confirmed": len(confirmed),
        "examples": total,
        "approved_by": approved["actor_name"] if approved else None,
        "reviewed_by": reviewed["actor_name"] if reviewed else None,
    }


def _summary(ctx, evaluator_id):
    job = _job(ctx.c, ctx.ws, evaluator_id)
    latest = ctx.c.execute(
        """SELECT * FROM catalog.custom_evaluator_versions WHERE workspace_id=%s AND evaluator_id=%s
           ORDER BY version DESC LIMIT 1""",
        (ctx.ws, str(evaluator_id)),
    ).fetchone()
    if job and job["state"] in ("queued", "running"):
        return {"status": "Drafting", "version": latest["version"] if latest else None}
    if not latest:
        return {"status": "Draft failed" if job else "Not drafted", "version": None}
    check = _latest_check(ctx.c, ctx.ws, evaluator_id, latest["version"])
    state = readiness(latest, check, _events(ctx.c, ctx.ws, evaluator_id, latest["version"]))
    return {"status": state["status"], "version": latest["version"]}


def _job(c, ws, evaluator_id):
    return c.execute(
        """SELECT id,state,progress,error,actor_name,request,created_at FROM catalog.custom_evaluator_jobs
           WHERE workspace_id=%s AND evaluator_id=%s ORDER BY created_at DESC, id DESC LIMIT 1""",
        (ws, str(evaluator_id)),
    ).fetchone()


def view(ctx, evaluator_id):
    _admin(ctx)
    evaluator = _evaluator(ctx.c, ctx.ws, evaluator_id)
    versions = []
    for row in ctx.c.execute(
        """SELECT * FROM catalog.custom_evaluator_versions WHERE workspace_id=%s AND evaluator_id=%s
           ORDER BY version""",
        (ctx.ws, str(evaluator_id)),
    ).fetchall():
        check = _latest_check(ctx.c, ctx.ws, evaluator_id, row["version"])
        events = _events(ctx.c, ctx.ws, evaluator_id, row["version"])
        versions.append(
            {
                **row,
                "check": check,
                "events": events,
                "readiness": readiness(row, check, events),
                "examples_package": examples_package(evaluator, row),
            }
        )
    return {
        "evaluator": evaluator,
        "versions": versions,
        "job": _job(ctx.c, ctx.ws, evaluator_id),
        "summary": _summary(ctx, evaluator_id),
    }


def examples_package(evaluator, version):
    """What the SME sees in Authoring: the card and each example's inputs with its proposed expected result.

    It never carries the code or the check results, so the SME judges the expected result from the card alone.
    """
    return {
        "schema": EXAMPLES_PACKAGE,
        "evaluator_id": str(evaluator["id"]),
        "version": version["version"],
        "version_sha256": version["sha256"],
        "step": evaluator["step"],
        "card": version["card"],
        "examples": [
            {
                "item": n,
                "name": e["name"],
                "inputs": e["inputs"],
                "proposed_expected_pass": e["expected_pass"],
            }
            for n, e in enumerate(version["examples"], 1)
        ],
    }


def redraft(ctx, evaluator_id, body):
    """Admin: ask the models for new code from the same card (for example after an example fails)."""
    _admin(ctx)
    _evaluator(ctx.c, ctx.ws, evaluator_id)
    if body.get("from_version") is None:
        drafted = ctx.c.execute(
            "SELECT 1 FROM catalog.custom_evaluator_versions WHERE workspace_id=%s AND evaluator_id=%s",
            (ctx.ws, str(evaluator_id)),
        ).fetchone()
        require(not drafted, "VALIDATION_FAILED", "from_version is required")
        _enqueue(ctx, evaluator_id, {"kind": "model_draft"})
        return {"queued": True}
    base = _version(ctx.c, ctx.ws, evaluator_id, body["from_version"])
    _enqueue(ctx, evaluator_id, {"kind": "code_redraft", "from_version": base["version"]})
    return {"queued": True}


def save_edits(ctx, evaluator_id, body):
    """Admin: a changed card or changed code becomes a new draft version; the approved version never changes."""
    _admin(ctx)
    _evaluator(ctx.c, ctx.ws, evaluator_id)
    base = _version(ctx.c, ctx.ws, evaluator_id, body.get("from_version") or 0)
    if "card" in body:
        problems = custom_code.card_problems(body["card"])
        require(not problems, "VALIDATION_FAILED", "; ".join(problems[:3]))
        request = {"kind": "card_edit", "from_version": base["version"], "card": body["card"]}
    else:
        code = body.get("code")
        require(isinstance(code, str) and code.strip(), "VALIDATION_FAILED", "code is required")
        require(code != base["code"], "VALIDATION_FAILED", "Nothing changed")
        request = {"kind": "notebook_edit", "from_version": base["version"], "code": code}
    _enqueue(ctx, evaluator_id, request)
    audit(ctx.c, ctx.ws, ctx.actor, f"custom_code.{request['kind']}", str(evaluator_id))
    return {"queued": True}


def run_checks(ctx, evaluator_id, version):
    """Admin: run compile, lint, contract, examples and planted faults again, in the grading container."""
    _admin(ctx)
    row = _version(ctx.c, ctx.ws, evaluator_id, version)
    return _record_check(ctx.c, ctx.ws, row, ctx.actor.name)


def _record_check(c, ws, row, actor_name):
    receipt = custom_code.check(row["card"], row["code"], row["examples"], row["faults"], sandbox)
    c.execute(
        """INSERT INTO catalog.custom_evaluator_checks(evaluator_id,version,workspace_id,receipt,sha256,actor_name)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (row["evaluator_id"], row["version"], ws, Jsonb(receipt), jcs_sha256(receipt), actor_name),
    )
    return receipt


def confirm_examples(ctx, evaluator_id, version, body):
    """Authoring relays each SME's own confirmations, under the SME's name (the SME works only in Authoring)."""
    require(ctx.actor.kind == "service", "FORBIDDEN", "SMEs confirm in Authoring")
    require(
        body.get("schema") == CONFIRMATIONS, "VALIDATION_FAILED", f"schema must be {CONFIRMATIONS}"
    )
    sme = body.get("sme") or {}
    require(
        isinstance(sme.get("id"), str)
        and sme["id"]
        and isinstance(sme.get("name"), str)
        and sme["name"],
        "VALIDATION_FAILED",
        "sme.id and sme.name are required",
    )
    row = _version(ctx.c, ctx.ws, evaluator_id, version)
    require(
        body.get("version_sha256") == row["sha256"],
        "CONFLICT",
        "The SME confirmed a different version of these examples",
    )
    items = body.get("confirmations") or []
    require(items, "VALIDATION_FAILED", "confirmations are required")
    saved = 0
    for item in items:
        number = item.get("item")
        require(
            isinstance(number, int) and 1 <= number <= len(row["examples"]),
            "VALIDATION_FAILED",
            "Unknown example",
        )
        require(
            isinstance(item.get("expected_pass"), bool),
            "VALIDATION_FAILED",
            "expected_pass is required",
        )
        agrees = item["expected_pass"] is row["examples"][number - 1]["expected_pass"]
        inserted = ctx.c.execute(
            """INSERT INTO catalog.custom_evaluator_events
               (evaluator_id,version,workspace_id,kind,item,actor_id,actor_name,actor_role,details)
               VALUES (%s,%s,%s,'example_confirmed',%s,%s,%s,'sme',%s) ON CONFLICT DO NOTHING RETURNING id""",
            (
                row["evaluator_id"],
                row["version"],
                ctx.ws,
                number,
                sme["id"],
                sme["name"],
                Jsonb(
                    {"agrees": agrees, "expected_pass": item["expected_pass"], "via": ctx.actor.id}
                ),
            ),
        ).fetchone()
        saved += bool(inserted)
    return {"saved": saved}


def approve(ctx, evaluator_id, version):
    """The RL Admin's own press. Refused until everything in readiness() is met."""
    _admin(ctx)
    row = _version(ctx.c, ctx.ws, evaluator_id, version)
    check = _latest_check(ctx.c, ctx.ws, evaluator_id, version)
    state = readiness(row, check, _events(ctx.c, ctx.ws, evaluator_id, version))
    require(state["approved_by"] is None, "CONFLICT", "This version is already approved")
    require(
        check
        and check["receipt"]["sha256"]
        == jcs_sha256({k: row[k] for k in ("card", "code", "examples", "faults")}),
        "CONFLICT",
        "Run the checks on this version first",
    )
    require(not state["missing"], "CONFLICT", "Not yet: " + " ".join(state["missing"]))
    _person_event(ctx, row, "approved", "rl_admin", {"check_sha256": check["sha256"]})
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "custom_code.approve",
        str(evaluator_id),
        details={"version": version},
    )
    return {"approved": True}


def review_code(ctx, evaluator_id, version):
    """A second person's code review, after the RL Admin's approval, never by the person who approved."""
    ctx.actor.require_person()
    require(ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "Admin or RL Engineer only")
    row = _version(ctx.c, ctx.ws, evaluator_id, version)
    events = _events(ctx.c, ctx.ws, evaluator_id, version)
    approved = next((e for e in events if e["kind"] == "approved"), None)
    require(approved, "CONFLICT", "The RL Admin approves first")
    approver = ctx.c.execute(
        """SELECT actor_id FROM catalog.custom_evaluator_events
           WHERE workspace_id=%s AND evaluator_id=%s AND version=%s AND kind='approved'""",
        (ctx.ws, str(evaluator_id), int(version)),
    ).fetchone()
    require(approver["actor_id"] != ctx.actor.id, "FORBIDDEN", "A second person reviews the code")
    require(
        not any(e["kind"] == "code_reviewed" for e in events),
        "CONFLICT",
        "The code is already reviewed",
    )
    _person_event(ctx, row, "code_reviewed", ctx.actor.profile, {})
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "custom_code.review",
        str(evaluator_id),
        details={"version": version},
    )
    return {"reviewed": True}


def _person_event(ctx, row, kind, role, details):
    ctx.c.execute(
        """INSERT INTO catalog.custom_evaluator_events
           (evaluator_id,version,workspace_id,kind,actor_id,actor_name,actor_role,details)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            row["evaluator_id"],
            row["version"],
            ctx.ws,
            kind,
            ctx.actor.id,
            ctx.actor.name,
            role,
            Jsonb(details),
        ),
    )


# --- the notebook ------------------------------------------------------------------------------------------------


def notebook(ctx, evaluator_id, version):
    _admin(ctx)
    evaluator = _evaluator(ctx.c, ctx.ws, evaluator_id)
    return custom_code.notebook(evaluator, _version(ctx.c, ctx.ws, evaluator_id, version))


def notebook_run(ctx, evaluator_id, version, body):
    """Admin: run one notebook cell in the grading container. Edited code is run, never saved, by this call."""
    _admin(ctx)
    row = _version(ctx.c, ctx.ws, evaluator_id, version)
    cell = body.get("cell")
    require(cell in CELLS, "VALIDATION_FAILED", f"cell is one of {', '.join(CELLS)}")
    code = body.get("code") if isinstance(body.get("code"), str) else row["code"]
    if cell == "try":
        inputs = body.get("inputs")
        require(isinstance(inputs, dict), "VALIDATION_FAILED", "inputs must be a JSON object")
        outcome = sandbox(code, [{"id": "try", "inputs": inputs}])
        results = outcome.get("results") or []
        if outcome.get("load_error") or not results:
            return {
                "lines": [outcome.get("load_error") or "No result."],
                "network": outcome.get("network"),
            }
        first = results[0]
        if not first["ok"]:
            return {"lines": [first["error"]], "network": outcome.get("network")}
        problems = custom_code.result_problems(first["result"])
        return {
            "lines": [f"Result shape: {'; '.join(problems)}"] if problems else [],
            "result": first["result"],
            "network": outcome.get("network"),
        }
    receipt = custom_code.check(row["card"], code, row["examples"], row["faults"], sandbox)
    if cell == "check":
        return {
            "lines": custom_code.check_summary(receipt),
            "network": receipt["contract"]["network"],
        }
    group = receipt[cell]
    good = sum(entry["ok"] for entry in group)
    lines = [
        f"{good} of {len(group)} {'passed' if cell == 'examples' else 'caught'}."
        if group
        else custom_code.check_summary(receipt)[0]
    ]
    for entry in group:
        mark = (
            ("Pass" if cell == "examples" else "Caught")
            if entry["ok"]
            else ("Fail" if cell == "examples" else "Missed")
        )
        reason = (entry.get("result") or {}).get("reason") or entry.get("error") or ""
        lines.append(f"{mark} · {entry['name']} · {reason}")
    return {"lines": lines, "network": receipt["contract"]["network"]}


# --- the drafting job ------------------------------------------------------------------------------------------------


def _progress(job, stage, completed, total, state="running", error=None):
    with system_scope(job["workspace_id"]) as c:
        c.execute(
            "UPDATE catalog.custom_evaluator_jobs SET state=%s,progress=%s,error=%s WHERE id=%s",
            (
                state,
                Jsonb({"stage": stage, "completed": completed, "total": total}),
                error,
                job["id"],
            ),
        )


def _draft(job):
    request = job["request"]
    kind = request["kind"]
    with system_scope(job["workspace_id"]) as c:
        evaluator = _evaluator(c, job["workspace_id"], job["evaluator_id"])
        base = (
            _version(c, job["workspace_id"], job["evaluator_id"], request["from_version"])
            if "from_version" in request
            else None
        )
        number = c.execute(
            "SELECT coalesce(max(version),0)+1 AS n FROM catalog.custom_evaluator_versions WHERE evaluator_id=%s",
            (job["evaluator_id"],),
        ).fetchone()["n"]
    total = {"model_draft": 5, "card_edit": 4, "code_redraft": 3, "notebook_edit": 2}[kind]
    done = 0
    drafting = models()
    used = {}
    if kind == "model_draft":
        _progress(job, "Drafting the card", done, total)
        card = custom_drafting.draft_card(drafting["card"], evaluator["need"])
        used["card"] = drafting["card"].name()
        done += 1
    elif kind == "card_edit":
        card = request["card"]
        used["card"] = f"edited by {job['actor_name']}"
    else:
        card = base["card"]
        used["card"] = base["models"].get("card")
    if kind == "notebook_edit":
        code = request["code"]
        used["code"] = f"edited by {job['actor_name']}"
    else:
        _progress(job, "Drafting the code from the card", done, total)
        code = custom_drafting.draft_code(drafting["code"], card)
        used["code"] = drafting["code"].name()
        done += 1
    _progress(job, "A second model explains the code", done, total)
    explanation = custom_drafting.explain(drafting["explain"], card, code)
    used["explain"] = drafting["explain"].name()
    done += 1
    if kind in ("model_draft", "card_edit"):
        _progress(job, "A separate model writes examples from the card only", done, total)
        examples, faults = custom_drafting.draft_examples(drafting["examples"], card)
        used["examples"] = drafting["examples"].name()
        done += 1
    else:
        examples, faults = base["examples"], base["faults"]
        used["examples"] = base["models"].get("examples")
    _progress(job, "Checking in the no-network grading container", done, total)
    content = {"card": card, "code": code, "examples": examples, "faults": faults}
    with system_scope(job["workspace_id"]) as c:
        row = c.execute(
            """INSERT INTO catalog.custom_evaluator_versions
               (evaluator_id,version,workspace_id,based_on,origin,card,code,explanation,examples,faults,models,
                sha256,created_by_id,created_by_name)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (
                job["evaluator_id"],
                number,
                job["workspace_id"],
                base["version"] if base else None,
                kind,
                Jsonb(card),
                code,
                Jsonb(explanation),
                Jsonb(examples),
                Jsonb(faults),
                Jsonb(used),
                jcs_sha256(content),
                job["actor_id"],
                job["actor_name"],
            ),
        ).fetchone()
        _record_check(c, job["workspace_id"], row, job["actor_name"])
    _progress(job, f"Version {number} drafted and checked", total, total, state="succeeded")


def tick():
    """One queued draft per workspace per call, from the readiness worker loop."""
    with system_scope() as c:
        for workspace in all_workspaces(c):
            set_scope(c, workspace["id"])
            job = c.execute(
                """SELECT * FROM catalog.custom_evaluator_jobs WHERE workspace_id=%s AND state='queued'
                   ORDER BY created_at LIMIT 1""",
                (workspace["id"],),
            ).fetchone()
            if not job:
                continue
            locked = c.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS locked",
                (f"custom-code:{job['id']}",),
            ).fetchone()["locked"]
            if not locked:
                continue
            _progress(job, "Starting", 0, 1)
            try:
                _draft(job)
            except GymError as error:
                _progress(job, "Draft failed", 0, 1, state="failed", error=error.message)
            except (ValueError, KeyError, TypeError) as error:
                log.warning("Custom code draft failed: %s", type(error).__name__)
                _progress(
                    job, "Draft failed", 0, 1, state="failed", error="The draft could not be made."
                )


# --- eval Make ready ---------------------------------------------------------------------------------------------


def resolve(workspace_id, revision_id, work, qualifications):
    """Make ready: an approved and reviewed custom evaluator turns its need Ready; others say what they wait for."""
    with system_scope(workspace_id) as c:
        drafted = {
            row["need_key"]: row
            for row in c.execute(
                "SELECT * FROM catalog.custom_evaluators WHERE workspace_id=%s", (workspace_id,)
            ).fetchall()
        }
        for item in list(work):
            if item.get("evaluator_id") != custom_code.EVALUATOR_ID:
                continue
            evaluator = drafted.get(need_key(revision_id, item["step"], item["field"]))
            if not evaluator:
                item.update(status="Needs converting", gap="No custom evaluator has been drafted.")
                continue
            latest = c.execute(
                """SELECT * FROM catalog.custom_evaluator_versions WHERE evaluator_id=%s
                   ORDER BY version DESC LIMIT 1""",
                (evaluator["id"],),
            ).fetchone()
            if not latest:
                item.update(status="Converting", gap="The custom evaluator is being drafted.")
                continue
            check = _latest_check(c, workspace_id, evaluator["id"], latest["version"])
            state = readiness(
                latest, check, _events(c, workspace_id, evaluator["id"], latest["version"])
            )
            if state["status"] == "Approved" and check["receipt"]["passed"]:
                work.remove(item)
                qualifications[f"custom:{evaluator['id']}:{latest['version']}"] = {
                    "evaluator_sha256": latest["sha256"],
                    "passed": True,
                    "examples_confirmed": True,
                    "check_sha256": check["sha256"],
                }
            else:
                item.update(
                    status=state["status"],
                    custom_evaluator=str(evaluator["id"]),
                    gap=f"Custom evaluator v{latest['version']}: "
                    + (" ".join(state["missing"]) or state["status"]),
                )
