"""Projects (SPEC 07.0a, ARCHITECTURE 6.3 projects.*): ADI Forge exports, imported tasks, selection rules,
overrides with a second person, and the project views with their suggested action.

An RL Gym Project is the ADI Forge project with the same Project ID; it is created by the first export and is on one
template version at a time. An export for a later active version of the same template moves it (D-189, recorded in
projects.project_template_moves); runs and suite versions made before stay on the earlier version as history. Tasks
change only in ADI Forge: an import is immutable, a correction is a new revision.
"""

import hashlib
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import inbox, selection
from anvil.rlgym.catalog.selection import rule_label, short
from anvil.rlgym.common import GymError, audit, emit, require, sha
from anvil.rlgym.integrations import forge_package
from anvil.rlgym.runs import clauses, instructions

CAUSE = {
    "version.revoked": "automatic_revoked",
    "version.emergency_revoked": "automatic_revoked",
    "version.deleted": "automatic_revoked",
    "version.deprecated": "automatic_deprecated",
    "version.failed": "automatic_failed",
    "qualification.failed": "automatic_failed",
    "evaluator.revoked": "automatic_revoked",
    "framework.revoked": "automatic_revoked",
    "evaluator.deprecated": "automatic_deprecated",
}


# --- exports ---------------------------------------------------------------------------------------------------


def package_bytes_match(raw, package_sha256):
    """ADI Forge serves the stored RFC 8785 (JCS) bytes of a package, so `package_sha256` is checked over exactly the
    bytes received, never over a re-serialised parse: a parse and re-dump can change decimals (criterion weights such
    as 0.50 or 1e-7) and so the hash. The local stub serves its own canonical bytes, which hash the same way."""
    return hashlib.sha256(raw).hexdigest() == package_sha256


def test_channel_export_problem(activation, body):
    """A test-channel template activation never satisfies a real project's export: only test_only: true."""
    if (activation or {}).get("channel") == "test" and (body or {}).get("test_only") is not True:
        return "The template is activated on the test channel: only a test_only export may use it"
    return None


def template_hash_matches(activation, t):
    """An export names the activated version by one of its two fingerprints: the RL Gym document's `spec_sha256`, or
    (real Authoring) the joint template-version hash Studio's release recorded as `forge_template_version_hash`.
    Authoring sends its hash in `spec_sha256` or in `template_version_hash`. Either identifies this immutable
    activation; anything else is refused. The project always stores the activation's own `spec_sha256`."""
    sent = {
        t.get(k) for k in ("spec_sha256", "template_version_hash", "forge_template_version_hash")
    } - {
        None,
        "",
    }
    known = {activation["spec_sha256"], activation.get("forge_template_version_hash")} - {None, ""}
    return bool(sent & known)


def latest_map(c, task_import_id):
    """The newest policy_id_map attached to a task import (D-056), or None."""
    return c.execute(
        "SELECT * FROM projects.task_policy_maps WHERE task_import_id=%s ORDER BY received_at DESC, id DESC LIMIT 1",
        (task_import_id,),
    ).fetchone()


def _attach_map(c, ws, task_import_id, export_id, policy_id_map):
    """D-056: append Authoring's policy_id_map for a task import. True if a row was added; the same map as the newest
    one is not added again. Never updates projects.task_imports."""
    if policy_id_map is None:
        return False
    digest = sha(policy_id_map)
    newest = latest_map(c, task_import_id)
    if newest and newest["map_sha256"] == digest:
        return False
    c.execute(
        """INSERT INTO projects.task_policy_maps(id,workspace_id,task_import_id,export_id,policy_id_map,map_sha256,received_at)
           VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())""",
        (str(uuid4()), ws, task_import_id, export_id, Jsonb(policy_id_map), digest),
    )
    return True


# --- D-189: a project moves to a later version of its template ------------------------------------------------------


def template_move_problem(project, t):
    """None when an existing project accepts an export for template `t`: the project's own version, or a later
    version of the same template_id (the same use case carries forward). Otherwise why it is refused. The caller has
    already checked that `t` is an active activation with the export's fingerprint."""
    if project["template_id"] != t["id"]:
        return (
            f"A project belongs to one template: {project['project_id']} is on {project['template_id']}, "
            f"so an export for {t['id']} is refused"
        )
    if int(t["version"]) < project["template_version"]:
        return (
            f"{project['project_id']} is on {project['template_id']} v{project['template_version']}; "
            f"an export for the earlier v{int(t['version'])} is refused"
        )
    return None


