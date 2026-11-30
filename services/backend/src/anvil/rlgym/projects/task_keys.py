"""E-020 / E-021 (stage 5): a task's own cases, hidden keys and rubric, received with Authoring's per-project export.

The export's private part (never the actor part) may carry listed sections of kind `cases` and `rubric`:
- `cases`: {"cases": [{"case_id", "fixture": {...}, "key": {...}}]}. The case IDs go into the task's case selector (so
  a suite runs exactly them); each key is stored as the grader's reference, scoped to the task revision and the pinned
  environment version, behind the same row-level isolation and final-row trigger as Studio's references. The agent
  never sees a key: it isn't in the actor part, and the runner never loads references.
- `rubric`: the declared scale and a grader per criterion; checked here, frozen at admission.

Pins (the export's `pins`, per task or for the whole export): environment_version (required for cases), and the
template, library revision, profile and dataset versions, kept as sent.
"""

from psycopg.types.json import Jsonb

from anvil.rlgym.common import sha
from anvil.rlgym.runs import sections as by_kind

KEY_FIELDS = ("key", "expected", "expected_outcome")


def scope(environment_version_id, task_id, revision):
    return f"{environment_version_id}|task:{task_id}@r{int(revision)}"


def reference_scope(manifest, episode):
    """Where an episode's reference lives: the task-scoped scope for a task graded with its own rubric, else the
    environment version (Studio's references; every KYC task)."""
    env = (manifest.get("environment") or {}).get("version_id")
    task = next(
        (t for t in manifest.get("tasks") or []
         if t.get("task_id") == episode.get("task_id") and t.get("revision") == episode.get("task_revision")),
        None,
    )
    from anvil.rlgym.runs.sampling import task_case_ids

    if task and (task.get("scoring") or {}).get("source") == "rubric" and episode.get("case_id") in task_case_ids(task):
        return scope(env, episode["task_id"], episode["task_revision"])
    return env


def reference_row(c, ws, manifest, episode):
    """The episode's reference row: Studio's (the environment version's), or the task's own key for a task graded with
    its own rubric. For grading and the audited human views only; the runner never reads references."""
    return c.execute(
        "SELECT reference FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s AND case_id=%s",
        (ws, reference_scope(manifest, episode), episode["case_id"]),
    ).fetchone()


def _key_of(case):
    for f in KEY_FIELDS:
        if isinstance(case.get(f), dict):
            return case[f]
    return None


def read(private):
    """(cases [{case_id, fixture, key}], rubric content or None, problems) from a private payload."""
    secs = by_kind.sections_of(private)
    if not by_kind.is_listed(secs):
        return [], None, []
    problems = []
    content = by_kind.find(secs, "cases") or {}
    cases = []
    for cs in (content.get("cases") if isinstance(content, dict) else content) or []:
        if not isinstance(cs, dict) or not cs.get("case_id"):
            problems.append("a case has no case_id")
            continue
        key = _key_of(cs)
        if key is None:
            problems.append(f"case {cs['case_id']} has no hidden key")
        cases.append({"case_id": str(cs["case_id"]), "fixture": cs.get("fixture"), "key": key})
    ids = [c["case_id"] for c in cases]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        problems.append("duplicate case ids: " + ", ".join(dup))
    rubric = by_kind.find(secs, "rubric")
    if cases and not isinstance(rubric, dict):
        problems.append("the task has cases but no rubric")
    if isinstance(rubric, dict):
        from anvil.rlgym.scoring import kinds, s7

        prof, why = s7.profile(rubric)
        if why:
            problems.append(f"rubric: {why}")
        elif prof.get("source") == "rubric":
            missing = sorted(set(prof["weights"]) - set(prof["graders"]))
            if missing:
                problems.append("rubric: no grader for " + ", ".join(missing))
            # The rubric names each grader's kind (contracts-e022 §9); its parameters are the RL Gym evaluator
            # version admission binds, so only the kind is checked here.
            problems += [f"rubric {cid}: unknown grader kind {g.get('kind')!r}" for cid, g in prof["graders"].items()
                         if g.get("kind") not in kinds.KINDS]
    return cases, rubric, problems


def pins_of(body, task):
    return {**((body or {}).get("pins") or {}), **((task or {}).get("pins") or {})}


def store(c, ws, task, cases, pins):
    """Store each case's key under the task-scoped scope. The same key again is a no-op; a different key for the same
    task revision and case is refused (a correction is a new task revision)."""
    env = pins.get("environment_version")
    if not env:
        return ["the export pins no environment_version for the task's cases"]
    where = scope(env, task["task_id"], task["revision"])
    problems = []
    for cs in cases:
        reference = {"source": "authoring", "task_id": task["task_id"], "revision": int(task["revision"]),
                     "case_id": cs["case_id"], **({"fixture": cs["fixture"]} if cs.get("fixture") else {}),
                     "key": cs["key"], **cs["key"]}
        digest = sha(reference)
        have = c.execute(
            "SELECT reference_sha256 FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s AND case_id=%s",
            (ws, where, cs["case_id"]),
        ).fetchone()
        if have:
            if have["reference_sha256"].strip() != digest:
                problems.append(f"case {cs['case_id']}: a different key is already stored for r{task['revision']}")
            continue
        c.execute(
            "INSERT INTO scoring.case_references(workspace_id,environment_version_id,case_id,reference,reference_sha256) VALUES(%s,%s,%s,%s,%s)",
            (ws, where, cs["case_id"], Jsonb(reference), digest),
        )
    return problems
