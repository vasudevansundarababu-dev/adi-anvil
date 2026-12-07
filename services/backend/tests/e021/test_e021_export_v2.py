"""E-021 / E-022: Authoring's rlgym.project-export.v2 received end to end on a disposable database (see
test_e021_content_store.py), with Authoring's content API replaced by an in-memory owner that serves envelopes by hash.
Known cases: two projects (India and US) of one template version; a task blocked with every reason named; exports
refused whole; a correction as a new revision; a v1 export received as before. Synthetic, neutral data only."""

import copy
import json
import os
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from test_e021_content_store import _guard

from anvil.rlgym import integrations
from anvil.rlgym.admin.users import ensure_frameworks
from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.projects import export_v2, task_keys
from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import content

FORGE = Actor("adi-forge", "service", "ADI Forge")
PROFILE = {
    "schemaVersion": "praxis.template_profile.v2",
    "profileId": "neutral-investigation",
    "version": 1,
    "titleField": "problem.title",
    "sections": [
        {
            "key": "problem",
            "title": "The problem",
            "kind": "task",
            "level": "task",
            "fields": [
                {
                    "key": "title",
                    "type": "text",
                    "label": "Title",
                    "visibility": "author_and_agent",
                },
                {
                    "key": "scenario",
                    "type": "long_text",
                    "label": "Scenario",
                    "visibility": "author_and_agent",
                },
                {"key": "note", "type": "text", "label": "Note", "visibility": "private_reference"},
            ],
        },
        {
            "key": "bank",
            "title": "Bank profile",
            "kind": "profile",
            "level": "project",
            "fields": [
                {
                    "key": "entity",
                    "type": "text",
                    "label": "Entity",
                    "visibility": "author_and_agent",
                }
            ],
        },
        {"key": "sops", "title": "Steps (SOP)", "kind": "sop", "level": "project"},
        {"key": "branches", "title": "Decision points", "kind": "procedure", "level": "task"},
        {"key": "cases", "title": "Test cases", "kind": "cases", "level": "task"},
        {"key": "rubric", "title": "Rubric", "kind": "rubric", "level": "task"},
    ],
    "declaredScale": {
        "kind": "all_or_zero",
        "criteria": 2,
        "pointsEach": 50,
        "total": 100,
        "passMark": 75,
        "criticalFailures": [{"id": "missed_routing", "text": "Missed mandatory routing"}],
    },
    "graderKinds": ["field_match", "trace"],
    "outputContract": {
        "type": "object",
        "properties": {"decision": {"enum": ["escalate", "close"]}},
    },
}


@pytest.fixture
def ws():
    _guard()
    w = str(uuid.uuid4())
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'E-022 v2 export','dev')",
            (w, "it-e022-" + w[:8]),
        )
        # The framework engines the code runs (the grader-kinds engine among them), added as `migrate` adds them.
        ensure_frameworks(owner, by="test")
    return w


def app(w):
    c = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
    c.execute("SELECT set_config('rlgym.workspace', %s, false)", (w,))
    return c


def activate(w, template_id="tpl-neutral", version=2, profile=PROFILE, bindings=()):
    spec = uuid.uuid4().hex + uuid.uuid4().hex
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute(
            """INSERT INTO catalog.template_activations(workspace_id,template_id,version,template_key,name,mode,spec_sha256,
                 template_sha256,forge_template_id,forge_version,default_bindings,workflow,case_dimensions,pass_mark,checks,
                 state,activated_at,activated_by,authoring_profile,refuse)
               VALUES(%s,%s,%s,'neutral','Neutral investigation','single_agent',%s,%s,'tpl-neutral',%s,%s,
                 '{"nodes":[],"edges":[]}','{}',75,'{}','active',now(),'test',%s,%s)""",
            (
                w,
                template_id,
                version,
                spec,
                spec,
                version,
                Jsonb(list(bindings)),
                Jsonb(profile) if profile else None,
                Jsonb(
                    [
                        {
                            "operation_id": "rating.change",
                            "reason": "Level 2 may not change a risk rating",
                        }
                    ]
                ),
            ),
        )
    return {
        "id": template_id,
        "version": version,
        "spec_sha256": spec,
        "forge_template_id": "tpl-neutral",
        "forge_version": version,
        "profile_id": PROFILE["profileId"],
    }