def move_project(c, ws, actor, project, activation, t, export_id):
    """Move an existing project to the later activation `t` (D-189). One append-only row records who, from, to and
    why; the project then reads the new version. Template-default environment rules follow the new version's
    defaults and an override is kept; existing evaluator rules carry forward and a criterion the new version adds gets
    its initial rule. Runs (their manifests froze the template), suites, exports, tasks and scores are not touched."""
    pid = project["project_id"]
    src, dst = (
        f"{project['template_id']}@{project['template_version']}",
        f"{t['id']}@{int(t['version'])}",
    )
    reason = f"Authoring export {export_id} moved the project to {dst}"
    c.execute(
        """INSERT INTO projects.project_template_moves(id,workspace_id,project_id,template_id,from_version,from_spec_sha256,
             from_forge_version,to_version,to_spec_sha256,to_forge_version,export_id,moved_by,reason)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            str(uuid4()),
            ws,
            pid,
            project["template_id"],
            project["template_version"],
            project["spec_sha256"],
            project["forge_version"],
            int(t["version"]),
            activation["spec_sha256"],
            int(t["forge_version"]),
            export_id,
            actor.id if hasattr(actor, "id") else str(actor),
            reason,
        ),
    )
    c.execute(
        """UPDATE projects.projects SET template_version=%s, spec_sha256=%s, forge_template_id=%s, forge_version=%s
           WHERE workspace_id=%s AND project_id=%s""",
        (
            int(t["version"]),
            activation["spec_sha256"],
            t.get("forge_template_id") or project["forge_template_id"],
            int(t["forge_version"]),
            ws,
            pid,
        ),
    )
    current = {r["alias"]: r for r in _current_rules(c, ws, pid)}
    changed, kept = [], []
    for b in activation["default_bindings"]:
        r, row = b["rule"], current.get(b["alias"])
        rule = {
            "workspace_id": ws,
            "project_id": pid,
            "contract_id": b["contract_id"],
            "kind": r["kind"],
            "pinned_version_id": r.get("pinned_version_id"),
            "seed_family": r.get("seed_family"),
        }
        if row and row.get("override_id"):
            kept.append(b["alias"])
            continue
        if row and row["template_rule"] == r and row["contract_id"] == b["contract_id"]:
            continue
        pick, code, why = selection.resolve_environment(c, rule)
        note = f"{src} → {dst} · {rule_label(rule)} → {short(pick['id']) if pick else 'nothing (' + why + ')'}"
        if row:
            _replace_rule(
                c,
                "selection_rules",
                "alias",
                row,
                contract_id=b["contract_id"],
                kind=rule["kind"],
                pinned_version_id=rule["pinned_version_id"],
                seed_family=rule["seed_family"],
                template_rule=r,
                resolved_version_id=pick["id"] if pick else None,
                change_cause="automatic_new_version",
                change_note=note,
            )
        else:
            c.execute(
                """INSERT INTO projects.selection_rules(workspace_id,project_id,alias,contract_id,kind,pinned_version_id,seed_family,
                     template_rule,resolved_version_id,change_cause,change_note) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'initial',%s)""",
                (
                    ws,
                    pid,
                    b["alias"],
                    b["contract_id"],
                    rule["kind"],
                    rule["pinned_version_id"],
                    rule["seed_family"],
                    Jsonb(r),
                    pick["id"] if pick else None,
                    f"initial · {note}",
                ),
            )
        changed.append(b["alias"])
    have = {r["criterion_id"] for r in _current_eval_rules(c, ws, pid)}
    added = []
    for cr in c.execute(
        "SELECT * FROM catalog.template_criteria WHERE workspace_id=%s AND template_id=%s AND version=%s",
        (ws, t["id"], int(t["version"])),
    ).fetchall():
        if cr["criterion_id"] in have:
            continue
        rule = {"configuration_id": cr["configuration_id"], "kind": "latest_qualified"}
        pick, code, why = selection.resolve_evaluator(c, ws, rule)
        c.execute(
            """INSERT INTO projects.evaluator_selection_rules(workspace_id,project_id,criterion_id,configuration_id,kind,resolved_version,
                 change_cause,change_note) VALUES(%s,%s,%s,%s,'latest_qualified',%s,'initial',%s)""",
            (
                ws,
                pid,
                cr["criterion_id"],
                cr["configuration_id"],
                pick["version"] if pick else None,
                f"initial · {src} → {dst} · {rule_label(rule)} → {'v' + str(pick['version']) if pick else 'nothing (' + why + ')'}",
            ),
        )
        added.append(cr["criterion_id"])
    moved = {
        "from": src,
        "to": dst,
        "export_id": export_id,
        "environment_rules": changed,
        "kept_overrides": kept,
        "new_criteria": added,
    }
    audit(c, ws, actor, "project.template_moved", pid, reason, moved)
    emit(c, ws, "project.template_moved", f"{pid}:{export_id}", {"project_id": pid, **moved})
    return moved


def template_version_at(c, ws, project, at):
    """(the project's template version at moment `at`, the move that came after it or None) — D-189. Before any move
    a project is on the version its first move left (or its current version when it never moved).

    D-191: "before the move" is judged by the moving export's received time, which is its transaction's start (now()),
    like a suite version's created_at. A suite version the moving export saves in that same transaction is therefore on
    the new version; the move row's own moved_at is a clock time a few milliseconds later and is never compared."""
    moves = c.execute(
        """SELECT m.from_version, m.to_version, m.moved_at, m.export_id, x.received_at
           FROM projects.project_template_moves m
           LEFT JOIN projects.project_exports x
             ON x.workspace_id=m.workspace_id AND x.project_id=m.project_id AND x.export_id=m.export_id
           WHERE m.workspace_id=%s AND m.project_id=%s ORDER BY m.moved_at""",
        (ws, project["project_id"]),
    ).fetchall()
    for m in moves:
        if at < (m.get("received_at") or m["moved_at"]):
            return m["from_version"], m
    return project["template_version"], None


def suite_template_problem(c, ws, project, sv):
    """Why a suite version can't run on the project's current template (D-189): it was made before the project moved
    to a later version, so it stays history; a new suite version is on the new template. None otherwise."""
    version, move = template_version_at(c, ws, project, sv["created_at"])
    if version == project["template_version"]:
        return None
    return (
        f"Suite {sv.get('suite_id')} v{sv.get('version')} was made on {project['template_id']} v{version}; the "
        f"project moved to v{project['template_version']} (Authoring export {move['export_id'] if move else '?'}). "
        "Make a new suite version to run on it"
    )


def receive_export(c, ws, actor, project_id, body):
    """POST /projects/{project_id}/exports (client adi-forge). Idempotent by export hash; tasks deduplicated by
    package hash. Every package is fetched from the ADI Forge stub and checked against its hash before import.
    E-021 / E-022: an `rlgym.project-export.v2` body (a template v2 project's tasks as verified envelopes) is received
    by export_v2, through the same template, project and receipt steps."""
    from anvil.rlgym.projects import export_v2

    if export_v2.is_v2(body):
        return export_v2.receive(c, ws, actor, project_id, body)
    require(
        body.get("schema") == "rlgym.project-export.v1",
        "VALIDATION_FAILED",
        "schema must be rlgym.project-export.v1",
    )
    check_export_fields(body, project_id)
    expected = sha({k: v for k, v in body.items() if k != "export_sha256"})
    require(
        body["export_sha256"] == expected,
        "HASH_MISMATCH",
        "export_sha256 does not match the export body",
        expected=expected,
        got=body["export_sha256"],
    )
    replayed = replayed_export(c, ws, project_id, body)
    if replayed:
        return replayed
    t = body["template"]
    activation = active_template(c, ws, body, t)
    moved = project_for_export(c, ws, actor, project_id, body, activation, t)
    # Verify every package first; nothing is imported from a partially valid export.
    packages, mismatched = {}, []
    for task in body["tasks"]:
        for field in ("task_id", "revision", "package_ref", "package_sha256", "case_selector"):
            require(
                task.get(field) not in (None, ""),
                "VALIDATION_FAILED",
                f"task {field} is required",
                task=task.get("task_id"),
            )
        raw = forge_package(task)
        if not package_bytes_match(raw, task["package_sha256"]):
            mismatched.append(task["task_id"])
        package = json.loads(raw)
        for part in ("actor", "private"):
            require(
                isinstance(package.get(part), dict),
                "VALIDATION_FAILED",
                f"the package needs an {part} object",
                task=task["task_id"],
            )
        packages[task["task_id"]] = package
    require(
        not mismatched,
        "HASH_MISMATCH",
        "Package content does not match package_sha256",
        tasks=mismatched,
    )
    counts = {"new": 0, "superseding": 0, "unchanged": 0, "map_attached": 0}
    blocked, bindable = [], _bindable(c, ws, project_id)
    for task in body["tasks"]:
        existing = c.execute(
            "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND task_id=%s ORDER BY revision DESC",
            (ws, project_id, task["task_id"]),
        ).fetchall()
        same_rev = next((e for e in existing if e["revision"] == int(task["revision"])), None)
        if same_rev:
            require(
                same_rev["package_sha256"] == task["package_sha256"],
                "VALIDATION_FAILED",
                f"{task['task_id']} r{task['revision']} already exists with another package; a correction is a new revision",
            )
            # D-056: a re-export of the same revision may bring Authoring's policy_id_map. It is attached append-only
            # (the import row is never touched); the same map twice is not attached again.
            if _attach_map(c, ws, same_rev["id"], body["export_id"], task.get("policy_id_map")):
                counts["map_attached"] += 1
            else:
                counts["unchanged"] += 1
            continue
        latest = existing[0] if existing else None
        require(
            not latest or int(task["revision"]) > latest["revision"],
            "VALIDATION_FAILED",
            f"{task['task_id']} r{task['revision']} is older than imported r{latest['revision'] if latest else 0}",
        )
        package = packages[task["task_id"]]
        for part in ("actor", "private"):
            c.execute(
                """INSERT INTO projects.task_payloads(package_sha256,workspace_id,part,content,content_sha256) VALUES(%s,%s,%s,%s,%s)
                   ON CONFLICT DO NOTHING""",
                (task["package_sha256"], ws, part, Jsonb(package[part]), sha(package[part])),
            )
        state, reason = ("ready", None) if bindable["ok"] else ("blocked", bindable["reason"])
        if not bindable["ok"]:
            blocked.append(
                {
                    "task_id": task["task_id"],
                    "reason": "BINDING_UNRESOLVED",
                    "alias": bindable["alias"],
                }
            )
        # D-007: a task the agent cannot be given (no assignment, no sections) is kept but blocked, never run.
        no_instructions = instructions.problem(package["actor"])
        if no_instructions:
            state, reason = "blocked", f"TASK_NO_INSTRUCTIONS: {no_instructions}"
            blocked.append({"task_id": task["task_id"], "reason": "TASK_NO_INSTRUCTIONS"})
        from anvil.rlgym.projects import task_keys
        from anvil.rlgym.scoring import s7

        rubric = task_keys.rubric_of(package["private"])
        if isinstance(rubric, dict) and "diagnostic_checks" in rubric:
            _, why = s7.profile(rubric)
            if why:
                state, reason = "blocked", f"TASK_RUBRIC_INVALID: {why}"
                blocked.append({"task_id": task["task_id"], "reason": "TASK_RUBRIC_INVALID"})
        # E-002: the export's selected clause versions (approved-task-export.v1 policy_clauses, optional). An invalid
        # clause blocks the task here, so a run never meets it.
        policy_clauses = task.get("policy_clauses") or None
        bad_clause = clauses.problems(policy_clauses)
        if bad_clause:
            state, reason = "blocked", f"CLAUSE_INVALID: {bad_clause}"
            blocked.append({"task_id": task["task_id"], "reason": "CLAUSE_INVALID"})
        import_id = str(uuid4())
        c.execute(
            """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,package_sha256,
                 case_selector,actor_payload,private_payload,state,state_reason,corrects_id,sme_batch_id,complexity,archetype,
                 policy_clauses,policy_id_map)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                import_id,
                ws,
                project_id,
                body["export_id"],
                task["task_id"],
                int(task["revision"]),
                task.get("title") or task["task_id"],
                task["package_ref"],
                task["package_sha256"],
                Jsonb(task["case_selector"]),
                f"rlgym-pkg://{task['package_sha256']}/actor",
                f"rlgym-pkg://{task['package_sha256']}/private",
                state,
                reason,
                latest["id"] if latest else None,
                task.get("sme_batch_id"),
                # Slice tags (2.12): the private part of the authored package (S1 lists of the template).
                package["private"].get("complexity"),
                package["private"].get("archetype"),
                Jsonb(policy_clauses) if policy_clauses else None,
                # D-056: the map is kept in projects.task_policy_maps (below), not in this column (left unused).
                None,
            ),
        )
        # D-056: Authoring's map from its S4 rule ids to the environment's policy ids (optional, kept as sent; checked
        # against the environment at reset, never at import, so it can't block a task).
        _attach_map(c, ws, import_id, body["export_id"], task.get("policy_id_map"))
        if latest:
            c.execute(
                "UPDATE projects.task_imports SET state='superseded', state_reason=%s WHERE id=%s",
                (f"superseded by r{task['revision']} in {body['export_id']}", latest["id"]),
            )
            emit(
                c,
                ws,
                "task.superseded",
                f"{project_id}:{task['task_id']}",
                {
                    "project_id": project_id,
                    "task_id": task["task_id"],
                    "revision": latest["revision"],
                },
            )
            counts["superseding"] += 1
        else:
            counts["new"] += 1
    return finish_export(c, ws, actor, project_id, body, counts, blocked, bindable, moved)


def check_export_fields(body, project_id):
    """The fields every export version carries: the path's project, test_only, and the required parts."""
    require(
        body.get("project_id") == project_id,
        "VALIDATION_FAILED",
        "project_id in body and path differ",
        field="project_id",
    )
    # Authoring's test-only marker (Project.testOnly → export `test_only`).
    require(
        body.get("test_only") in (None, True, False),
        "VALIDATION_FAILED",
        "test_only must be true or false",
        field="test_only",
    )
    for field in ("project_name", "template", "export_id", "tasks", "export_sha256"):
        require(
            body.get(field) not in (None, ""),
            "VALIDATION_FAILED",
            f"{field} is required",
            field=field,
        )


def replayed_export(c, ws, project_id, body):
    """The stored receipt (marked replayed) when this exact export was received before; IDEMPOTENCY_CONFLICT when its
    export_id came with other content; None for a new export."""
    same = c.execute(
        "SELECT receipt FROM projects.project_exports WHERE workspace_id=%s AND project_id=%s AND export_sha256=%s",
        (ws, project_id, body["export_sha256"]),
    ).fetchone()
    if same:
        return {**same["receipt"], "replayed": True}
    clash = c.execute(
        "SELECT 1 FROM projects.project_exports WHERE workspace_id=%s AND project_id=%s AND export_id=%s",
        (ws, project_id, body["export_id"]),
    ).fetchone()
    require(
        not clash,
        "IDEMPOTENCY_CONFLICT",
        f"Export {body['export_id']} was already received with different content",
    )
    return None


def active_template(c, ws, body, t):
    """The activation an export names: active in this workspace, on a channel the export may use, with the export's
    fingerprint. Raises otherwise; nothing is imported."""
    activation = c.execute(
        "SELECT * FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s AND version=%s",
        (ws, t["id"], int(t["version"])),
    ).fetchone()
    if not activation or activation["state"] != "active":
        raise GymError(
            "TEMPLATE_NOT_ACTIVE",
            f"Template {t['id']} v{t['version']} is not active in this workspace",
        )
    why = test_channel_export_problem(activation, body)
    if why:
        raise GymError("TEMPLATE_TEST_CHANNEL", why)
    require(
        template_hash_matches(activation, t),
        "HASH_MISMATCH",
        "The export's template fingerprint differs from the activated Studio release",
        activated=activation["spec_sha256"],
        activated_forge_version_hash=activation.get("forge_template_version_hash"),
        exported=t.get("spec_sha256"),
    )
    return activation


def project_for_export(c, ws, actor, project_id, body, activation, t):
    """Create the project on its first export, or move it to a later active version of the same template (D-189);
    mark it test-only when the export says so. Returns the move record (None when nothing moved)."""
    project = c.execute(
        "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
        (ws, project_id),
    ).fetchone()
    moved = None
    if project:
        # D-189: the same use case carries forward. A later active version of the same template moves the project
        # (recorded append-only); a different template, or an earlier version, is refused.
        why = template_move_problem(project, t)
        require(not why, "VALIDATION_FAILED", why)
        if int(t["version"]) > project["template_version"]:
            moved = move_project(c, ws, actor, project, activation, t, body["export_id"])
    else:
        mode = (body.get("project_config") or {}).get("mode", activation["mode"])
        c.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,forge_template_id,
                 forge_version,mode,config,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'blocked')""",
            (
                ws,
                project_id,
                body["project_name"],
                t["id"],
                int(t["version"]),
                activation["spec_sha256"],
                t["forge_template_id"],
                int(t["forge_version"]),
                mode,
                Jsonb(body.get("project_config") or {}),
            ),
        )
    if body.get("test_only") is True:
        # Sticky: a test-only project stays labelled TEST (a later export can't silently unlabel it).
        marked = c.execute(
            "UPDATE projects.projects SET test_only=true WHERE workspace_id=%s AND project_id=%s AND NOT test_only RETURNING project_id",
            (ws, project_id),
        ).fetchone()
        if marked:
            audit(
                c,
                ws,
                actor,
                "project.test_only",
                project_id,
                "Authoring marked the project test-only",
            )
    if not project:
        # After the test_only mark, so a test-only project's first rules can resolve Studio's test channel.
        _initial_rules(c, ws, project_id, activation)
        audit(
            c,
            ws,
            actor,
            "project.created",
            project_id,
            details={"template": f"{t['id']}@{t['version']}"},
        )
    return moved


def finish_export(
    c, ws, actor, project_id, body, counts, blocked, bindable, moved, *, pilot_preparation=None
):
    """After an export's tasks are stored: project state, the default suite, the receipt, events, audit."""
    from anvil.rlgym.common import Actor
    from anvil.rlgym.suites import service as suites

    refresh_state(c, ws, project_id)
    default_suite = suites.ensure_default(
        c, ws, Actor("rlgym", "system", "RL Gym"), project_id, body["project_name"]
    )
    receipt = {
        "project_id": project_id,
        "export_id": body["export_id"],
        # D-056: map_attached appears only when an export attached a map, so other receipts keep their shape.
        **{k: v for k, v in counts.items() if k != "map_attached" or v},
        "blocked": blocked,
        "default_suite_version": default_suite,
        # D-189: only when this export moved the project, so other receipts keep their shape.
        **({"template_moved": moved} if moved else {}),
        **({"pilot_preparation": pilot_preparation} if pilot_preparation else {}),
        **(
            {"protected_diagnostics": True}
            if any("diagnostic_references" in t for t in body["tasks"])
            else {}
        ),
    }
    receipt["receipt_sha256"] = sha(receipt)
    c.execute(
        """INSERT INTO projects.project_exports(workspace_id,project_id,export_id,export_sha256,new_count,superseding_count,unchanged_count,
             blocked_count,reason,blocked,receipt,receipt_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            ws,
            project_id,
            body["export_id"],
            body["export_sha256"],
            counts["new"],
            counts["superseding"],
            counts["unchanged"],
            len(blocked),
            body.get("reason"),
            Jsonb(blocked),
            Jsonb(receipt),
            receipt["receipt_sha256"],
        ),
    )
    status = refresh_state(c, ws, project_id)
    ready = c.execute(
        "SELECT count(*) n FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND state='ready'",
        (ws, project_id),
    ).fetchone()["n"]
    changed = counts["new"] + counts["superseding"]
    emit(
        c,
        ws,
        "project.exported",
        f"{project_id}:{body['export_id']}",
        {
            "project_id": project_id,
            "project_name": body["project_name"],
            "export_id": body["export_id"],
            **counts,
            "blocked": blocked,
            "ready_tasks": ready if (changed and status == "ready") else 0,
            "ready_reason": (
                f"{counts['superseding']} corrected tasks arrived in {body['export_id']}"
                if counts["superseding"]
                else f"{ready} ready tasks from {body['export_id']}; never run"
            ),
        },
    )
    if blocked:
        emit(
            c,
            ws,
            "task.blocked",
            project_id,
            {
                "project_id": project_id,
                "count": len(blocked),
                "reason": bindable["reason"] or "; ".join(sorted({b["reason"] for b in blocked})),
            },
        )
    audit(
        c,
        ws,
        actor,
        "project.export_received",
        f"{project_id}:{body['export_id']}",
        body.get("reason"),
        receipt,
    )
    # Corrected revisions after SME review link back to their batch (07.9 step 5).
    from anvil.rlgym.results import sme

    sme.on_export(c, ws, project_id, [t.get("sme_batch_id") for t in body["tasks"]])
    return receipt


def _initial_rules(c, ws, project_id, activation):
    for b in activation["default_bindings"]:
        r = b["rule"]
        rule = {
            "workspace_id": ws,
            "project_id": project_id,
            "contract_id": b["contract_id"],
            "kind": r["kind"],
            "pinned_version_id": r.get("pinned_version_id"),
            "seed_family": r.get("seed_family"),
        }
        pick, code, reason = selection.resolve_environment(c, rule)
        c.execute(
            """INSERT INTO projects.selection_rules(workspace_id,project_id,alias,contract_id,kind,pinned_version_id,seed_family,
                 template_rule,resolved_version_id,change_cause,change_note) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'initial',%s)""",
            (
                ws,
                project_id,
                b["alias"],
                b["contract_id"],
                rule["kind"],
                rule["pinned_version_id"],
                rule["seed_family"],
                Jsonb(r),
                pick["id"] if pick else None,
                f"initial · {rule_label(rule)} → {short(pick['id']) if pick else 'nothing (' + reason + ')'}",
            ),
        )
    for cr in c.execute(
        "SELECT * FROM catalog.template_criteria WHERE workspace_id=%s AND template_id=%s AND version=%s",
        (ws, activation["template_id"], activation["version"]),
    ).fetchall():
        rule = {"configuration_id": cr["configuration_id"], "kind": "latest_qualified"}
        pick, code, reason = selection.resolve_evaluator(c, ws, rule)
        c.execute(
            """INSERT INTO projects.evaluator_selection_rules(workspace_id,project_id,criterion_id,configuration_id,kind,resolved_version,
                 change_cause,change_note) VALUES(%s,%s,%s,%s,'latest_qualified',%s,'initial',%s)""",
            (
                ws,
                project_id,
                cr["criterion_id"],
                cr["configuration_id"],
                pick["version"] if pick else None,
                f"initial · Latest qualified → {'v' + str(pick['version']) if pick else 'nothing'}",
            ),
        )


def _current_rules(c, ws, project_id):
    return c.execute(
        "SELECT * FROM projects.selection_rules WHERE workspace_id=%s AND project_id=%s AND valid_to IS NULL ORDER BY alias",
        (ws, project_id),
    ).fetchall()


def _current_eval_rules(c, ws, project_id):
    return c.execute(
        "SELECT * FROM projects.evaluator_selection_rules WHERE workspace_id=%s AND project_id=%s AND valid_to IS NULL ORDER BY criterion_id",
        (ws, project_id),
    ).fetchall()


def _bindable(c, ws, project_id):
    for rule in _current_rules(c, ws, project_id):
        pick, code, reason = selection.resolve_environment(c, rule)
        if not pick:
            return {"ok": False, "alias": rule["alias"], "code": code, "reason": reason}
    return {"ok": True, "alias": None, "code": None, "reason": None}


# --- reselection -----------------------------------------------------------------------------------------------


def _replace_rule(c, table, keycol, row, **changes):
    c.execute(
        f"UPDATE projects.{table} SET valid_to=clock_timestamp() WHERE workspace_id=%s AND project_id=%s AND {keycol}=%s AND valid_to IS NULL",
        (row["workspace_id"], row["project_id"], row[keycol]),
    )
    new = {**row, **changes}
    new.pop("valid_from", None)
    new.pop("valid_to", None)
    cols = list(new.keys())
    values = [Jsonb(v) if isinstance(v, (dict, list)) else v for v in new.values()]
    c.execute(
        f"INSERT INTO projects.{table}({','.join(cols)}) VALUES({','.join(['%s'] * len(cols))})",
        values,
    )


def reselect_project(c, ws, project, trigger=None):
    if project["state"] != "archived":
        project = c.execute(
            "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR NO KEY UPDATE",
            (ws, project["project_id"]),
        ).fetchone()
        if project is None:
            return None
    if project["state"] == "archived":
        return {
            "project_id": project["project_id"],
            "name": project["name"],
            "env_changed": False,
            "evaluator_changed": False,
            "state": "archived",
        }
    trigger = trigger or {}
    pid = project["project_id"]
    cause = CAUSE.get(trigger.get("event"), "automatic_new_version")
    env_changed = eval_changed = False
    problems, stopped = [], []
    for rule in _current_rules(c, ws, pid):
        pick, code, reason = selection.resolve_environment(c, rule)
        new = pick["id"] if pick else None
        if (
            trigger.get("urgent")
            and rule["resolved_version_id"] == trigger.get("version_id")
            and new != rule["resolved_version_id"]
        ):
            stopped.append({"alias": rule["alias"], "rule": rule, "now": new})
        if new != rule["resolved_version_id"]:
            why = {
                "automatic_revoked": f"{short(rule['resolved_version_id'])} revoked",
                "automatic_failed": f"{short(rule['resolved_version_id'])} failed re-qualification",
                "automatic_deprecated": f"{short(rule['resolved_version_id'])} deprecated",
            }.get(cause, f"{short(new)} qualified")
            note = f"{short(rule['resolved_version_id'])} → {short(new)} · automatic · {rule_label(rule)} · {why}"
            _replace_rule(
                c,
                "selection_rules",
                "alias",
                rule,
                resolved_version_id=new,
                change_cause=cause,
                change_note=note,
            )
            emit(
                c,
                ws,
                "binding.changed",
                f"{pid}:{rule['alias']}",
                {
                    "project_id": pid,
                    "alias": rule["alias"],
                    "from": rule["resolved_version_id"],
                    "to": new,
                    "resolved": new is not None,
                    "cause": cause,
                    "note": note,
                },
            )
            env_changed = True
            if new:
                inbox.close_for_version(c, ws, rule["contract_id"], new)
        if not pick:
            problems.append({"alias": rule["alias"], "code": code, "reason": reason, "rule": rule})
    for rule in _current_eval_rules(c, ws, pid):
        pick, code, reason = selection.resolve_evaluator(c, ws, rule)
        new = pick["version"] if pick else None
        if new != rule["resolved_version"]:
            note = (
                f"v{rule['resolved_version']} → {'v' + str(new) if new else 'nothing'} · automatic · {rule_label(rule)}"
                + (
                    " · new leaderboard cohort"
                    if new
                    else " · admission refuses runs that need it (B4)"
                )
            )
            _replace_rule(
                c,
                "evaluator_selection_rules",
                "criterion_id",
                rule,
                resolved_version=new,
                change_cause=cause
                if cause in ("automatic_revoked", "automatic_deprecated")
                else "automatic_new_version",
                change_note=note,
                changed_by="rlgym",
            )
            emit(
                c,
                ws,
                "binding.changed",
                f"{pid}:{rule['criterion_id']}",
                {
                    "project_id": pid,
                    "criterion": rule["criterion_id"],
                    "from": rule["resolved_version"],
                    "to": new,
                    "resolved": new is not None,
                    "note": note,
                },
            )
            eval_changed = True
        if not pick:
            problems.append({"criterion": rule["criterion_id"], "code": code, "reason": reason})
    before = project["state"]
    after = refresh_state(c, ws, pid)
    if trigger.get("urgent") and stopped:
        for p in stopped:
            emit(
                c,
                ws,
                "project.blocked" if not p["now"] else "environment.stopped",
                f"{pid}:{p['alias']}",
                {
                    "project_id": pid,
                    "alias": p["alias"],
                    "urgent": True,
                    "code": "urgent",
                    "reason": f"{short(trigger['version_id'])} failed re-qualification; "
                    + (
                        f"now selecting {short(p['now'])}"
                        if p["now"]
                        else "nothing can be selected"
                    ),
                },
            )
    elif after == "blocked" and before != "blocked":
        for p in problems:
            if "alias" in p:
                emit(
                    c,
                    ws,
                    "project.blocked",
                    f"{pid}:{p['alias']}",
                    {
                        "project_id": pid,
                        "alias": p["alias"],
                        "code": p["code"],
                        "reason": f"{project['name']}: {p['reason']}",
                        "urgent": bool(trigger.get("urgent")),
                    },
                )
    for p in stopped:
        _auto_environment_defect(c, ws, project, p, trigger)
    for p in problems:
        if (
            "alias" in p
            and p["code"] == "B2"
            and not any(s["alias"] == p["alias"] for s in stopped)
        ):
            _auto_environment_defect(c, ws, project, p, trigger)
    return {
        "project_id": pid,
        "name": project["name"],
        "env_changed": env_changed,
        "evaluator_changed": eval_changed,
        "state": after,
    }


def _auto_environment_defect(c, ws, project, problem, trigger):
    """B2: nothing can be selected. The RL Gym sends an environment_defect item by itself (urgent when the version
    failed re-qualification)."""
    version = trigger.get("version_id") or problem["rule"]["resolved_version_id"]
    if not version:
        return
    failed = [ch for ch in trigger.get("checks", []) if ch.get("result") == "fail"]
    try:
        inbox.create(
            c,
            ws,
            "rlgym",
            {
                "kind": "environment_defect",
                "template_id": project["template_id"],
                "version": project["template_version"],
                "environment_version": version,
                "project_id": project["project_id"],
                "summary": (
                    f"{short(version)} failed re-qualification ({', '.join(ch['name'] for ch in failed) or 'check failed'}); "
                    f"the RL Gym stopped selecting it. "
                    + (
                        f"{project['name']} moved to {short(problem['now'])} automatically ({rule_label(problem['rule'])})."
                        if problem.get("now")
                        else f"No qualified version of {problem['rule']['contract_id']} remains: {project['name']} is Blocked."
                    )
                ),
                "evidence": {
                    "receipt_id": trigger.get("receipt_id"),
                    "failed_checks": failed,
                    "likely_cause": failed[0].get("likely_cause") if failed else None,
                    "impact": {
                        "projects": [project["project_id"]],
                        "blocked_tasks": _task_count(c, ws, project["project_id"]),
                    },
                },
            },
            urgent=bool(trigger.get("urgent")),
        )
    except GymError as exc:
        if exc.code != "CONFLICT":
            raise


def reselect_all(c, ws, trigger=None):
    out = []
    for project in c.execute(
        "SELECT * FROM projects.projects WHERE workspace_id=%s ORDER BY project_id", (ws,)
    ).fetchall():
        selected = reselect_project(c, ws, project, trigger)
        if selected is not None:
            out.append(selected)
    return out


def _task_count(c, ws, pid):
    return c.execute(
        "SELECT count(*) n FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND state IN ('ready','blocked')",
        (ws, pid),
    ).fetchone()["n"]


def compiled_project_state(c, ws, project):
    """Resolve a compiled project from its own frozen scope and current qualification."""
    if project["state"] == "archived":
        return "archived", project["state_reason"]
    activation = project_compilation(c, ws, project)
    if not activation:
        return "blocked", "No exact compiled activation is installed for this project."
    receipt = activation["receipt"]
    if receipt["state"] == "revoked":
        return "revoked", "Template version revoked: no new runs"
    if receipt["state"] != "active":
        return "blocked", f"The exact compiled activation is {receipt['state']}."
    if receipt.get("template_sha256") != project["spec_sha256"]:
        return "blocked", "The compiled template fingerprint differs from the project."
    source = project["config"].get("authoring_export") or {}
    bundle = activation["bundle_sha256"]
    if (
        project["test_only"]
        or source.get("template", {}).get("bundle_sha256") != bundle
        or not source.get("release_sha256")
        or not source.get("manifest_sha256")
    ):
        return "blocked", "Awaiting a verified ordinary project binding and saved suite."
    saved = c.execute(
        """SELECT 1 FROM suites.suite_versions AS v
           JOIN suites.data_plans AS d ON d.suite_version_id=v.id AND d.workspace_id=v.workspace_id
           JOIN catalog.environment_versions AS e ON e.id=v.planned_on_env_version
           WHERE v.workspace_id=%s AND v.project_id=%s AND v.state='saved' AND v.suite_sha256 IS NOT NULL
             AND d.governed_scope->>'bundle_sha256'=%s
             AND d.governed_scope->>'source_protocol_sha256'=%s
             AND d.governed_scope->>'release_sha256'=%s
             AND d.governed_scope->>'manifest_sha256'=%s
             AND d.governed_scope->>'environment_version'=e.id
             AND d.enterprise_metrics->>'environment_version'=e.id AND e.state='qualified'
             AND (SELECT r.result FROM catalog.qualification_receipts AS r
                  WHERE r.subject_kind='environment_version' AND r.subject_id=e.id
                  ORDER BY r.issued_at DESC LIMIT 1)='qualified'
           LIMIT 1""",
        (
            ws,
            project["project_id"],
            bundle,
            activation["envelope"]["metric_protocol_ref"]["sha256"],
            source["release_sha256"],
            source["manifest_sha256"],
        ),
    ).fetchone()
    if not saved:
        return (
            "blocked",
            "No saved suite has the exact project binding and a qualified environment.",
        )
    return ("running" if project["state"] == "running" else "ready"), None


def v4_readiness(c, ws, project):
    """Resolve readiness from the same checks used by the Rules, Data and Suite pages."""
    from anvil.rlgym.catalog import environment_readiness, retirement
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.zen_grading import readiness
    from anvil.rlgym.zen_grading import service as zen

    pid = project["project_id"]
    arrival = project["config"]["v4_arrival"]
    state = zen._state(c, ws, pid)
    if readiness.rule_blockers(c, ws, pid, state):
        return "blocked", "Make the rules ready for a run."
    release = arrival["template"]["release_id"]
    datasets = c.execute(
        """SELECT id,sha256,document FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s AND document->'bank'->>'release_id'=%s
           ORDER BY version DESC""",
        (ws, pid, release),
    ).fetchall()
    for row in datasets:
        if jcs_sha256(row["document"]) != row["sha256"]:
            continue
        try:
            if readiness.dataset_part(c, ws, pid, row, state, arrival)["ready"]:
                break
        except GymError as error:
            if error.code != "HASH_MISMATCH":
                raise
    else:
        return "blocked", "Make a data set ready for a run."
    try:
        retirement.require_release(c, release)
        environment, _ = environment_readiness.fitted_environment(c, release)
    except GymError as error:
        return "blocked", error.message
    if environment is None:
        return "blocked", "Qualify an environment for the project."
    return "ready", None


def v4_project_state(c, ws, project):
    """Read active runs from their source so terminal runs immediately release the badge."""
    if project["state"] == "archived":
        return "archived", project["state_reason"]
    if c.execute(
        """SELECT 1 FROM results.v4_runs WHERE workspace_id=%s AND project_id=%s
           AND state IN ('queued','running') LIMIT 1""",
        (ws, project["project_id"]),
    ).fetchone():
        return "running", None
    return v4_readiness(c, ws, project)


def refresh_state(c, ws, pid):
    project = c.execute(
        "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR NO KEY UPDATE",
        (ws, pid),
    ).fetchone()
    if project["state"] == "archived":
        return "archived"
    binding = project.get("config") or {}
    if binding.get("v4_arrival") or binding.get("bundle_sha256"):
        # Store V4 readiness. The project view reads the run lifecycle from results.v4_runs.
        state, reason = (
            v4_readiness(c, ws, project) if binding.get("v4_arrival")
            else compiled_project_state(c, ws, project)
        )
        if (state, reason) != (project["state"], project.get("state_reason")):
            c.execute(
                "UPDATE projects.projects SET state=%s, state_reason=%s WHERE workspace_id=%s AND project_id=%s",
                (state, reason, ws, pid),
            )
        return state
    activation = c.execute(
        "SELECT state FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s AND version=%s",
        (ws, project["template_id"], project["template_version"]),
    ).fetchone()
    reasons = []
    if not activation or activation["state"] == "revoked":
        state = "revoked"
        reasons.append("Template version revoked: no new runs")
    else:
        for rule in _current_rules(c, ws, pid):
            pick, code, reason = selection.resolve_environment(c, rule)
            if not pick:
                reasons.append(f"{code} · {rule['alias']}: {reason}")
        for rule in _current_eval_rules(c, ws, pid):
            pick, code, reason = selection.resolve_evaluator(c, ws, rule)
            if not pick:
                reasons.append(f"{code} · {rule['criterion_id']}: {reason}")
        state = "blocked" if reasons else ("running" if project["state"] == "running" else "ready")
    env_ok = not any(r.startswith(("B1", "B2", "B3")) for r in reasons) and state != "revoked"
    task_state, task_reason = (
        ("ready", None)
        if env_ok
        else (
            "blocked",
            "BINDING_UNRESOLVED: "
            + "; ".join(r for r in reasons if r.startswith(("B1", "B2", "B3"))),
        )
    )
    # Only the binding moves a task between ready and blocked. A task blocked for its own content stays blocked: that
    # revision can never run, whatever the binding. Every content reason starts with its code, TASK_… (no instructions;
    # E-022's sections, cases, keys, rubric) or CLAUSE_…; a binding reason never does.
    flipped = c.execute(
        r"""UPDATE projects.task_imports SET state=%s, state_reason=%s WHERE workspace_id=%s AND project_id=%s
           AND state IN ('ready','blocked') AND state<>%s
           AND coalesce(state_reason,'') NOT LIKE 'TASK\_%%'
           AND coalesce(state_reason,'') NOT LIKE 'CLAUSE\_%%' RETURNING task_id""",
        (task_state, task_reason, ws, pid, task_state),
    ).fetchall()
    if flipped:
        emit(
            c,
            ws,
            "task.ready" if task_state == "ready" else "task.blocked",
            pid,
            {"project_id": pid, "count": len(flipped), "reason": task_reason},
        )
    c.execute(
        "UPDATE projects.projects SET state=%s, state_reason=%s WHERE workspace_id=%s AND project_id=%s",
        (state, "; ".join(reasons) or None, ws, pid),
    )
    # A suite draft follows the project's ready tasks (a draft made while a task was blocked gains it once it's ready).
    from anvil.rlgym.suites.service import sync_drafts

    sync_drafts(c, ws, pid)
    return state


# --- overrides -------------------------------------------------------------------------------------------------


def _normalise_rule(contract_id, to_rule):
    kind = to_rule.get("kind")
    require(
        kind in ("pinned", "same_data", "latest"),
        "VALIDATION_FAILED",
        "Rule kind must be pinned, same_data or latest",
        field="to_rule.kind",
    )
    rule = {
        "contract_id": contract_id,
        "kind": kind,
        "pinned_version_id": None,
        "seed_family": None,
    }
    if kind == "pinned":
        require(
            to_rule.get("pinned_version_id"),
            "VALIDATION_FAILED",
            "A pinned rule names a version",
            field="to_rule.pinned_version_id",
        )
        require(
            to_rule["pinned_version_id"].startswith(contract_id + "@"),
            "BINDING_INCOMPATIBLE",
            "The version belongs to another contract",
        )
        rule["pinned_version_id"] = to_rule["pinned_version_id"]
    if kind == "same_data":
        require(
            to_rule.get("seed_family"),
            "VALIDATION_FAILED",
            "A same-data rule names a seed family",
            field="to_rule.seed_family",
        )
        rule["seed_family"] = to_rule["seed_family"]
    return rule


def _rule_json(rule):
    return {
        k: rule.get(k)
        for k in ("kind", "pinned_version_id", "seed_family")
        if rule.get(k) is not None
    }


def rule_options(c, ws, pid, alias):
    """Rules a person may request: those that select a qualified version of the same contract."""
    current = next((r for r in _current_rules(c, ws, pid) if r["alias"] == alias), None)
    if not current:
        raise GymError("NOT_FOUND", "Alias not found")
    versions = selection.selectable_environments(c, current["contract_id"])
    options = []
    for fam in sorted({v["seed_family"] for v in versions}):
        options.append({"kind": "same_data", "seed_family": fam})
    for v in versions:
        options.append({"kind": "pinned", "pinned_version_id": v["id"]})
    if versions:
        options.append({"kind": "latest"})
    out = []
    for o in options:
        rule = {"contract_id": current["contract_id"], **o}
        pick, _, _ = selection.resolve_environment(
            c, {"pinned_version_id": None, "seed_family": None, **rule}
        )
        same = _rule_json(current) == _rule_json(rule)
        out.append(
            {
                **o,
                "label": rule_label({"pinned_version_id": None, "seed_family": None, **rule}),
                "selects": pick["id"],
                "cases": (pick["case_catalog"] or {}).get("cases"),
                "current": same,
            }
        )
    return out


def request_override(c, ws, actor, body):
    actor.require_person()
    pid, alias = body.get("project_id"), body.get("alias")
    reason = (body.get("reason") or "").strip()
    require(reason, "VALIDATION_FAILED", "A reason is required", field="reason")
    project = get_project_row(c, ws, pid)
    current = next((r for r in _current_rules(c, ws, pid) if r["alias"] == alias), None)
    require(current, "VALIDATION_FAILED", "Unknown alias", field="alias")
    rule = _normalise_rule(current["contract_id"], body.get("to_rule") or {})
    require(
        _rule_json(rule) != _rule_json(current),
        "VALIDATION_FAILED",
        "The requested rule is the current rule",
    )
    pick, code, why = selection.resolve_environment(c, rule)
    if not pick:
        raise GymError(
            "BINDING_INCOMPATIBLE", f"The requested rule selects nothing ({why})", {"code": code}
        )
    from_pick, _, _ = selection.resolve_environment(c, current)
    from_family = from_pick["seed_family"] if from_pick else current["seed_family"]
    data_change = from_family is not None and pick["seed_family"] != from_family
    if c.execute(
        "SELECT 1 FROM projects.rule_overrides WHERE workspace_id=%s AND project_id=%s AND alias=%s AND decision='requested'",
        (ws, pid, alias),
    ).fetchone():
        raise GymError("CONFLICT", "An override request is already waiting for this alias")
    n = (
        c.execute(
            "SELECT count(*) n FROM projects.rule_overrides WHERE workspace_id=%s", (ws,)
        ).fetchone()["n"]
        + 1
    )
    oid = str(uuid4())
    row = c.execute(
        """INSERT INTO projects.rule_overrides(id,short_id,workspace_id,project_id,alias,from_rule,to_rule,from_version_id,to_version_id,
             data_change,reason,requested_by,decision) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'requested') RETURNING *""",
        (
            oid,
            f"ov-{n:02d}",
            ws,
            pid,
            alias,
            Jsonb(_rule_json(current)),
            Jsonb(_rule_json(rule)),
            from_pick["id"] if from_pick else None,
            pick["id"],
            data_change,
            reason,
            actor.id,
        ),
    ).fetchone()
    summary = f"{rule_label(current)} → {rule_label(rule)} (selects {short(pick['id'])})"
    audit(
        c,
        ws,
        actor,
        "rule_override.requested",
        row["short_id"],
        reason,
        {"project_id": pid, "alias": alias, "to_rule": _rule_json(rule)},
    )
    emit(
        c,
        ws,
        "rule_override.requested",
        row["short_id"],
        {
            "override_id": row["short_id"],
            "project_id": pid,
            "project_name": project["name"],
            "alias": alias,
            "summary": summary,
            "requested_by_name": actor.name,
        },
    )
    return row


def decide_override(c, ws, actor, short_id, body):
    actor.require_person()
    decision = body.get("decision")
    note = (body.get("note") or "").strip()
    require(
        decision in ("approved", "rejected"),
        "VALIDATION_FAILED",
        "decision must be approved or rejected",
        field="decision",
    )
    row = c.execute(
        "SELECT * FROM projects.rule_overrides WHERE workspace_id=%s AND short_id=%s FOR UPDATE",
        (ws, short_id),
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "Override not found")
    require(row["decision"] == "requested", "CONFLICT", f"Override already {row['decision']}")
    require(actor.binding_approver, "FORBIDDEN", "Only a binding approver may decide an override")
    require(
        str(row["requested_by"]) != actor.id,
        "VALIDATION_FAILED",
        "A different person must decide: you requested this override",
        field="decided_by",
    )
    if decision == "rejected":
        require(note, "VALIDATION_FAILED", "A decision note is required to reject", field="note")
        c.execute(
            "UPDATE projects.rule_overrides SET decision='rejected', decided_by=%s, decided_at=now(), decision_note=%s WHERE id=%s",
            (actor.id, note, row["id"]),
        )
    else:
        ack = bool(body.get("new_cohort_acknowledged"))
        require(
            not row["data_change"] or ack,
            "VALIDATION_FAILED",
            "The seed family changes: tick 'I understand results will start a new cohort'",
            field="new_cohort_acknowledged",
        )
        current = next(
            r for r in _current_rules(c, ws, row["project_id"]) if r["alias"] == row["alias"]
        )
        rule = _normalise_rule(current["contract_id"], row["to_rule"])
        pick, code, why = selection.resolve_environment(c, rule)
        if not pick:
            raise GymError(
                "BINDING_INCOMPATIBLE",
                f"The requested rule no longer selects a qualified version ({why})",
            )
        c.execute(
            """UPDATE projects.rule_overrides SET decision='approved', decided_by=%s, decided_at=now(), decision_note=%s,
                     new_cohort_acknowledged=%s WHERE id=%s""",
            (actor.id, note or None, ack, row["id"]),
        )
        note_text = f"{rule_label(current)} → {rule_label(rule)} · override {row['short_id']} approved by {actor.name} · selects {short(pick['id'])}"
        _replace_rule(
            c,
            "selection_rules",
            "alias",
            current,
            kind=rule["kind"],
            pinned_version_id=rule["pinned_version_id"],
            seed_family=rule["seed_family"],
            override_id=row["id"],
            resolved_version_id=pick["id"],
            change_cause="override",
            change_note=note_text,
        )
        emit(
            c,
            ws,
            "binding.changed",
            f"{row['project_id']}:{row['alias']}",
            {
                "project_id": row["project_id"],
                "alias": row["alias"],
                "from": current["resolved_version_id"],
                "to": pick["id"],
                "resolved": True,
                "cause": "override",
                "note": note_text,
            },
        )
        refresh_state(c, ws, row["project_id"])
    audit(c, ws, actor, f"rule_override.{decision}", row["short_id"], note or None)
    emit(
        c,
        ws,
        "rule_override.decided",
        row["short_id"],
        {"override_id": row["short_id"], "project_id": row["project_id"], "decision": decision},
    )
    return c.execute("SELECT * FROM projects.rule_overrides WHERE id=%s", (row["id"],)).fetchone()


def remove_override(c, ws, actor, short_id):
    """Return the alias to the template's rule. No approval: it only restores the designer's rule."""
    actor.require_person()
    row = c.execute(
        "SELECT * FROM projects.rule_overrides WHERE workspace_id=%s AND short_id=%s FOR UPDATE",
        (ws, short_id),
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "Override not found")
    require(row["decision"] == "approved", "CONFLICT", "Only an approved override can be removed")
    current = next(
        r for r in _current_rules(c, ws, row["project_id"]) if r["alias"] == row["alias"]
    )
    require(
        str(current["override_id"]) == str(row["id"]),
        "CONFLICT",
        "This override is no longer the active rule",
    )
    template_rule = _normalise_rule(current["contract_id"], current["template_rule"])
    pick, _, why = selection.resolve_environment(c, template_rule)
    note = f"override {row['short_id']} removed by {actor.name} · back to template rule {rule_label(template_rule)} → {short(pick['id']) if pick else 'nothing'}"
    _replace_rule(
        c,
        "selection_rules",
        "alias",
        current,
        kind=template_rule["kind"],
        pinned_version_id=template_rule["pinned_version_id"],
        seed_family=template_rule["seed_family"],
        override_id=None,
        resolved_version_id=pick["id"] if pick else None,
        change_cause="override_removed",
        change_note=note,
    )
    c.execute(
        "UPDATE projects.rule_overrides SET decision='removed', removed_by=%s, removed_at=now() WHERE id=%s",
        (actor.id, row["id"]),
    )
    audit(c, ws, actor, "rule_override.removed", row["short_id"])
    emit(
        c,
        ws,
        "rule_override.removed",
        row["short_id"],
        {"override_id": row["short_id"], "project_id": row["project_id"]},
    )
    emit(
        c,
        ws,
        "binding.changed",
        f"{row['project_id']}:{row['alias']}",
        {
            "project_id": row["project_id"],
            "alias": row["alias"],
            "to": pick["id"] if pick else None,
            "resolved": pick is not None,
            "note": note,
        },
    )
    refresh_state(c, ws, row["project_id"])
    return c.execute("SELECT * FROM projects.rule_overrides WHERE id=%s", (row["id"],)).fetchone()


def _project_criterion_checks(c, ws, pid):
    """D-220: {criterion id: check} the project's template version gives its criteria (declaredScale.criterionChecks
    of its activation); {} when it gives none (KYC, and every template before D-220)."""
    from anvil.rlgym.catalog import template_v2

    row = c.execute(
        f"""SELECT a.{template_v2.PROFILE_FIELD} AS profile FROM projects.projects p
              JOIN catalog.template_activations a ON a.workspace_id=p.workspace_id AND a.template_id=p.template_id
               AND a.version=p.template_version
            WHERE p.workspace_id=%s AND p.project_id=%s""",
        (ws, pid),
    ).fetchone()
    return template_v2.template_criterion_checks((row or {}).get("profile"))


def _criterion_check_owners(c, ws, pid):
    """D-220: {<kind>-<id lower>: criterion id}, the configuration criterion of each of the template's criterion checks
    (field_match-c1 → C1); such a configuration grades only its own criterion."""
    from anvil.rlgym.catalog import template_v2

    return {
        template_v2.check_criterion(cid, chk): cid
        for cid, chk in _project_criterion_checks(c, ws, pid).items()
        if isinstance(chk, dict)
    }


def _rubric_items(c, ws, pid):
    """[(task_id, revision, item)] for every criterion and critical control the rubrics of the project's current tasks
    (ready or blocked) declare: item = {criterion_id, text, kind, control, check}. `check` is a critical control's check
    as its rubric carries it (contracts-e022 addendum A1), or a criterion's check as its template declares it (D-220:
    the template's is what is graded), else None."""
    from anvil.rlgym.projects import task_keys
    from anvil.rlgym.scoring import s7

    criterion_checks = _project_criterion_checks(c, ws, pid)
    out = []
    for row in c.execute(
        """SELECT t.task_id, t.revision, t.title, p.content FROM projects.task_imports t JOIN projects.task_payloads p
             ON p.workspace_id=t.workspace_id AND p.package_sha256=t.package_sha256 AND p.part='private'
           WHERE t.workspace_id=%s AND t.project_id=%s AND t.state IN ('ready','blocked') ORDER BY t.task_id""",
        (ws, pid),
    ).fetchall():
        rubric = task_keys.rubric_of(row["content"] or {})
        if not isinstance(rubric, dict):
            continue
        diagnostics, _ = s7.diagnostic_rows(rubric)
        diagnostic_ids = {item["id"] for item in diagnostics}
        official = (
            [
                *((x, False) for x in rubric.get("criteria") or []),
                *((x, True) for x in rubric.get("critical_failures") or []),
            ]
            if s7.is_declared(rubric)
            else []
        )
        for item, control in [*official, *((x, False) for x in diagnostics)]:
            cid = isinstance(item, dict) and (item.get("criterion_id") or item.get("id"))
            if cid:
                if control:
                    check = item.get("check") if isinstance(item.get("check"), dict) else None
                else:
                    check = (
                        criterion_checks.get(cid)
                        if isinstance(criterion_checks.get(cid), dict)
                        else None
                    )
                out.append(
                    (
                        row["task_id"],
                        row["revision"],
                        {
                            "criterion_id": cid,
                            "text": item.get("text") or cid,
                            "kind": (item.get("grader") or {}).get("kind"),
                            "control": control,
                            "task_title": row["title"],
                            "diagnostic": cid in diagnostic_ids,
                            "check": check,
                        },
                    )
                )
    return out


