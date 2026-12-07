"""The framework engines the code runs itself reach a database that lacks them (`migrate` → ensure_frameworks), on a
disposable, fully migrated PostgreSQL (never the stack's). Found in the UC2–UC4 rehearsal: grader-kinds 1 (E-022)
was only in the one-time setup seed, so the local stack refused every grader-kind configuration as "Framework
grader-kinds 1 is not installed". Run as test_e021_content_store.py says (E021_DB=1). Synthetic data only."""

import os
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from test_e021_content_store import _guard

from anvil.rlgym.admin import users
from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import Actor

STUDIO = Actor("studio", "service", "studio")


def owner():
    return psycopg.connect(
        os.environ["MIGRATION_DATABASE_URL"], autocommit=True, row_factory=dict_row
    )


def engine(installed=True, runtime=None, version="1"):
    rid = runtime or f"e022-engine-{uuid.uuid4().hex[:10]}"
    return (
        f"fw-{rid}-{version}",
        rid,
        version,
        "sha256:" + "a" * 64,
        ["final_output"],
        installed,
        "A synthetic engine for this test.",
        "qualified" if installed else "registered",
    )


def test_an_engine_the_database_lacks_is_added_once_and_a_row_that_is_there_never_changes(
    monkeypatch,
):
    _guard()
    new, placeholder = engine(), engine(installed=False)
    monkeypatch.setattr(users, "framework_seed", lambda: [new, placeholder])
    with owner() as c:
        assert users.ensure_frameworks(c) == [new[0]]
        row = c.execute(
            "SELECT * FROM catalog.framework_versions WHERE id=%s", (new[0],)
        ).fetchone()
        assert (row["runtime_id"], row["version"], row["state"], row["installed_locally"]) == (
            new[1],
            "1",
            "qualified",
            True,
        )
        assert row["created_by"] == row["state_changed_by"] == "platform-admin:migrate"
        # A placeholder for an engine that isn't installed stays the setup seed's.
        assert not c.execute(
            "SELECT 1 FROM catalog.framework_versions WHERE id=%s", (placeholder[0],)
        ).fetchone()
        # Again: nothing to add.
        assert users.ensure_frameworks(c) == []
        # A row that is there is never changed, whatever the code now says about it.
        c.execute(
            "UPDATE catalog.framework_versions SET image_digest=%s, state='deprecated' WHERE id=%s",
            ("sha256:" + "b" * 64, new[0]),
        )
        assert users.ensure_frameworks(c) == []
        after = c.execute(
            "SELECT image_digest, state FROM catalog.framework_versions WHERE id=%s", (new[0],)
        ).fetchone()
        assert after == {"image_digest": "sha256:" + "b" * 64, "state": "deprecated"}


def test_the_same_runtime_and_version_under_another_id_is_left_alone(monkeypatch):
    """(runtime_id, version) is unique: an engine registered under another id (e.g. by hand) is the one the catalog
    uses, so nothing is added and nothing fails."""
    _guard()
    there = engine()
    monkeypatch.setattr(users, "framework_seed", lambda: [there])
    with owner() as c:
        c.execute(
            """INSERT INTO catalog.framework_versions(id,runtime_id,version,image_digest,evidence_types,installed_locally,
                 install_note,state,created_by) VALUES(%s,%s,%s,%s,%s,true,'registered by hand','qualified','test')""",
            ("by-hand-" + there[1], there[1], there[2], there[3], there[4]),
        )
        assert users.ensure_frameworks(c) == []
        rows = c.execute(
            "SELECT id FROM catalog.framework_versions WHERE runtime_id=%s", (there[1],)
        ).fetchall()
        assert [r["id"] for r in rows] == ["by-hand-" + there[1]]


def test_with_the_code_engines_ensured_studio_registers_a_grader_kind_configuration():
    """The rehearsal's failing call, end to end: after ensure_frameworks, Studio's POST /evaluators (A-06) for a
    grader-kind configuration is accepted on grader-kinds 1."""
    _guard()
    with owner() as c:
        users.ensure_frameworks(c)
        kinds = c.execute(
            "SELECT * FROM catalog.framework_versions WHERE runtime_id='grader-kinds' AND version='1'"
        ).fetchone()
        assert kinds and kinds["state"] == "qualified" and kinds["installed_locally"]
        assert kinds["evidence_types"] == ["transcript", "final_output", "state"]
        w = str(uuid.uuid4())
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'E-022 engines','dev')",
            (w, "it-e022-" + w[:8]),
        )
    case = {"final_output": {"decision": "escalate"}, "transcript": [], "snapshots": {"end": {}}}
    body = {
        "schema": "rlgym.evaluator-create.v1",
        "id": "neutral-graders:field_match-decision",
        "criterion": "field_match-decision",
        "capability": "neutral-graders",
        "evidence_type": "final_output",
        "framework": {"runtime_id": "grader-kinds", "version": "1"},
        "config": {"runner": "grader_kind", "kind": "field_match", "params": {"field": "decision"}},
        "known_cases": {
            "allowed": {"evidence": case, "reference": {"decision": "escalate"}, "expect": "pass"},
            "disallowed": {"evidence": case, "reference": {"decision": "close"}, "expect": "fail"},
            "missing_evidence": {"evidence": case, "reference": {}, "expect": "blocked"},
        },
        "template": {"id": "tpl-neutral", "key": "neutral", "version": 1},
    }
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as app:
        app.execute("SELECT set_config('rlgym.workspace', %s, false)", (w,))
        row, created = evaluators.create_from_studio(app, w, STUDIO, body)
        app.commit()
    assert created and row["framework_version_id"] == kinds["id"] and row["state"] == "registered"


@pytest.mark.parametrize("fid", ["fw-python-1.0.0", "fw-grader-kinds-1"])
def test_the_code_engines_are_the_installed_rows_of_the_seed(fid):
    _guard()
    installed = [r[0] for r in users.framework_seed() if r[5]]
    assert fid in installed
    with owner() as c:
        users.ensure_frameworks(c)
        assert c.execute("SELECT 1 FROM catalog.framework_versions WHERE id=%s", (fid,)).fetchone()