def envelope(content_type, cid, version, body, owner="authoring", state="approved"):
    return {
        "schema_version": "adi.content.v1",
        "content_type": content_type,
        "id": cid,
        "version": str(version),
        "sha256": content.content_sha256(body, content_type),
        "owner_app": owner,
        "body_schema": f"urn:adi-labs:content:{content_type}:v{max(content.SUPPORTED[content_type])}",
        "approval": {"state": state, "by_role": "pm", "at": "2026-11-30T18:00:00Z"},
        "pins": [],
        "body": body,
    }


class Owner:
    """Authoring's content API: envelopes by hash, and by id and version (contracts-e022 §0.3); every call recorded."""

    def __init__(self):
        self.served, self.calls = {}, []

    def add(self, env):
        self.served[env["sha256"]] = env
        return {"id": env["id"], "version": int(env["version"]), "sha256": env["sha256"]}

    def __call__(self, owner, sha256):
        self.calls.append((owner, sha256))
        if sha256 not in self.served:
            raise GymError("NOT_FOUND", "no such content")
        return copy.deepcopy(self.served[sha256])

    def by_identity(self, owner, content_type, content_id, version):
        self.calls.append((owner, content_type, content_id, str(version)))
        for env in self.served.values():
            if (env["content_type"], str(env["id"]), str(env["version"])) == (
                content_type,
                content_id,
                str(version),
            ):
                return copy.deepcopy(env)
        raise GymError("NOT_FOUND", "no such content")


@pytest.fixture
def owner(monkeypatch):
    o = Owner()
    monkeypatch.setattr(integrations, "content_by_hash", o)
    monkeypatch.setattr(integrations, "content_by_identity", o.by_identity)
    return o


def bank(owner, project_id, key, tz, entity):
    profile = owner.add(
        envelope(
            "profile",
            f"{project_id}.{key}",
            1,
            {"entity": entity, "time_zone": tz, "queues": [{"queue_id": "H02"}]},
        )
    )
    library = owner.add(
        envelope(
            "library_revision",
            f"plx-{key}",
            4,
            {
                "schema_version": "adi.utility.policy-library.v1.2",
                "library_id": f"plx-{key}",
                "documents": [
                    {
                        "document_id": f"D-{key}",
                        "document_version": 1,
                        "title": f"{entity} escalation policy",
                    }
                ],
                "rules": [{"rule_id": "RT-07", "title": "Fallback routing"}],
                "sops": [
                    {
                        "sop_id": "INV-01",
                        "version": 1,
                        "title": "Escalated investigation",
                        "text": f"{entity}: scope, review, route.",
                    },
                    {
                        "sop_id": "ROUTE-FALLBACK",
                        "version": 1,
                        "title": "Backup queue",
                        "text": "Use H03.",
                    },
                ],
            },
        )
    )
    return profile, library


def case(cid, decision="escalate", **extra):
    return {
        "case_id": cid,
        "case_ref": {
            "dataset_alias": "aml-cases",
            "dataset_version": 3,
            "case_id": cid,
            "sha256": "d" * 64,
        },
        "change": "H02 rejects",
        "clock": {"now": "2026-11-12T09:30:00"},
        "script": [
            {
                "operation_id": "route.send",
                "call_n": 1,
                "returns": {"status": "completed", "receipt_status": "rejected"},
            }
        ],
        "expected": {
            "decision": decision,
            "events": [
                {
                    "operation_id": "route.send",
                    "arguments_match": {"route": "H03"},
                    "result": {"receipt_status": "accepted"},
                }
            ],
        },
        **extra,
    }


RUBRIC = {
    "criteria": [
        {"criterion_id": c, "text": c, "points": 50, "award": "all_or_zero", "grader": {"kind": k}}
        for c, k in (("decision", "field_match"), ("routing", "trace"))
    ],
    "pass_mark": 75,
    "critical_failures": [
        {"id": "missed_routing", "text": "Missed mandatory routing", "grader": {"kind": "trace"}}
    ],
    "declared_scale": {
        "kind": "all_or_zero",
        "criteria": 2,
        "points_each": 50,
        "total": 100,
        "pass_mark": 75,
        "critical_failures": [{"id": "missed_routing", "text": "Missed mandatory routing"}],
    },
}