def _check_key(check):
    """One check's identity for comparing rubrics (A1 §3): its kind and the JCS hash of its params; None for no check."""
    from anvil.rlgym.scoring import kinds as grader_kinds

    return (
        None
        if check is None
        else (check.get("kind"), grader_kinds.params_sha256(check.get("params")))
    )


def check_fit(criterion, check, kind, criterion_id, params, reserved=None, *, diagnostic=False):
    """Why a grader-kind configuration version can't grade a rubric criterion or control (None when it can). A1 §2/§3:
    a control with a check is graded only by a configuration of the check's kind and criterion whose params are the
    check's (JCS hash); a configuration with a mode (a control's check) grades nothing else. D-220: the same for a
    criterion with a check; `reserved` {<kind>-<id lower>: criterion id} names the configurations made for the
    template's criterion checks, which grade no other criterion."""
    from anvil.rlgym.catalog import template_v2
    from anvil.rlgym.scoring import kinds as grader_kinds

    if grader_kinds.diagnostic_scope(params):
        if not diagnostic or criterion_id != criterion:
            return "it is only for its own reporting-only diagnostic"
        return None
    if check is None:
        if grader_kinds.has_mode(params):
            return "it is a control's check configuration"
        owner = (reserved or {}).get(criterion_id)
        return f"it is {owner}'s check configuration" if owner not in (None, criterion) else None
    want = template_v2.check_criterion(criterion, check)
    have_sha, want_sha = (
        grader_kinds.params_sha256(params),
        grader_kinds.params_sha256(check.get("params")),
    )
    if kind != check.get("kind") or criterion_id != want or have_sha != want_sha:
        return (
            f"it doesn't grade {criterion}'s check (kind {kind} vs {check.get('kind')}, criterion {criterion_id} vs "
            f"{want}, params {have_sha[:12]}… vs {want_sha[:12]}…)"
        )
    return None


