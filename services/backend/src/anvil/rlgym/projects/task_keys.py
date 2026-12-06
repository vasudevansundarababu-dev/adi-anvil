"""E-020 / E-022: a task's own keys and rubric (Authoring's rlgym.project-export.v2, received by export_v2).

- Keys: each case's `expected` is stored as the grader's reference in scoring.case_references, scoped to the task
  revision and the environment version the task pins (`<environment version>|task:<id>@r<rev>`), behind the same
  row-level isolation and final-row trigger as Studio's references. The agent never sees a key: it isn't in the agent's
  part, the runner never loads references, and the engine is never sent one.
- The rubric: in the task's private part (`rubric`), read by admission (the scoring profile and its graders) and by the
  project's evaluator rules; KYC's S7 is read from its keyed sections exactly as before.
"""

from psycopg.types.json import Jsonb

from anvil.rlgym.common import sha
from anvil.rlgym.runs import sections as by_kind
from anvil.rlgym.scoring.diagnostic_references import KEY as DIAGNOSTIC_REFERENCES
from anvil.rlgym.scoring.diagnostic_references import public as public_reference

# The private part a v2 task is stored with (export_v2.private_part).
PRIVATE_V2 = "rlgym.task-private.v2"


def scope(environment_version_id, task_id, revision):
    return f"{environment_version_id}|task:{task_id}@r{int(revision)}"


def reference_scope(manifest, episode):
    """Where an episode's reference lives: the task-scoped scope for a task graded with its own rubric, else the
    environment version (Studio's references; every KYC task)."""
    env = (manifest.get("environment") or {}).get("version_id")
    task = next(
        (
            t
            for t in manifest.get("tasks") or []
            if t.get("task_id") == episode.get("task_id")
            and t.get("revision") == episode.get("task_revision")
        ),
        None,
    )
    from anvil.rlgym.runs.sampling import task_case_ids

    if (
        task
        and (task.get("scoring") or {}).get("source") == "rubric"
        and episode.get("case_id") in task_case_ids(task)
    ):
        return scope(env, episode["task_id"], episode["task_revision"])
    return env


def reference_row(c, ws, manifest, episode, *, include_diagnostics=False):
    """The episode's reference row: Studio's (the environment version's), or the task's own key for a task graded with
    its own rubric. For grading and the audited human views only; the runner never reads references."""
    row = c.execute(
        "SELECT reference FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s AND case_id=%s",
        (ws, reference_scope(manifest, episode), episode["case_id"]),
    ).fetchone()
    if row and not include_diagnostics:
        return {**row, "reference": public_reference(row["reference"])}
    return row


def matches_diagnostic_references(c, ws, environment, task_id, revision, protected):
    rows = c.execute(
        """SELECT case_id, reference->%s::text AS diagnostic_references FROM scoring.case_references
           WHERE workspace_id=%s AND environment_version_id=%s AND reference ? %s""",
        (DIAGNOSTIC_REFERENCES, ws, scope(environment, task_id, revision), DIAGNOSTIC_REFERENCES),
    ).fetchall()
    return {row["case_id"]: row["diagnostic_references"] for row in rows} == protected


def is_v2(private):
    return isinstance(private, dict) and private.get("schema") == PRIVATE_V2


def rubric_of(private):
    """A task's rubric from its private part: a v2 task's own rubric, else the rubric-kind section of its keyed
    sections (KYC's S7, read exactly as before)."""
    if is_v2(private):
        return private.get("rubric")
    return by_kind.find(((private or {}).get("authored") or {}).get("sections") or {}, "rubric")


def store(c, ws, task_id, revision, environment_version_id, cases):
    """Store each case's key (`{case_id, case_ref, key}`) under the task-scoped scope. The same key again is a no-op; a
    different key for the same task revision and case is refused (a correction is a new task revision). Returns the
    problems (empty when every key is stored or already there)."""
    where = scope(environment_version_id, task_id, revision)
    problems = []
    for cs in cases:
        reference = {
            "source": "authoring",
            "task_id": task_id,
            "revision": int(revision),
            "case_id": cs["case_id"],
            **({"case_ref": cs["case_ref"]} if cs.get("case_ref") else {}),
            "key": cs["key"],
            **cs["key"],
        }
        digest = sha(reference)
        have = c.execute(
            "SELECT reference_sha256 FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s AND case_id=%s",
            (ws, where, cs["case_id"]),
        ).fetchone()
        if have:
            if have["reference_sha256"].strip() != digest:
                problems.append(
                    f"case {cs['case_id']}: a different key is already stored for r{int(revision)}"
                )
            continue
        c.execute(
            "INSERT INTO scoring.case_references(workspace_id,environment_version_id,case_id,reference,reference_sha256) VALUES(%s,%s,%s,%s,%s)",
            (ws, where, cs["case_id"], Jsonb(reference), digest),
        )
    return problems