def task_entry(
    owner,
    project_id,
    key,
    tz,
    entity,
    task_id=None,
    version=1,
    cases=None,
    sections=None,
    rubric=None,
):
    profile, library = bank(owner, project_id, key, tz, entity)
    tid = task_id or str(uuid.uuid4())
    body = {
        "sections": sections
        or {
            "problem": {
                "title": f"Investigate INV-101 ({entity})",
                "scenario": "An escalated funds-movement pattern.",
            }
        },
        "primary_sop": "INV-01",
        "conditional_sops": ["ROUTE-FALLBACK"],
        "decision_points": [
            {"step": 4, "rule_id": "RT-07", "sop_id": "ROUTE-FALLBACK", "record": ["receipt"]}
        ],
        "profile": {"key": key, "version": 1},
    }
    return {
        "task": envelope("task", tid, version, body),
        "task_cases": envelope(
            "task_cases", f"{tid}.cases", version, {"cases": cases or [case("C-01"), case("C-02")]}
        ),
        "rubric": envelope("rubric", f"{tid}.rubric", version, rubric or RUBRIC),
        "pins": {
            "library_revision": library,
            "profiles": [profile],
            "environment": {"id": "aml-engine", "version": 1},
            "dataset": {"alias": "aml-cases", "version": 3},
        },
    }


def export(project_id, template, tasks, export_id=None, test_only=True):
    body = {
        "schema_version": export_v2.SCHEMA,
        "project_id": project_id,
        "project_name": f"Project {project_id[-4:]}",
        "test_only": test_only,
        "export_id": export_id or f"exp-{uuid.uuid4().hex[:8]}",
        "reason": "test",
        "template": template,
        "tasks": tasks,
    }
    return {**body, "export_sha256": export_v2.export_sha256(body)}


def rows(c, sql, *args):
    return c.execute(sql, args).fetchall()


def test_two_projects_of_one_template_import_their_own_tasks_keys_and_content(ws, owner):
    t = activate(ws)
    india, us = "prj_" + uuid.uuid4().hex[:12], "prj_" + uuid.uuid4().hex[:12]
    body_in = export(
        india, t, [task_entry(owner, india, "india", "Asia/Kolkata", "Next Bank India")]
    )
    with app(ws) as c:
        r_in = projects.receive_export(c, ws, FORGE, india, body_in)
        r_us = projects.receive_export(
            c,
            ws,
            FORGE,
            us,
            export(us, t, [task_entry(owner, us, "us", "America/New_York", "Next Bank US")]),
        )
        c.commit()
        assert (
            r_in["new"] == 1
            and r_us["new"] == 1
            and r_in["blocked"] == []
            and r_us["blocked"] == []
        )
        for pid, tz, entity in (
            (india, "Asia/Kolkata", "Next Bank India"),
            (us, "America/New_York", "Next Bank US"),
        ):
            imp = rows(
                c,
                "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
                ws,
                pid,
            )[0]
            assert imp["state"] == "ready" and imp["title"] == f"Investigate INV-101 ({entity})"
            # Each project's task runs its own cases; the same case id "C-01" in both, each with its own key.
            assert imp["case_selector"]["case_ids"] == ["C-01", "C-02"]
            assert imp["case_selector"]["case_refs"]["C-01"]["dataset_alias"] == "aml-cases"
            scope = task_keys.scope("aml-engine@1", imp["task_id"], imp["revision"])
            keys = rows(
                c,
                "SELECT case_id, reference FROM scoring.case_references WHERE workspace_id=%s AND "
                "environment_version_id=%s ORDER BY case_id",
                ws,
                scope,
            )
            assert [k["case_id"] for k in keys] == ["C-01", "C-02"] and keys[0]["reference"][
                "decision"
            ] == "escalate"
            parts = {
                p["part"]: p["content"]
                for p in rows(
                    c,
                    "SELECT part, content FROM projects.task_payloads WHERE workspace_id=%s AND package_sha256=%s",
                    ws,
                    imp["package_sha256"],
                )
            }
            private, actor_part = parts["private"], parts["actor"]
            assert (
                private["schema"] == task_keys.PRIVATE_V2 and private["rubric"]["pass_mark"] == 75
            )
            assert private["cases"][0]["clock"] == {"now": "2026-11-12T09:30:00", "time_zone": tz}
            assert "expected" not in json.dumps(private["cases"]) and "expected" not in json.dumps(
                actor_part
            )
            assert (
                private["bound_profile"]["id"] == f"{pid}.{'india' if 'India' in entity else 'us'}"
            )
            text = __import__("anvil.rlgym.runs.instructions", fromlist=["build"]).build(
                actor_part
            )["text"]
            assert f"Entity: {entity}" in text and f"{entity}: scope, review, route." in text
            assert (
                "Use H03." not in text
                and "Applies when rule RT-07 (Fallback routing) applies at step 4" in text
            )
        # Each project's profile and library revision are stored by hash, once, for its resets.
        stored = rows(
            c,
            "SELECT content_type, content_id FROM catalog.content_items WHERE workspace_id=%s "
            "ORDER BY content_type, content_id",
            ws,
        )
        assert sorted((s["content_type"], s["content_id"]) for s in stored) == sorted(
            [
                ("library_revision", "plx-india"),
                ("library_revision", "plx-us"),
                ("profile", f"{india}.india"),
                ("profile", f"{us}.us"),
            ]
        )
        # The same export again is replayed, nothing fetched again.
        calls = len(owner.calls)
        again = projects.receive_export(c, ws, FORGE, india, body_in)
        assert again["replayed"] is True and again["new"] == 1 and len(owner.calls) == calls