def rubric_bindings(c, ws, pid):
    """E-020 / RL Gym review A6, for the project's evaluator rules: every criterion and critical control the project's
    task rubrics name, with its grader kind, the tasks that name it, its binding (the rule, and the evaluator version it
    binds now) and the grader-kind configurations of the same kind an Admin may bind it to. Empty for KYC projects."""
    from anvil.rlgym.catalog import evaluators, template_v2

    named = {}
    for task_id, revision, item in _rubric_items(c, ws, pid):
        row = named.setdefault(
            item["criterion_id"],
            {
                "criterion_id": item["criterion_id"],
                "text": item["text"],
                "control": item["control"],
                "kinds": set(),
                "tasks": set(),
                "checks": {},
                "diagnostics": set(),
            },
        )
        row["kinds"].add(item["kind"])
        row["tasks"].add(f"{item['task_title'] or task_id} r{revision}")
        row["checks"][_check_key(item["check"])] = item["check"]
        row["diagnostics"].add(item["diagnostic"])
    if not named:
        return []
    rules = {r["criterion_id"]: r for r in _current_eval_rules(c, ws, pid)}
    reserved = _criterion_check_owners(c, ws, pid)
    kinds = sorted({k for r in named.values() for k in r["kinds"] if k})
    versions = c.execute(
        """SELECT id, version, state, criterion_id, config->>'kind' AS kind, config->'params' AS params
           FROM catalog.evaluator_configurations
           WHERE workspace_id=%s AND config->>'runner'=%s AND config->>'kind' = ANY(%s) ORDER BY id, version""",
        (ws, evaluators.GRADER_KIND_RUNNER, kinds),
    ).fetchall()
    out = []
    for cid in sorted(named):
        row = named[cid]
        rule = rules.get(cid)
        kind = next(iter(row["kinds"])) if len(row["kinds"]) == 1 else None
        one_check = len(row["checks"]) == 1
        check = next(iter(row["checks"].values())) if one_check else None
        diagnostic = row["diagnostics"] == {True}
        pick = why = None
        if rule:
            pick, _, why = selection.resolve_evaluator(c, ws, rule)
            if (
                pick
                and one_check
                and (
                    unfit := check_fit(
                        cid,
                        check,
                        (pick["config"] or {}).get("kind"),
                        pick.get("criterion_id"),
                        (pick["config"] or {}).get("params"),
                        reserved,
                        diagnostic=diagnostic,
                    )
                )
            ):
                pick, why = None, f"{pick['id']} v{pick['version']}: {unfit}"
        # A1 §3: the picker offers a control only configurations whose kind, criterion and params match its check, and
        # a criterion or a control without a check only configurations without a mode (D-220: and not made for another
        # criterion's check).
        configs = {}
        for v in versions:
            if (
                v["kind"] == kind
                and one_check
                and not check_fit(
                    cid,
                    check,
                    v["kind"],
                    v["criterion_id"],
                    v["params"],
                    reserved,
                    diagnostic=diagnostic,
                )
            ):
                entry = configs.setdefault(
                    v["id"], {"configuration_id": v["id"], "kind": v["kind"], "versions": []}
                )
                entry["versions"].append({"version": v["version"], "state": v["state"]})
        conflict = None
        if not kind:
            conflict = "The tasks' rubrics name it with different grader kinds; one evaluator version can't grade both"
        elif not one_check:
            conflict = "The tasks' rubrics carry different checks for it; one evaluator version can't grade both"
        out.append(
            {
                "criterion_id": cid,
                "text": row["text"],
                "control": row["control"],
                "kinds": sorted(k for k in row["kinds"] if k),
                "tasks": sorted(row["tasks"]),
                "conflict": conflict,
                # A1: the check it is graded by (its summary is the plain words the SME read), and the criterion it names.
                **(
                    {
                        "check": {
                            "kind": check.get("kind"),
                            "criterion": template_v2.check_criterion(cid, check),
                            "summary": check.get("summary"),
                            "params_sha256": _check_key(check)[1],
                        }
                    }
                    if check is not None
                    else {}
                ),
                "rule": rule
                and {
                    "configuration_id": rule["configuration_id"],
                    "kind": rule["kind"],
                    "pinned_version": rule["pinned_version"],
                    "label": rule_label(rule)
                    + (f" · v{rule['pinned_version']}" if rule["kind"] == "pinned" else ""),
                },
                "binds_now": pick["version"] if pick else None,
                "ok": pick is not None,
                "reason": None
                if pick
                else (why if rule else "Not bound yet: an Admin binds it to a qualified version"),
                "candidates": [
                    {
                        **cfg,
                        "qualified": max(
                            (v["version"] for v in cfg["versions"] if v["state"] == "qualified"),
                            default=None,
                        ),
                    }
                    for cfg in configs.values()
                ],
            }
        )
    return out


