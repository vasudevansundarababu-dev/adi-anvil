"""D-189 for template v2 (owner, 2 Dec: "complete all the defects"): an Authoring rlgym.project-export.v2 for a later
active version of the same template moves the project (one append-only row), its tasks import, and its receipt says
so. An export for an earlier version, or for another template, is refused and changes nothing. UC1 US will move this
way when Studio releases its template's next version. Run as test_e021_content_store.py says (E021_DB=1); synthetic,
neutral data only."""

import uuid

import pytest
from test_e021_export_v2 import (  # noqa: F401
    FORGE,
    activate,
    app,
    export,
    owner,
    rows,
    task_entry,
    ws,
)

from anvil.rlgym.common import GymError
from anvil.rlgym.projects import service as projects


def send(w, owner, pid, t):  # noqa: F811
    # Each export carries a task of its own content (a package is identified by its content, not its task id).
    sections = {
        "problem": {
            "title": f"Investigate INV-{uuid.uuid4().hex[:6]} (Next Bank US)",
            "scenario": "An escalated funds-movement pattern.",
        }
    }
    with app(w) as c:
        receipt = projects.receive_export(
            c,
            w,
            FORGE,
            pid,
            export(
                pid,
                t,
                [
                    task_entry(
                        owner, pid, "us", "America/New_York", "Next Bank US", sections=sections
                    )
                ],
            ),
        )
        c.commit()
        return receipt


def project(w, pid):
    with app(w) as c:
        return rows(
            c, "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s", w, pid
        )[0]


def moves(w, pid):
    with app(w) as c:
        return rows(
            c,
            "SELECT * FROM projects.project_template_moves WHERE workspace_id=%s AND project_id=%s",
            w,
            pid,
        )


def test_a_v2_export_for_a_later_version_of_the_same_template_moves_the_project(ws, owner):  # noqa: F811
    tid = f"tpl-uc-{uuid.uuid4().hex[:6]}"
    v1 = activate(ws, template_id=tid, version=1)
    pid = "prj_" + uuid.uuid4().hex[:12]
    first = send(ws, owner, pid, v1)
    assert first["new"] == 1 and first["blocked"] == [] and "template_moved" not in first
    assert project(ws, pid)["template_version"] == 1 and moves(ws, pid) == []

    v2 = activate(ws, template_id=tid, version=2)
    second = send(ws, owner, pid, v2)
    assert (
        second["template_moved"]["from"] == f"{tid}@1"
        and second["template_moved"]["to"] == f"{tid}@2"
    )
    assert second["new"] == 1 and second["blocked"] == []
    p = project(ws, pid)
    assert p["template_version"] == 2 and p["spec_sha256"] == v2["spec_sha256"]
    [m] = moves(ws, pid)
    assert (m["from_version"], m["to_version"], m["from_spec_sha256"]) == (1, 2, v1["spec_sha256"])
    # Both exports' tasks are kept: the one exported on v1 as history, the new one ready on v2.
    with app(ws) as c:
        states = sorted(
            r["state"]
            for r in rows(
                c,
                "SELECT state FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
                ws,
                pid,
            )
        )
    assert states == ["ready", "ready"]

    # The same v2 export story again moves nothing more.
    again = send(ws, owner, pid, v2)
    assert "template_moved" not in again and len(moves(ws, pid)) == 1


def test_an_earlier_version_or_another_template_is_refused_and_changes_nothing(ws, owner):  # noqa: F811
    tid = f"tpl-uc-{uuid.uuid4().hex[:6]}"
    v1, v2 = activate(ws, template_id=tid, version=1), activate(ws, template_id=tid, version=2)
    other = activate(ws, template_id=f"tpl-other-{uuid.uuid4().hex[:6]}", version=3)
    pid = "prj_" + uuid.uuid4().hex[:12]
    send(ws, owner, pid, v2)
    for t, why in (
        (v1, f"{pid} is on {tid} v2; an export for the earlier v1 is refused"),
        (
            other,
            f"A project belongs to one template: {pid} is on {tid}, so an export for {other['id']}",
        ),
    ):
        with pytest.raises(GymError) as exc:
            send(ws, owner, pid, t)
        assert why in exc.value.message
    assert project(ws, pid)["template_version"] == 2 and moves(ws, pid) == []