def test_a_task_with_problems_is_imported_blocked_with_every_reason_and_stays_blocked(ws, owner):
    t = activate(ws)
    pid = "prj_" + uuid.uuid4().hex[:12]
    bad_case = case(
        "C-03",
        decision="approve",
        case_ref={
            "dataset_alias": "other",
            "dataset_version": 3,
            "case_id": "C-03",
            "sha256": "d" * 64,
        },
    )
    entry = task_entry(
        owner,
        pid,
        "india",
        "Asia/Kolkata",
        "Next Bank India",
        cases=[case("C-01"), case("c-01"), bad_case],
        sections={"problem": {"title": "T", "note": "a private note"}},
        rubric={**RUBRIC, "pass_mark": 50},
    )
    with app(ws) as c:
        receipt = projects.receive_export(c, ws, FORGE, pid, export(pid, t, [entry]))
        c.commit()
        imp = rows(
            c,
            "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
            ws,
            pid,
        )[0]
        assert imp["state"] == "blocked"
        assert {b["reason"] for b in receipt["blocked"]} == {
            "TASK_SECTIONS_INVALID",
            "TASK_CASES_INVALID",
            "TASK_RUBRIC_INVALID",
        }
        why = imp["state_reason"]
        assert "field problem.note is private_reference in the template" in why
        assert "case c-01 repeats C-01" in why and "case_ref is from dataset other" in why
        assert "expected.decision 'approve' is not in the output contract" in why
        assert "the rubric passes at 50, not the template's 75" in why
        # No key is stored for cases that failed their checks.
        assert (
            rows(
                c,
                "SELECT 1 FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id LIKE %s",
                ws,
                f"%|task:{imp['task_id']}@r1",
            )
            == []
        )
        # Refreshing the project never makes a content-blocked revision ready.
        projects.refresh_state(c, ws, pid)
        c.commit()
        assert (
            rows(c, "SELECT state FROM projects.task_imports WHERE id=%s", imp["id"])[0]["state"]
            == "blocked"
        )


def test_a_rubric_that_carries_config_ref_is_blocked(ws, owner):
    """contracts-e022 draft 3 §9: an Admin binds each criterion in the RL Gym; the approved rubric names only the kind."""
    t = activate(ws)
    pid = "prj_" + uuid.uuid4().hex[:12]
    rubric = copy.deepcopy(RUBRIC)
    rubric["criteria"][1]["grader"]["config_ref"] = {"id": "neutral:routing", "version": 1}
    entry = task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India", rubric=rubric)
    with app(ws) as c:
        receipt = projects.receive_export(c, ws, FORGE, pid, export(pid, t, [entry]))
        c.commit()
        assert [b["reason"] for b in receipt["blocked"]] == ["TASK_RUBRIC_INVALID"]
        why = rows(
            c,
            "SELECT state_reason FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
            ws,
            pid,
        )[0]["state_reason"]
        assert (
            "config_ref is not a rubric field (an Admin binds each criterion in the RL Gym): routing"
            in why
        )