def rubric_criteria(c, ws, pid):
    """{criterion_id: {grader kinds}} named by the rubrics of the project's current tasks, ready or blocked (a task may
    be blocked until its criteria are bound, so binding can't wait for it to be ready). E-020: the criteria and critical
    controls a task's own rubric declares. Empty for KYC projects (their criteria are the template's)."""
    out = {}
    for _, _, item in _rubric_items(c, ws, pid):
        out.setdefault(item["criterion_id"], set()).add(item["kind"])
    return out


def rubric_checks(c, ws, pid):
    """{criterion_id: {check key: check}} named by the rubrics of the project's current tasks (A1): one entry keyed
    None for a criterion or a control without a check."""
    out = {}
    for _, _, item in _rubric_items(c, ws, pid):
        out.setdefault(item["criterion_id"], {})[_check_key(item["check"])] = item["check"]
    return out


def _bind_rubric_criterion(c, ws, actor, pid, criterion, body, current, reason):
    """E-020 / RL Gym review A6: admin1 binds a criterion a task's rubric names (never edited: the approved rubric keeps
    Authoring's hash) to an RL Gym evaluator version: a grader-kind configuration whose kind is the rubric's. The first
    binding creates the rule; a later one may point it at another configuration."""
    from anvil.rlgym.catalog import evaluators
    from anvil.rlgym.scoring import kinds as grader_kinds

    require(
        actor.profile == "admin",
        "FORBIDDEN",
        "Only an Admin binds a rubric criterion to an evaluator version",
    )
    kinds_named = rubric_criteria(c, ws, pid).get(criterion)
    if not kinds_named:
        raise GymError("NOT_FOUND", "Criterion not found")
    require(
        len(kinds_named) == 1,
        "BINDING_INCOMPATIBLE",
        f"The tasks' rubrics name {criterion} with different grader kinds ({', '.join(sorted(map(str, kinds_named)))}); "
        "one evaluator version can't grade both",
    )
    configuration_id = body.get("configuration_id") or (current or {}).get("configuration_id")
    require(
        configuration_id,
        "VALIDATION_FAILED",
        "configuration_id is required to bind a rubric criterion",
        field="configuration_id",
    )
    kind = body.get("kind")
    require(
        kind in ("latest_qualified", "pinned"),
        "VALIDATION_FAILED",
        "kind must be latest_qualified or pinned",
        field="kind",
    )
    rule = {
        "configuration_id": configuration_id,
        "kind": kind,
        "pinned_version": body.get("pinned_version") if kind == "pinned" else None,
    }
    pick, code, why = selection.resolve_evaluator(c, ws, rule)
    if not pick:
        raise GymError("BINDING_INCOMPATIBLE", f"The rule selects nothing ({why})")
    cfg = pick["config"] or {}
    want = next(iter(kinds_named))
    require(
        cfg.get("runner") == evaluators.GRADER_KIND_RUNNER and cfg.get("kind") == want,
        "BINDING_INCOMPATIBLE",
        f"{criterion} is graded by kind {want}; {pick['id']} v{pick['version']} is not a {want} configuration",
    )
    # A1 §2/§3: a control with a check binds only a configuration that grades exactly that check; a configuration with
    # a mode binds nothing else.
    checks_named = rubric_checks(c, ws, pid).get(criterion) or {None: None}
    require(
        len(checks_named) == 1,
        "BINDING_INCOMPATIBLE",
        f"The tasks' rubrics carry different checks for {criterion}; one evaluator version can't grade both",
    )
    params = cfg.get("params")
    diagnostic = False
    if grader_kinds.diagnostic_scope(params):
        diagnostic = all(
            item["diagnostic"]
            for _, _, item in _rubric_items(c, ws, pid)
            if item["criterion_id"] == criterion
        )
        require(
            kind == "pinned",
            "BINDING_INCOMPATIBLE",
            f"{criterion}: pin the exact diagnostic configuration version",
        )
    unfit = check_fit(
        criterion,
        next(iter(checks_named.values())),
        cfg.get("kind"),
        pick.get("criterion_id"),
        params,
        _criterion_check_owners(c, ws, pid),
        diagnostic=diagnostic,
    )
    require(
        unfit is None,
        "BINDING_INCOMPATIBLE",
        f"{pick['id']} v{pick['version']} can't be bound to {criterion}: {unfit}",
    )
    note = (
        f"{criterion} → {configuration_id} {rule_label(rule)}"
        f"{' v' + str(rule['pinned_version']) if kind == 'pinned' else ''} · v{pick['version']} · by {actor.name} · {reason}"
    )
    if current:
        _replace_rule(
            c,
            "evaluator_selection_rules",
            "criterion_id",
            current,
            configuration_id=configuration_id,
            kind=kind,
            pinned_version=rule["pinned_version"],
            resolved_version=pick["version"],
            change_cause="pinned_by_project" if kind == "pinned" else "unpinned",
            change_note=note,
            changed_by=actor.id,
        )
    else:
        c.execute(
            """INSERT INTO projects.evaluator_selection_rules(workspace_id,project_id,criterion_id,configuration_id,kind,
                 pinned_version,resolved_version,change_cause,change_note,changed_by)
               VALUES(%s,%s,%s,%s,%s,%s,%s,'initial',%s,%s)""",
            (
                ws,
                pid,
                criterion,
                configuration_id,
                kind,
                rule["pinned_version"],
                pick["version"],
                note,
                actor.id,
            ),
        )
    audit(c, ws, actor, "evaluator_rule.changed", f"{pid}:{criterion}", reason, rule)
    emit(
        c,
        ws,
        "binding.changed",
        f"{pid}:{criterion}",
        {
            "project_id": pid,
            "criterion": criterion,
            "to": pick["version"],
            "resolved": True,
            "note": note,
        },
    )
    refresh_state(c, ws, pid)
    return {"criterion_id": criterion, **rule, "resolved_version": pick["version"]}


def set_evaluator_rule(c, ws, actor, pid, criterion, body):
    """PUT /projects/{id}/evaluator-rules/{criterion}: Latest qualified, or Pinned (its own leaderboard group). A
    criterion a task's own rubric names (E-020) is bound by admin1 here too: first binding or a new configuration."""
    actor.require_person()
    reason = (body.get("reason") or "").strip()
    require(reason, "VALIDATION_FAILED", "A reason is required", field="reason")
    get_project_row(c, ws, pid)
    current = next(
        (r for r in _current_eval_rules(c, ws, pid) if r["criterion_id"] == criterion), None
    )
    template_criterion = (
        current is not None
        and c.execute(
            """SELECT 1 FROM catalog.template_criteria tc JOIN projects.projects p ON p.workspace_id=tc.workspace_id
             AND p.template_id=tc.template_id AND p.template_version=tc.version
           WHERE p.workspace_id=%s AND p.project_id=%s AND tc.criterion_id=%s""",
            (ws, pid, criterion),
        ).fetchone()
        is not None
    )
    if not template_criterion:
        # Not one of the template's criteria: a criterion a task's own rubric names (or nothing: NOT_FOUND there).
        return _bind_rubric_criterion(c, ws, actor, pid, criterion, body, current, reason)
    if not current:
        raise GymError("NOT_FOUND", "Criterion not found")
    kind = body.get("kind")
    require(
        kind in ("latest_qualified", "pinned"),
        "VALIDATION_FAILED",
        "kind must be latest_qualified or pinned",
        field="kind",
    )
    rule = {
        "configuration_id": current["configuration_id"],
        "kind": kind,
        "pinned_version": body.get("pinned_version") if kind == "pinned" else None,
    }
    pick, code, why = selection.resolve_evaluator(c, ws, rule)
    if not pick:
        raise GymError("BINDING_INCOMPATIBLE", f"The rule selects nothing ({why})")
    note = f"{rule_label(current)} → {rule_label(rule)}{' v' + str(rule['pinned_version']) if kind == 'pinned' else ''} · by {actor.name} · {reason}"
    _replace_rule(
        c,
        "evaluator_selection_rules",
        "criterion_id",
        current,
        kind=kind,
        pinned_version=rule["pinned_version"],
        resolved_version=pick["version"],
        change_cause="pinned_by_project" if kind == "pinned" else "unpinned",
        change_note=note,
        changed_by=actor.id,
    )
    audit(c, ws, actor, "evaluator_rule.changed", f"{pid}:{criterion}", reason, rule)
    emit(
        c,
        ws,
        "binding.changed",
        f"{pid}:{criterion}",
        {
            "project_id": pid,
            "criterion": criterion,
            "to": pick["version"],
            "resolved": True,
            "note": note,
        },
    )
    refresh_state(c, ws, pid)
    return {"criterion_id": criterion, **rule, "resolved_version": pick["version"]}