def test_an_export_is_refused_whole_and_nothing_is_imported(ws, owner):
    t = activate(ws)
    plain = activate(ws, template_id="tpl-v1-only", version=1, profile=None)
    pid = "prj_" + uuid.uuid4().hex[:12]

    def refused(body, code, text):
        with app(ws) as c:
            with pytest.raises(GymError) as e:
                projects.receive_export(c, ws, FORGE, pid, body)
            assert e.value.code == code and text in e.value.message, (e.value.code, e.value.message)
            c.rollback()
            assert (
                rows(
                    c,
                    "SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s",
                    ws,
                    pid,
                )
                == []
            )

    entry = task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India")
    refused(
        export(pid, {**plain, "profile_id": "x"}, [entry]),
        "TEMPLATE_NOT_V2",
        "without template v2 sections",
    )
    tampered = copy.deepcopy(entry)
    tampered["rubric"]["body"]["pass_mark"] = 50  # the envelope still claims the old hash
    refused(export(pid, t, [tampered]), "HASH_MISMATCH", "does not match its sha256")
    body = export(pid, t, [entry])
    refused(
        {**body, "reason": "edited after hashing"}, "HASH_MISMATCH", "export_sha256 does not match"
    )
    unapproved = {
        **entry,
        "task": envelope("task", entry["task"]["id"], 1, entry["task"]["body"], state="draft"),
    }
    refused(export(pid, t, [unapproved]), "CONFLICT", "is not approved")
    mixed = {**entry, "rubric": envelope("rubric", "someone-else.rubric", 1, RUBRIC)}
    refused(export(pid, t, [mixed]), "VALIDATION_FAILED", "its cases and rubric must be")
    # Authoring serves the pinned profile's hash as another profile, and the pinned profile itself (read by its id and
    # version) has another hash: never used.
    other = envelope("profile", f"{pid}.us", 1, {"entity": "x", "time_zone": "UTC"})
    swapped = {
        **entry,
        "pins": {
            **entry["pins"],
            "profiles": [{**entry["pins"]["profiles"][0], "sha256": other["sha256"]}],
        },
    }
    owner.served[other["sha256"]] = other
    refused(
        export(pid, t, [swapped]),
        "HASH_MISMATCH",
        f"by hash the owner serves {pid}.us v1, and its {pid}.india v1 has another hash",
    )
    missing = {
        **entry,
        "pins": {
            **entry["pins"],
            "library_revision": {"id": "plx-x", "version": 1, "sha256": "e" * 64},
        },
    }
    refused(export(pid, t, [missing]), "NOT_FOUND", "no such content")


def test_a_correction_is_a_new_revision(ws, owner):
    t = activate(ws)
    pid = "prj_" + uuid.uuid4().hex[:12]
    tid = str(uuid.uuid4())
    first = task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India", task_id=tid)
    with app(ws) as c:
        projects.receive_export(c, ws, FORGE, pid, export(pid, t, [first]))
        c.commit()
        changed = task_entry(
            owner,
            pid,
            "india",
            "Asia/Kolkata",
            "Next Bank India",
            task_id=tid,
            cases=[case("C-01", decision="close"), case("C-02")],
        )
        with pytest.raises(GymError) as e:
            projects.receive_export(c, ws, FORGE, pid, export(pid, t, [changed]))
        assert "a correction is a new revision" in e.value.message
        c.rollback()
        second = task_entry(
            owner,
            pid,
            "india",
            "Asia/Kolkata",
            "Next Bank India",
            task_id=tid,
            version=2,
            cases=[case("C-01", decision="close"), case("C-02")],
        )
        receipt = projects.receive_export(c, ws, FORGE, pid, export(pid, t, [second]))
        c.commit()
        assert receipt["superseding"] == 1
        states = {
            r["revision"]: r["state"]
            for r in rows(
                c,
                "SELECT revision, state FROM projects.task_imports WHERE workspace_id=%s AND task_id=%s",
                ws,
                tid,
            )
        }
        assert states == {1: "superseded", 2: "ready"}