# --- views -----------------------------------------------------------------------------------------------------


def get_project_row(c, ws, pid, *, opened=False):
    if opened:
        row = c.execute(
            """UPDATE projects.projects
               SET config=jsonb_set(config, '{v4_first_opened_at}', to_jsonb(now()))
               WHERE workspace_id=%s AND project_id=%s
                 AND config->'v4_first_opened_at' = 'null'::jsonb
               RETURNING *""",
            (ws, pid),
        ).fetchone()
        if row:
            return row
    row = c.execute(
        "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s", (ws, pid)
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "Not found or no longer available")
    return row


def environment_lines(c, ws, pid):
    lines = []
    for rule in _current_rules(c, ws, pid):
        pick, code, reason = selection.resolve_environment(c, rule)
        if pick:
            lines.append(
                {
                    "alias": rule["alias"],
                    "ok": True,
                    "version_id": pick["id"],
                    "label": f"{rule['alias']} · {short(pick['id'])} · Qualified",
                    "rule": rule_label(rule),
                    "override": rule["override_id"] is not None,
                }
            )
        else:
            last = rule["resolved_version_id"] or rule["pinned_version_id"]
            state = None
            if last:
                v = c.execute(
                    "SELECT state FROM catalog.environment_versions WHERE id=%s", (last,)
                ).fetchone()
                state = v["state"] if v else None
            lines.append(
                {
                    "alias": rule["alias"],
                    "ok": False,
                    "version_id": last,
                    "code": code,
                    "reason": reason,
                    "label": f"{rule['alias']} · {short(last) if last else rule['contract_id']} · {code}: {reason}",
                    "rule": rule_label(rule),
                    "version_state": state,
                    "override": rule["override_id"] is not None,
                }
            )
    return lines


def suggested_actions(c, ws, project):
    pid = project["project_id"]
    actions = []
    for rule in _current_rules(c, ws, pid):
        pick, code, reason = selection.resolve_environment(c, rule)
        if code in ("B1", "B3") and selection.selectable_environments(c, rule["contract_id"]):
            actions.append(
                {
                    "rule": 1,
                    "label": "Fix bindings",
                    "kind": "bad",
                    "reason": reason,
                    "link": f"/gym/projects/{pid}/selection-rules?fix={rule['alias']}",
                }
            )
        if code == "B2":
            item = c.execute(
                """SELECT * FROM catalog.inbox_items WHERE workspace_id=%s AND kind='environment_defect' AND project_id=%s
                   AND state NOT IN ('closed','declined') ORDER BY sent_at DESC LIMIT 1""",
                (ws, pid),
            ).fetchone()
            version = (
                rule["resolved_version_id"]
                or rule["pinned_version_id"]
                or (item and item["environment_version_id"])
            )
            if not version:
                last = c.execute(
                    "SELECT id FROM catalog.environment_versions WHERE contract_id=%s ORDER BY version DESC LIMIT 1",
                    (rule["contract_id"],),
                ).fetchone()
                version = last["id"] if last else None
            actions.append(
                {
                    "rule": 2,
                    "label": "Track inbox item" if item else "Report environment defect",
                    "kind": "bad",
                    "reason": reason,
                    "link": f"/gym/admin/environments/{version}"
                    if version
                    else "/gym/admin/environments",
                }
            )
    for rule in _current_eval_rules(c, ws, pid):
        pick, code, reason = selection.resolve_evaluator(c, ws, rule)
        if not pick:
            last = c.execute(
                "SELECT max(version) v FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s",
                (ws, rule["configuration_id"]),
            ).fetchone()["v"]
            actions.append(
                {
                    "rule": 2.5,
                    "label": "Create evaluator fix version",
                    "kind": "bad",
                    "reason": reason,
                    "link": f"/gym/admin/evaluators/{rule['configuration_id']}/{last}",
                }
            )
            break
    if c.execute(
        "SELECT 1 FROM projects.rule_overrides WHERE workspace_id=%s AND project_id=%s AND decision='requested'",
        (ws, pid),
    ).fetchone():
        ov = c.execute(
            "SELECT short_id FROM projects.rule_overrides WHERE workspace_id=%s AND project_id=%s AND decision='requested' LIMIT 1",
            (ws, pid),
        ).fetchone()
        actions.append(
            {
                "rule": 3,
                "label": "Approve override",
                "kind": "warn",
                "reason": f"{ov['short_id']} waits for a binding approver",
                "link": f"/gym/projects/{pid}/selection-rules?review={ov['short_id']}",
            }
        )
    blocked = c.execute(
        "SELECT count(*) n FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND state='blocked'",
        (ws, pid),
    ).fetchone()["n"]
    if blocked and not actions:
        actions.append(
            {
                "rule": 4,
                "label": "Review blocked tasks",
                "kind": "warn",
                "reason": f"{blocked} tasks blocked",
                "link": f"/gym/projects/{pid}/tasks",
            }
        )
    if project["state"] == "ready":
        arrived = bool((project.get("config") or {}).get("v4_arrival"))
        actions.append(
            {
                "rule": 5,
                "label": "Run benchmark",
                "kind": "ok",
                "reason": "" if arrived else "Never run (Runs arrive with work package 2.7)",
                "link": f"/gym/projects/{pid}/run" if arrived else f"/gym/runs/new?project={pid}",
            }
        )
    actions.append(
        {
            "rule": 7,
            "label": "View tasks",
            "kind": "ok",
            "reason": "Nothing pending" if len(actions) == 0 else "",
            "link": f"/gym/projects/{pid}/tasks",
        }
    )
    actions.sort(key=lambda a: a["rule"])
    return actions


def project_summary(c, ws, project):
    last = c.execute(
        "SELECT * FROM projects.project_exports WHERE workspace_id=%s AND project_id=%s ORDER BY received_at DESC LIMIT 1",
        (ws, project["project_id"]),
    ).fetchone()
    tasks = c.execute(
        "SELECT count(*) n FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND state<>'superseded'",
        (ws, project["project_id"]),
    ).fetchone()["n"]
    activation = c.execute(
        "SELECT name FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s AND version=%s",
        (ws, project["template_id"], project["template_version"]),
    ).fetchone()
    overrides = c.execute(
        "SELECT count(*) n FROM projects.rule_overrides WHERE workspace_id=%s AND project_id=%s AND decision='requested'",
        (ws, project["project_id"]),
    ).fetchone()["n"]
    binding = project.get("config") or {}
    arrival = binding.get("v4_arrival")
    archived = project["state"] == "archived" or not arrival
    compiled = None
    if arrival:
        state, reason = v4_project_state(c, ws, project)
        project = {**project, "state": state, "state_reason": reason}
    elif binding.get("bundle_sha256"):
        compiled = c.execute(
            """SELECT envelope->'template'->>'key' AS template_key, receipt->>'state' AS activation_state
               FROM catalog.compiled_bundles WHERE workspace_id=%s AND template_id=%s AND version=%s
               AND bundle_sha256=%s""",
            (ws, project["template_id"], project["template_version"], binding["bundle_sha256"]),
        ).fetchone()
        state, reason = compiled_project_state(c, ws, project)
        project = {**project, "state": state, "state_reason": reason}
    return {
        **project,
        "archived": archived,
        "is_new": bool(
            arrival and "v4_first_opened_at" in binding and binding["v4_first_opened_at"] is None
        ),
        "template_name": (compiled or {}).get("template_key")
        or (activation or {}).get("name")
        or project["template_id"],
        "compiled_activation": compiled,
        **({"v4_arrival": arrival} if arrival else {}),
        "tasks": tasks,
        "environments": environment_lines(c, ws, project["project_id"]),
        "overrides_waiting": overrides,
        "last_export": last
        and {
            k: last[k]
            for k in (
                "export_id",
                "received_at",
                "new_count",
                "superseding_count",
                "unchanged_count",
                "blocked_count",
                "reason",
            )
        }
        | {"map_attached_count": int((last["receipt"] or {}).get("map_attached") or 0)},
        "suggested_actions": [] if archived else suggested_actions(c, ws, project),
    }


def list_projects(c, ws, q=None, state=None):
    sql, params = "SELECT * FROM projects.projects WHERE workspace_id=%s", [ws]
    if q:
        sql += " AND (name ILIKE %s OR project_id ILIKE %s)"
        params += [f"%{q}%", f"%{q}%"]
    if state and state != "archived":
        sql += " AND (state=%s OR config ? 'bundle_sha256' OR config ? 'v4_arrival')"
        params.append(state)
    summaries = [
        project_summary(c, ws, p) for p in c.execute(sql + " ORDER BY name", params).fetchall()
    ]
    return [
        project for project in summaries
        if not state or ("archived" if project["archived"] else project["state"]) == state
    ]


def tasks(c, ws, pid, q=None, state=None):
    get_project_row(c, ws, pid)
    sql = """SELECT t.id, t.task_id, t.revision, t.title, t.package_sha256, t.case_selector, t.state, t.state_reason, t.export_id,
               t.sme_batch_id, t.created_at, prev.revision AS corrects_revision
             FROM projects.task_imports t LEFT JOIN projects.task_imports prev ON prev.id=t.corrects_id
             WHERE t.workspace_id=%s AND t.project_id=%s"""
    params = [ws, pid]
    if q:
        sql += " AND (t.task_id ILIKE %s OR t.title ILIKE %s)"
        params += [f"%{q}%", f"%{q}%"]
    if state:
        sql += " AND t.state=%s"
        params.append(state)
    return c.execute(sql + " ORDER BY t.task_id, t.revision DESC", params).fetchall()


def task_detail(c, ws, actor, pid, task_id, revision=None):
    project = get_project_row(c, ws, pid)
    sql = (
        "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND task_id=%s"
    )
    params = [ws, pid, task_id]
    if revision:
        sql += " AND revision=%s"
        params.append(int(revision))
    row = c.execute(sql + " ORDER BY revision DESC LIMIT 1", params).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "Task not found")
    if project["config"].get("v4_arrival"):
        from anvil.rlgym.projects import export_v4, task_diagram

        # D-94: the released procedure, laid out for the task diagram (template, not the SME's data).
        procedure, procedure_error = task_diagram.task_procedure(c, ws, pid, row["export_id"])
        return {
            "procedure": procedure,
            "procedure_error": procedure_error,
            "task": {
                key: row[key] for key in ("task_id", "revision", "title", "state", "export_id")
            },
            "private": export_v4.approved_submission(c, ws, actor, pid, row),
            "project": {"project_id": pid, "name": project["name"], "mode": project["mode"]},
        }
    parts = {
        r["part"]: r["content"]
        for r in c.execute(
            "SELECT part, content FROM projects.task_payloads WHERE workspace_id=%s AND package_sha256=%s",
            (ws, row["package_sha256"]),
        ).fetchall()
    }
    # "Reviewer only": readable by signed-in members, every view audited (D12, G-31); never sent to runners or exports.
    audit(c, ws, actor, "task.private_viewed", f"{pid}:{task_id}@{row['revision']}")
    activation = c.execute(
        """SELECT name, workflow, output_schema FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s
             AND version=%s""",
        (ws, project["template_id"], project["template_version"]),
    ).fetchone()
    from anvil.rlgym.projects import task_keys

    binding = project.get("config") or {}
    v2 = (
        task_v2_view(
            c,
            ws,
            pid,
            row,
            parts.get("actor"),
            parts["private"],
            (activation or {}).get("output_schema"),
        )
        if not binding.get("bundle_sha256") and task_keys.is_v2(parts.get("private"))
        else None
    )
    revisions = c.execute(
        "SELECT revision, state, export_id, package_sha256 FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND task_id=%s ORDER BY revision",
        (ws, pid, task_id),
    ).fetchall()
    compilation = project_compilation(c, ws, project) if binding.get("bundle_sha256") else None
    coverage_cases = []
    if compilation and row["package_ref"] == f"compiled-bundles/{compilation['bundle_sha256']}":
        from anvil.rlgym.v3.compiled_bundle import review_tables

        case_ids = set((row.get("case_selector") or {}).get("case_ids") or [])
        scope = review_tables(compilation).get("dry_run", {}).get("ordinary_cases", [])
        coverage_cases = [
            {"case_id": item["case_id"], "coverage_row_id": item["row_id"]}
            for item in scope
            if item["case_id"] in case_ids
        ]
    return {
        "task": row,
        "actor": parts.get("actor"),
        "private": None if binding.get("bundle_sha256") else parts.get("private"),
        "private_label": "Reviewer only · view audited",
        "template_name": activation["name"] if activation else project["template_id"],
        "workflow": activation["workflow"] if activation else None,
        "project": {"project_id": pid, "name": project["name"], "mode": project["mode"]},
        "revisions": revisions,
        "compiled_project": bool(binding.get("bundle_sha256")),
        "coverage_cases": coverage_cases,
        "runs": [],
        "runs_note": "Runs arrive with work package 2.7.",
        # E-020 / E-022: a v2 task's own cases, keys, rubric and pins (absent for KYC tasks).
        **({"v2": v2} if v2 else {}),
    }


def task_v2_view(c, ws, pid, row, actor_part, private, output_schema=None):
    """E-020 / E-022: a v2 task for its page. Reviewer only (the private part and the keys; the page is audited):
    - what the agent is given: the instructions text exactly as built for a run, and its hash;
    - its own cases: each case's dataset case, change, clock and scripted outcomes, and its key as stored for the grader;
    - its rubric (criteria, critical controls, pass mark, declared scale) with each item's binding now;
    - its pins (library revision, profiles with the bound one, environment, dataset) and its three envelopes."""
    from anvil.rlgym.projects import export_v2, task_keys

    try:
        built = instructions.build(actor_part, output_schema=output_schema)
        agent = {"text": built["text"], "sha256": built["sha256"]}
    except GymError as exc:
        agent = {"problem": exc.message}
    pins = private.get("pins") or {}
    where = (
        task_keys.scope(export_v2.environment_version_id(pins), row["task_id"], row["revision"])
        if pins.get("environment")
        else None
    )
    keys = {
        k["case_id"]: task_keys.public_reference(k["reference"]).get("key")
        for k in (
            c.execute(
                "SELECT case_id, reference FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s",
                (ws, where),
            ).fetchall()
            if where
            else []
        )
    }
    rubric = private.get("rubric") or {}
    rules = {r["criterion_id"]: r for r in _current_eval_rules(c, ws, pid)}

    def bound(cid):
        rule = rules.get(cid)
        if not rule:
            return {"ok": False, "label": "Not bound yet"}
        pick, _, why = selection.resolve_evaluator(c, ws, rule)
        return {
            "ok": pick is not None,
            "label": f"{rule['configuration_id']} · " + (f"v{pick['version']}" if pick else why),
        }

    def item(x, cid):
        return {
            "criterion_id": cid,
            "text": x.get("text") or cid,
            "points": x.get("points"),
            "award": x.get("award"),
            "kind": (x.get("grader") or {}).get("kind"),
            "binding": bound(cid),
        }

    bound_profile = private.get("bound_profile") or {}
    return {
        "agent": agent,
        "cases": [
            {**cs, "key": keys.get(cs.get("case_id"))}
            for cs in private.get("cases") or []
            if isinstance(cs, dict)
        ],
        "keys_stored": len(keys),
        "rubric": {
            "criteria": [
                item(x, x.get("criterion_id"))
                for x in rubric.get("criteria") or []
                if isinstance(x, dict)
            ],
            "critical_failures": [
                item(x, x.get("id"))
                for x in rubric.get("critical_failures") or []
                if isinstance(x, dict)
            ],
            "pass_mark": rubric.get("pass_mark"),
            "declared_scale": rubric.get("declared_scale"),
        },
        "pins": {
            "library_revision": pins.get("library_revision"),
            "profiles": [
                {**p, "bound": str(p.get("id")) == str(bound_profile.get("id"))}
                for p in pins.get("profiles") or []
            ],
            "environment": export_v2.environment_version_id(pins)
            if pins.get("environment")
            else None,
            "dataset": pins.get("dataset"),
        },
        "envelopes": private.get("envelopes"),
    }


def exports(c, ws, pid):
    get_project_row(c, ws, pid)
    return c.execute(
        """SELECT export_id, CASE WHEN receipt->>'protected_diagnostics' = 'true' THEN NULL ELSE export_sha256 END
                    AS export_sha256, received_at, new_count, superseding_count, unchanged_count, blocked_count, reason, blocked,
                  receipt_sha256, coalesce((receipt->>'map_attached')::int, 0) map_attached_count
                  FROM projects.project_exports WHERE workspace_id=%s AND project_id=%s ORDER BY received_at DESC""",
        (ws, pid),
    ).fetchall()


def project_compilation(c, ws, project):
    digest = (project.get("config") or {}).get("bundle_sha256")
    if not digest:
        return None
    return c.execute(
        """SELECT activation_id,bundle_sha256,envelope,artifacts,receipt FROM catalog.compiled_bundles
           WHERE workspace_id=%s AND template_id=%s AND version=%s AND bundle_sha256=%s""",
        (ws, project["template_id"], project["template_version"], digest),
    ).fetchone()


def selection_view(c, ws, pid, actor):
    project_row = get_project_row(c, ws, pid)
    if (project_row.get("config") or {}).get("bundle_sha256"):
        from anvil.rlgym.v3.compiled_bundle import review_view

        compiled = project_compilation(c, ws, project_row)
        return {
            "compiled_project": True,
            "compiled": review_view(compiled) if compiled else None,
            "aliases": [],
        }
    aliases = []
    for rule in _current_rules(c, ws, pid):
        pick, code, reason = selection.resolve_environment(c, rule)
        history = c.execute(
            """SELECT kind, pinned_version_id, seed_family, resolved_version_id, change_cause, change_note, valid_from, valid_to
               FROM projects.selection_rules WHERE workspace_id=%s AND project_id=%s AND alias=%s ORDER BY valid_from""",
            (ws, pid, rule["alias"]),
        ).fetchall()
        aliases.append(
            {
                "alias": rule["alias"],
                "contract_id": rule["contract_id"],
                "rule": rule_label(rule),
                "rule_raw": _rule_json(rule),
                "template_rule": rule_label(
                    {"pinned_version_id": None, "seed_family": None, **rule["template_rule"]}
                ),
                "override": rule["override_id"] is not None,
                "override_id": rule["override_id"],
                "would_bind": pick["id"] if pick else None,
                "ok": pick is not None,
                "code": code,
                "reason": reason,
                "history": history,
                "options": rule_options(c, ws, pid, rule["alias"]),
            }
        )
    criteria = []
    rubric_rows = rubric_bindings(c, ws, pid)
    rubric_named = {r["criterion_id"] for r in rubric_rows}
    for rule in _current_eval_rules(c, ws, pid):
        if rule["criterion_id"] in rubric_named:
            continue  # listed with the rubric criteria below
        pick, code, reason = selection.resolve_evaluator(c, ws, rule)
        criteria.append(
            {
                "criterion_id": rule["criterion_id"],
                "configuration_id": rule["configuration_id"],
                "kind": rule["kind"],
                "rule": rule_label(rule)
                + (f" · v{rule['pinned_version']}" if rule["kind"] == "pinned" else ""),
                "binds_now": pick["version"] if pick else None,
                "ok": pick is not None,
                "reason": reason,
                "last_note": rule["change_note"],
            }
        )
    # D-034: how each criterion is scored now (Scored by, and the checks behind it).
    from anvil.rlgym.results import scorer

    scoring_now = scorer.for_project(c, ws, project_row, criteria)
    for cr in criteria:
        cr["scoring"] = scoring_now.get(cr["criterion_id"])
    eval_history = c.execute(
        """SELECT criterion_id, kind, pinned_version, resolved_version, change_cause, change_note, valid_from FROM projects.evaluator_selection_rules
           WHERE workspace_id=%s AND project_id=%s AND change_cause<>'initial' ORDER BY valid_from""",
        (ws, pid),
    ).fetchall()
    overrides = c.execute(
        """SELECT o.*, ru.name AS requested_by_name, du.name AS decided_by_name FROM projects.rule_overrides o
           LEFT JOIN admin.users ru ON ru.workspace_id=o.workspace_id AND ru.id=o.requested_by
           LEFT JOIN admin.users du ON du.workspace_id=o.workspace_id AND du.id=o.decided_by
           WHERE o.workspace_id=%s AND o.project_id=%s ORDER BY o.requested_at DESC""",
        (ws, pid),
    ).fetchall()
    for o in overrides:
        to_pick, _, _ = selection.resolve_environment(
            c,
            {
                "contract_id": next(a["contract_id"] for a in aliases if a["alias"] == o["alias"]),
                "pinned_version_id": None,
                "seed_family": None,
                **o["to_rule"],
            },
        )
        o["to_label"] = rule_label({"pinned_version_id": None, "seed_family": None, **o["to_rule"]})
        o["from_label"] = rule_label(
            {"pinned_version_id": None, "seed_family": None, **o["from_rule"]}
        )
        o["review"] = {
            "different_person": str(o["requested_by"]) != actor.id,
            "you_are_approver": actor.binding_approver,
            "version_safe": to_pick is not None,
            "selects_now": to_pick["id"] if to_pick else None,
            "data_change": o["data_change"],
            "tasks_affected": _task_count(c, ws, pid),
            "impact": "From the next run; runs already started keep their version (runs arrive with 2.7).",
        }
    inbox_items = inbox.list_items(c, ws, project_id=pid)
    return {
        "aliases": aliases,
        "criteria": criteria,
        # E-020 / A6: the criteria and controls the tasks' own rubrics name (absent for KYC projects).
        **({"rubric_criteria": rubric_rows} if rubric_rows else {}),
        "evaluator_history": eval_history,
        "overrides": overrides,
        "inbox_items": inbox_items,
        "me": {"id": actor.id, "name": actor.name, "binding_approver": actor.binding_approver},
    }