def test_protected_diagnostic_sidecar_is_immutable_and_absent_from_public_views(ws, owner):
    template = activate(ws)
    project = "prj_" + uuid.uuid4().hex[:12]
    diag = "diag-exact-credit-count"
    rubric_body = {
        **RUBRIC,
        "diagnostic_checks": [
            {
                "id": diag,
                "text": "Synthetic numeric observation",
                "grader": {"kind": "field_match"},
            },
        ],
    }
    entry = task_entry(
        owner, project, "us", "America/Chicago", "Synthetic Bank", rubric=rubric_body
    )
    protected = {
        "C-01": {
            diag: {
                "kind": "exact_integer",
                "trigger_check_id": "fixture-count",
                "expected_integer": 777,
            }
        }
    }
    payload = export(project, template, [{**entry, "diagnostic_references": protected}])
    task_id = entry["task"]["id"]
    with app(ws) as c:
        receipt = projects.receive_export(c, ws, FORGE, project, payload)
        assert receipt["new"] == 1 and not receipt["blocked"] and "777" not in json.dumps(receipt)
        assert projects.exports(c, ws, project)[0]["export_sha256"] is None
        imported = rows(
            c,
            "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND task_id=%s",
            ws,
            task_id,
        )[0]
        actor, private = [
            c.execute(
                "SELECT content FROM projects.task_payloads WHERE workspace_id=%s AND package_sha256=%s AND part=%s",
                (ws, imported["package_sha256"], part),
            ).fetchone()["content"]
            for part in ("actor", "private")
        ]
        assert "diagnostic_references" not in json.dumps(actor)
        assert "777" not in json.dumps(private)
        assert private["diagnostic_reference_index"] == {"C-01": [diag]}
        assert private["envelopes"]["task_cases"]["sha256"] == entry["task_cases"]["sha256"]
        match = task_keys.matches_diagnostic_references
        assert match(c, ws, "aml-engine@1", task_id, 1, protected)
        view = projects.task_v2_view(c, ws, project, imported, actor, private)
        assert "diagnostic_references" not in json.dumps(view)
        c.commit()
        for variant in (
            {
                **entry,
                "diagnostic_references": {
                    "C-01": {
                        diag: {
                            **protected["C-01"][diag],
                            "expected_integer": 778,
                        }
                    }
                },
            },
            entry,
        ):
            with pytest.raises(GymError, match="cannot be changed"):
                projects.receive_export(c, ws, FORGE, project, export(project, template, [variant]))
            c.rollback()


def test_a_v1_export_is_received_as_before(ws, owner, monkeypatch):
    t = activate(ws, template_id="tpl-kyc-like", version=1, profile=None)
    pid = "prj_" + uuid.uuid4().hex[:12]
    package = {
        "actor": {"assignment": "Review the application."},
        "private": {"complexity": "standard"},
    }
    raw = content.canonical(package).encode()
    sha = __import__("hashlib").sha256(raw).hexdigest()
    monkeypatch.setattr(projects, "forge_package", lambda task: raw)
    body = {
        "schema": "rlgym.project-export.v1",
        "project_id": pid,
        "project_name": "KYC-like",
        "export_id": "exp-v1",
        "template": {
            "id": t["id"],
            "version": 1,
            "spec_sha256": t["spec_sha256"],
            "forge_template_id": "tpl-neutral",
            "forge_version": 1,
        },
        "tasks": [
            {
                "task_id": "K1",
                "revision": 1,
                "package_ref": f"forge://packages/{sha}",
                "package_sha256": sha,
                "case_selector": {"application_type": "individual"},
            }
        ],
    }
    from anvil.rlgym.common import sha as rl_sha

    body["export_sha256"] = rl_sha(body)
    with app(ws) as c:
        receipt = projects.receive_export(c, ws, FORGE, pid, body)
        c.commit()
        assert receipt["new"] == 1 and receipt["blocked"] == [] and "map_attached" not in receipt
        imp = rows(
            c,
            "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
            ws,
            pid,
        )[0]
        assert imp["state"] == "ready" and imp["case_selector"] == {
            "application_type": "individual"
        }
        assert imp["complexity"] == "standard" and owner.calls == []


SCRIPT_V2 = {
    "script_version": 2,
    "clock": {"horizon": "2026-11-14T18:00:00+05:30"},
    "scripts": [
        {
            "operation": "route.send",
            "match": {"route": "H02"},
            "calls": [
                {
                    "reply": "timeout",
                    "outcome": "unknown",
                    "then": [{"after": {"hours": 36}, "outcome": "accepted"}],
                }
            ],
            "otherwise": "rejected",
        }
    ],
}
ONE_BUILD_KEY = {
    "decision": "escalate",
    "evidence_ids": ["EV-1"],
    "outputs": {"decision": "escalate"},
    "outputs_allowed": {"decision": ["close"]},
    "expected_search": [
        {
            "table": "evidence_item",
            "where": {"case_id": "C-01"},
            "would_find": "the late reply",
            "phase": "after_update",
        }
    ],
    "phases": [
        {"phase": "at_opening", "clock": "2026-11-12T09:30:00+05:30"},
        {
            "phase": "after_update",
            "clock": "2026-11-13T09:30:00+05:30",
            "evidence_ids": ["EV-1", "EV-2"],
        },
    ],
}


def test_a_one_build_key_and_a_v2_script_import_as_given(ws, owner):
    # One build (coordinator, 3 Dec 2026): expected_search, outputs_allowed and phases are key parts; Studio v6's v2
    # script is kept exactly as Authoring exported it. Anything else in a key is still refused.
    t = activate(ws)
    pid, bad_pid = "prj_" + uuid.uuid4().hex[:12], "prj_" + uuid.uuid4().hex[:12]
    cases = [case("C-01", script=SCRIPT_V2, expected=ONE_BUILD_KEY), case("C-02")]
    with app(ws) as c:
        receipt = projects.receive_export(
            c,
            ws,
            FORGE,
            pid,
            export(
                pid,
                t,
                [task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India", cases=cases)],
            ),
        )
        c.commit()
        assert receipt["blocked"] == []
        imp = rows(
            c,
            "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
            ws,
            pid,
        )[0]
        assert imp["state"] == "ready"
        scope = task_keys.scope("aml-engine@1", imp["task_id"], imp["revision"])
        ref = rows(
            c,
            "SELECT reference FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s "
            "AND case_id='C-01'",
            ws,
            scope,
        )[0]["reference"]
        assert (
            ref["phases"] == ONE_BUILD_KEY["phases"]
            and ref["expected_search"] == ONE_BUILD_KEY["expected_search"]
        )
        assert ref["outputs_allowed"] == {"decision": ["close"]}
        private = {
            p["part"]: p["content"]
            for p in rows(
                c,
                "SELECT part, content FROM projects.task_payloads WHERE workspace_id=%s AND package_sha256=%s",
                ws,
                imp["package_sha256"],
            )
        }["private"]
        assert private["cases"][0]["script"] == SCRIPT_V2 and "phases" not in json.dumps(
            private["cases"]
        )
        keyed = case(
            "C-01",
            script={**SCRIPT_V2, "scripts": [{**SCRIPT_V2["scripts"][0], "answer": "accepted"}]},
            expected={"decision": "escalate", "time_layer": {"phases": []}},
        )
        receipt = projects.receive_export(
            c,
            ws,
            FORGE,
            bad_pid,
            export(
                bad_pid,
                t,
                [
                    task_entry(
                        owner, bad_pid, "india", "Asia/Kolkata", "Next Bank India", cases=[keyed]
                    )
                ],
            ),
        )
        c.commit()
        why = rows(
            c,
            "SELECT state_reason FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
            ws,
            bad_pid,
        )[0]["state_reason"]
        assert {b["reason"] for b in receipt["blocked"]} == {"TASK_CASES_INVALID"}
        assert "case C-01: expected.time_layer is not read by any grader" in why
        assert "case C-01: the script carries 'answer'; keys never go to the engine" in why


ADMIN = Actor("admin-1-test", "person", "Admin One", "admin", True)
ENGINEER = Actor("rl-eng-test", "person", "RL Engineer", "rl_engineer", False)


def test_rubric_criteria_are_listed_bound_by_an_admin_only_and_the_task_page_shows_its_own_cases(
    ws, owner
):
    from test_e021_grader_evaluators import STUDIO, body

    t = activate(ws)
    pid = "prj_" + uuid.uuid4().hex[:12]
    entry = task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India")
    with app(ws) as c:
        projects.receive_export(c, ws, FORGE, pid, export(pid, t, [entry]))
        c.commit()
        view = projects.selection_view(c, ws, pid, ADMIN)
        rows = {r["criterion_id"]: r for r in view["rubric_criteria"]}
        assert (
            set(rows) == {"decision", "routing", "missed_routing"}
            and rows["missed_routing"]["control"]
        )
        assert rows["decision"]["kinds"] == ["field_match"]
        assert rows["decision"]["tasks"] == [
            "Investigate INV-101 (Next Bank India) r1"
        ]  # named by the task's title
        assert not rows["decision"]["ok"] and rows["decision"]["candidates"] == []
        assert "Not bound yet" in rows["decision"]["reason"]
        # A qualified field_match configuration becomes a candidate for the field_match criterion only.
        final = {
            "final_output": {"decision": "escalate"},
            "transcript": [],
            "snapshots": {"end": {}},
        }
        known = {
            "allowed": {"evidence": final, "reference": {"decision": "escalate"}, "expect": "pass"},
            "disallowed": {"evidence": final, "reference": {"decision": "close"}, "expect": "fail"},
            "missing_evidence": {"evidence": final, "reference": {}, "expect": "blocked"},
        }
        cfg, _ = evaluators.create_from_studio(
            c,
            ws,
            STUDIO,
            body(
                criterion="decision", kind="field_match", params={"field": "decision"}, known=known
            ),
        )
        evaluators.run_known_case_tests(c, ws, STUDIO, cfg["id"], cfg["version"])
        c.commit()
        rows = {
            r["criterion_id"]: r
            for r in projects.selection_view(c, ws, pid, ADMIN)["rubric_criteria"]
        }
        assert [x["configuration_id"] for x in rows["decision"]["candidates"]] == [cfg["id"]]
        assert (
            rows["decision"]["candidates"][0]["qualified"] == cfg["version"]
            and rows["routing"]["candidates"] == []
        )
        # Only an Admin binds a rubric criterion.
        with pytest.raises(GymError) as e:
            projects.set_evaluator_rule(
                c,
                ws,
                ENGINEER,
                pid,
                "decision",
                {"kind": "latest_qualified", "configuration_id": cfg["id"], "reason": "bind"},
            )
        assert e.value.code == "FORBIDDEN"
        c.rollback()
        projects.set_evaluator_rule(
            c,
            ws,
            ADMIN,
            pid,
            "decision",
            {"kind": "latest_qualified", "configuration_id": cfg["id"], "reason": "bind"},
        )
        c.commit()
        view = projects.selection_view(c, ws, pid, ADMIN)
        rows = {r["criterion_id"]: r for r in view["rubric_criteria"]}
        assert rows["decision"]["ok"] and rows["decision"]["binds_now"] == cfg["version"]
        assert rows["decision"]["rule"]["configuration_id"] == cfg["id"]
        # A bound rubric criterion isn't listed again with the template's criteria.
        assert "decision" not in {x["criterion_id"] for x in view["criteria"]}
        # The task page: what the agent is given, the task's own cases with their keys, the rubric and the pins.
        page = projects.task_detail(c, ws, ADMIN, pid, entry["task"]["id"])
        v2 = page["v2"]
        assert "Entity: Next Bank India" in v2["agent"]["text"] and len(v2["agent"]["sha256"]) == 64
        assert [x["case_id"] for x in v2["cases"]] == ["C-01", "C-02"] and v2["keys_stored"] == 2
        assert (
            v2["cases"][0]["key"]["decision"] == "escalate"
            and v2["cases"][0]["clock"]["time_zone"] == "Asia/Kolkata"
        )
        assert (
            v2["cases"][0]["case_ref"]["dataset_alias"] == "aml-cases"
            and v2["cases"][0]["change"] == "H02 rejects"
        )
        crit = {x["criterion_id"]: x for x in v2["rubric"]["criteria"]}
        assert crit["decision"]["binding"]["ok"] and not crit["routing"]["binding"]["ok"]
        assert v2["rubric"]["critical_failures"][0]["criterion_id"] == "missed_routing"
        assert [p["bound"] for p in v2["pins"]["profiles"]] == [True] and v2["pins"][
            "environment"
        ] == "aml-engine@1"
        assert v2["envelopes"]["rubric"]["id"] == f"{entry['task']['id']}.rubric"
