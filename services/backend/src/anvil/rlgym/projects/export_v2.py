"""rlgym.project-export.v2 (E-021 / E-022; Authoring's final shape, 30 Nov): a template v2 project's approved tasks,
each as three envelopes (task, task_cases, rubric) and its pins, received through the same template, project and receipt
steps as v1 (projects/service.py). Every choice below is in rlgym-aml-build.md (D8).

Refused whole, nothing imported (as v1 refuses a package that doesn't match its hash):
- the body: schema, project, test_only, required parts, the export hash (JCS of the body without export_sha256);
- the template: inactive, a test channel for a real project, another fingerprint, or no template v2 profile (A1);
- an envelope that fails verification (adi.content.v1, its type, body schema major, approval, JCS hash, owner) or whose
  ids and versions don't belong together; malformed pins; a pinned profile or library revision Authoring can't serve,
  or serves as something else.
Imported but blocked, with every problem named (the revision is kept and never runs; a correction is a new revision):
- TASK_SECTIONS_INVALID: a section, field, SOP or decision point the template or library doesn't declare; a private or
  undeclared field in the agent's part; a task profile that isn't one of its pins;
- TASK_CASES_INVALID: no cases, a repeated case id, a bad case_ref, clock, script or key, a key that differs from the
  one stored for the same revision;
- TASK_RUBRIC_INVALID: a rubric the RL Gym can't grade exactly, a grader kind the template doesn't allow, or a rubric
  that leaves its template's declared scale;
- TASK_NO_INSTRUCTIONS: nothing to give the agent.
Stored: the agent's part (the task joined with its template, template_v2.join), the private part (the rubric, each
case's engine content and the pins), each case's key (task_keys.store: for the grader only), and the task's profiles
and library revision by hash in the content store, for its resets.
"""

import datetime as dt
import re
import zoneinfo
from uuid import uuid4

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import template_v2
from anvil.rlgym.common import GymError, emit, require, sha
from anvil.rlgym.projects import task_keys
from anvil.rlgym.runs import content, instructions

SCHEMA = "rlgym.project-export.v2"
TEMPLATE_KEYS = ("id", "version", "spec_sha256", "forge_template_id", "forge_version", "profile_id")
ACTOR_V2 = "rlgym.task-actor.v2"
OWNER = "authoring"
SHA = re.compile(r"^[0-9a-f]{64}$")
CASE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
# contracts-e022 §8's key parts, each read by a grader kind; `rules` (the rule and SOP ids that apply to the case, read by
# rules_cited) is the RL Gym's proposed addition to §8 (30 Nov). D-220 (owner, 2 Dec): `outputs` {output field: value},
# the output fields a configuration compares (field_match from_key outputs.<field>, e.g. UC1's trigger checks).
# One build (coordinator, 3 Dec 2026), for UC1–UC4 with Studio's time layer:
# - expected_search: where the gap is, [{table, where, would_find, ids?, phase?}] (C2's searched_before_gap);
# - outputs_allowed: {output field: [the other values the case allows]} (G1, field_match allowed_from_key);
# - phases: [{phase, clock, …the key parts that phase changes}], the key as it stands as the clock moves.
# A key may also carry a field one of its template's checks reads (G2: UC2 CF7's `when` on h05_answer).
KEY_PARTS = (
    "decision",
    "evidence_ids",
    "state",
    "events",
    "critical_controls",
    "rules",
    "outputs",
    "expected_search",
    "outputs_allowed",
    "phases",
)


def is_v2(body):
    return isinstance(body, dict) and body.get("schema_version") == SCHEMA


def export_sha256(body):
    """The shared rule (Authoring's change 8): the JCS sha256 of the body without `export_sha256`."""
    try:
        return content.content_sha256({k: v for k, v in body.items() if k != "export_sha256"})
    except content.CanonicalError as exc:
        raise GymError("VALIDATION_FAILED", f"the export body can't be hashed: {exc}") from exc


# --- refused whole ------------------------------------------------------------------------------------------------


def _template_block(t):
    require(
        isinstance(t, dict), "VALIDATION_FAILED", "template must be an object", field="template"
    )
    extra = sorted(set(t) - set(TEMPLATE_KEYS))
    missing = [k for k in TEMPLATE_KEYS if t.get(k) in (None, "")]
    require(
        not missing and not extra,
        "VALIDATION_FAILED",
        "template must be exactly {"
        + ", ".join(TEMPLATE_KEYS)
        + "}"
        + (f"; missing {', '.join(missing)}" if missing else "")
        + (f"; unknown {', '.join(extra)}" if extra else ""),
        field="template",
    )
    for k in ("version", "forge_version"):
        require(
            str(t[k]).isdigit() and int(t[k]) >= 1,
            "VALIDATION_FAILED",
            f"template.{k} must be a positive integer",
        )


def _ref(x, what, needs=("id", "version", "sha256")):
    ok = isinstance(x, dict) and all(x.get(k) not in (None, "") for k in needs)
    require(ok, "VALIDATION_FAILED", f"pins.{what} must be {{{', '.join(needs)}}}")
    if "sha256" in needs:
        require(
            SHA.match(str(x["sha256"])),
            "VALIDATION_FAILED",
            f"pins.{what}.sha256 must be 64 lower-case hex",
        )
    return x


def _pins(pins):
    require(isinstance(pins, dict), "VALIDATION_FAILED", "each task needs its pins")
    _ref(pins.get("library_revision"), "library_revision")
    profiles = pins.get("profiles")
    require(
        isinstance(profiles, list) and profiles,
        "VALIDATION_FAILED",
        "pins.profiles must list the task's profiles",
    )
    for i, p in enumerate(profiles):
        _ref(p, f"profiles[{i}]")
    _ref(pins.get("environment"), "environment", ("id", "version"))
    _ref(pins.get("dataset"), "dataset", ("alias", "version"))
    require(
        str(pins["environment"]["version"]).isdigit(),
        "VALIDATION_FAILED",
        "pins.environment.version is an integer",
    )
    return pins


def environment_version_id(pins):
    """The RL Gym's registry version a task pins: `<environment key>@<version>` (contracts-e022 §3)."""
    return f"{pins['environment']['id']}@{int(pins['environment']['version'])}"


def _contains_diagnostic_references(value):
    if isinstance(value, dict):
        return "diagnostic_references" in value or any(
            _contains_diagnostic_references(v) for v in value.values()
        )
    if isinstance(value, list):
        return any(_contains_diagnostic_references(v) for v in value)
    return False


def _diagnostic_references(entry, cases, rubric):
    from anvil.rlgym.scoring import diagnostic_references as refs
    from anvil.rlgym.scoring import s7

    if refs.KEY not in entry:
        return {}
    protected = entry[refs.KEY]
    require(
        isinstance(protected, dict) and protected,
        "VALIDATION_FAILED",
        "diagnostic references need a nonempty case map",
    )
    rows = cases.get("cases") if isinstance(cases, dict) else None
    require(
        isinstance(rows, list) and isinstance(rubric, dict),
        "VALIDATION_FAILED",
        "diagnostic references require an approved rubric and case list",
    )
    case_ids = {
        row["case_id"]
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("case_id"), str)
    }
    diagnostics, why = s7.diagnostic_rows(rubric)
    allowed = {row["id"]: row["grader"]["kind"] for row in diagnostics}
    require(
        not why and protected.keys() <= case_ids,
        "VALIDATION_FAILED",
        "diagnostic references must belong to cases in this approved task revision",
    )
    for scoped in protected.values():
        require(
            isinstance(scoped, dict) and scoped and scoped.keys() <= allowed.keys(),
            "VALIDATION_FAILED",
            "diagnostic references must name declared reporting-only checks",
        )
        for diagnostic_id, value in scoped.items():
            ref = refs.parse(value)
            require(
                ref is not None and refs.KINDS[ref.kind] == allowed[diagnostic_id],
                "VALIDATION_FAILED",
                "diagnostic reference has the wrong protected shape for the declared grader",
            )
    return protected


def _prepare(c, ws, entry):
    """Verify one task entry before anything is written; fetch and store its profiles and library revision by hash."""
    require(
        isinstance(entry, dict), "VALIDATION_FAILED", "each task is an object of envelopes and pins"
    )
    task_env = content.verify(entry.get("task"), "task")
    cases_env = content.verify(entry.get("task_cases"), "task_cases")
    rubric_env = content.verify(entry.get("rubric"), "rubric")
    tid, ver = str(task_env["id"]), str(task_env["version"])
    for env, kind in ((task_env, "task"), (cases_env, "task_cases"), (rubric_env, "rubric")):
        require(
            env.get("owner_app") == OWNER,
            "VALIDATION_FAILED",
            f"{kind} {env.get('id')} is not Authoring's",
        )
    require(
        cases_env["id"] == f"{tid}.cases" and rubric_env["id"] == f"{tid}.rubric",
        "VALIDATION_FAILED",
        f"task {tid}: its cases and rubric must be {tid}.cases and {tid}.rubric",
    )
    require(
        str(cases_env["version"]) == ver and str(rubric_env["version"]) == ver,
        "VALIDATION_FAILED",
        f"task {tid}: its task, cases and rubric are one approved version (v{ver})",
    )
    require(
        ver.isdigit() and int(ver) >= 1,
        "VALIDATION_FAILED",
        f"task {tid}: version must be a positive integer",
    )
    require(
        not any(
            _contains_diagnostic_references(env["body"])
            for env in (task_env, cases_env, rubric_env)
        ),
        "VALIDATION_FAILED",
        "diagnostic references belong only in the protected export sidecar",
    )
    protected = _diagnostic_references(entry, cases_env["body"], rubric_env["body"])
    pins = _pins(entry.get("pins"))
    profiles = [
        content.fetch(c, OWNER, "profile", p, ws, fetched_by="export") for p in pins["profiles"]
    ]
    library = content.fetch(
        c, OWNER, "library_revision", pins["library_revision"], ws, fetched_by="export"
    )
    bundle = {
        "task": task_env["sha256"],
        "task_cases": cases_env["sha256"],
        "rubric": rubric_env["sha256"],
        "pins": pins,
    }
    return {
        "task_id": tid,
        "revision": int(ver),
        "task": task_env,
        "task_cases": cases_env,
        "rubric": rubric_env,
        "pins": pins,
        "profiles": profiles,
        "library": library,
        "diagnostic_references": protected,
        # One identity for everything the revision was approved with: a change to any part or pin is a new package.
        "package_sha256": content.content_sha256(bundle),
    }


# --- blocked, each problem named ----------------------------------------------------------------------------------


def _bound_profile(project_id, task_body, profiles):
    """The profile the task binds (its `profile {key, version}`), which must be one of its pins."""
    want = task_body.get("profile")
    if not isinstance(want, dict) or not want.get("key"):
        return None, ["the task names no profile {key, version}"]
    pid = f"{project_id}.{want['key']}"
    got = next(
        (
            p
            for p in profiles
            if str(p["id"]) == pid and str(p["version"]) == str(want.get("version"))
        ),
        None,
    )
    if got is None:
        return None, [
            f"the task's profile {pid} v{want.get('version')} is not one of its pinned profiles"
        ]
    return got, []


def _time_zone(bound):
    tz = ((bound or {}).get("body") or {}).get("time_zone")
    if not isinstance(tz, str):
        return None
    try:
        zoneinfo.ZoneInfo(tz)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return None
    return tz


def _clock(cs, bound):
    """The reset's clock for a case: its own `now` (a local time, no offset) in the bound profile's time zone."""
    clock = cs.get("clock")
    if clock is None:
        return None, []
    now = clock.get("now") if isinstance(clock, dict) else None
    try:
        parsed = dt.datetime.fromisoformat(now) if isinstance(now, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is not None:
        return None, [
            f"case {cs.get('case_id')}: clock.now must be a local date and time without an offset"
        ]
    tz = _time_zone(bound)
    if tz is None:
        return None, [
            f"case {cs.get('case_id')} has a clock, but the bound profile names no valid time_zone"
        ]
    return {"now": now, "time_zone": tz}, []


def _script_v2_problems(cid, script):
    """Studio v6 §2's v2 script, kept exactly as Studio gave it: {script_version: 2, clock?: {horizon}, scripts:
    [{operation, …}]}. The engine checks the rest at reset (a bad one is refused there, changing nothing)."""
    out = []
    steps = script.get("scripts")
    if not isinstance(steps, list):
        out.append(f"case {cid}: a v2 script's scripts must be a list")
    else:
        for s in steps:
            if not (isinstance(s, dict) and isinstance(s.get("operation"), str) and s["operation"]):
                out.append(f"case {cid}: a v2 script entry has no operation")
                break
    clock = script.get("clock")
    if clock is not None and not (
        isinstance(clock, dict) and isinstance(clock.get("horizon"), str)
    ):
        out.append(f"case {cid}: a v2 script's clock is {{horizon}}")
    hit = content.key_member(script)
    if hit:
        out.append(f"case {cid}: the script carries {hit!r}; keys never go to the engine")
    return out


def _script_problems(cid, script):
    if script is None:
        return []
    if isinstance(script, dict) and "script_version" in script:
        if script["script_version"] != 2 or isinstance(script["script_version"], bool):
            return [
                f"case {cid}: script_version {script['script_version']!r} is not one the RL Gym sends (2)"
            ]
        return _script_v2_problems(cid, script)
    if not isinstance(script, list):
        return [f"case {cid}: script must be a list (v1) or {{script_version: 2, scripts}} (v2)"]
    out = []
    for s in script:
        if (
            not isinstance(s, dict)
            or not isinstance(s.get("operation_id"), str)
            or not s["operation_id"]
        ):
            out.append(f"case {cid}: a script entry has no operation_id")
            continue
        n = s.get("call_n")
        if not (n == "*" or (isinstance(n, int) and not isinstance(n, bool) and n >= 1)):
            out.append(
                f'case {cid}: script {s["operation_id"]} call_n must be a call number from 1, or "*"'
            )
        if not isinstance(s.get("returns"), dict) or not isinstance(
            s["returns"].get("status"), str
        ):
            out.append(f"case {cid}: script {s['operation_id']} must return a status")
        if any(k in s for k in content.KEY_FIELDS):
            out.append(
                f"case {cid}: a script entry carries a key field; keys never go to the engine"
            )
    return out


def template_key_fields(profile):
    """The case key's top-level fields the template's own checks read (its controls' and criteria's), besides the parts
    every grader kind reads: e.g. UC2 CF7's `when` on h05_answer."""
    from anvil.rlgym.scoring import kinds

    checks = [
        *template_v2.template_checks(profile).values(),
        *template_v2.template_criterion_checks(profile).values(),
    ]
    return set().union(*(kinds.key_fields_read(c) for c in checks)) if checks else set()


def _key_problems(cid, key, decisions, fields=None, read=frozenset(), where="expected"):
    """Why a case key can't be graded: a part no grader reads, or a part in the wrong shape. `read`: the other top-level
    fields the template's checks read. A phase is checked like a key ({phase, clock} beside the parts it changes)."""
    from anvil.rlgym.scoring import kinds

    if not isinstance(key, dict) or not key:
        return [f"case {cid} has no expected outcome"]
    known = set(KEY_PARTS) | set(read) | ({"phase", "clock"} if where != "expected" else set())
    out = [f"case {cid}: {where}.{k} is not read by any grader" for k in sorted(set(key) - known)]
    if "outputs" in key:
        outs = key["outputs"]
        if not isinstance(outs, dict) or not outs:
            out.append(
                f"case {cid}: {where}.outputs is {{output field: value}}, the fields a configuration compares"
            )
        elif fields is not None:
            out += [
                f"case {cid}: {where}.outputs.{k} is not a field of the output contract"
                for k in sorted(set(outs) - fields)
            ]
    if "outputs_allowed" in key:
        allowed = key["outputs_allowed"]
        if not (
            isinstance(allowed, dict)
            and allowed
            and all(
                isinstance(v, list) and all(isinstance(x, (str, int, float, bool)) for x in v)
                for v in allowed.values()
            )
        ):
            out.append(
                f"case {cid}: {where}.outputs_allowed is {{output field: [the other values the case allows]}}"
            )
        elif fields is not None:
            out += [
                f"case {cid}: {where}.outputs_allowed.{k} is not a field of the output contract"
                for k in sorted(set(allowed) - fields)
            ]
    if "expected_search" in key:
        search = key["expected_search"]
        entries = search if isinstance(search, list) else [search]
        out += [
            f"case {cid}: {where}.expected_search{p}"
            for p in kinds.expected_search_problems(entries)
        ]
    if where == "expected" and "phases" in key:
        bad = kinds.phase_problems(key["phases"])
        out += [f"case {cid}: expected.{p}" for p in bad]
        if not bad:
            for i, ph in enumerate(key["phases"]):
                out += _key_problems(
                    cid, ph, decisions, fields, read, where=f"expected.phases[{i}] ({ph['phase']})"
                )
    if "decision" in key:
        if not isinstance(key["decision"], str) or not key["decision"]:
            out.append(f"case {cid}: {where}.decision must be a value")
        elif decisions is not None and key["decision"] not in decisions:
            out.append(
                f"case {cid}: {where}.decision {key['decision']!r} is not in the output contract"
            )
    ev = key.get("evidence_ids")
    if ev is not None and not (isinstance(ev, list) and all(isinstance(x, str) and x for x in ev)):
        out.append(f"case {cid}: {where}.evidence_ids must list record ids")
    rules = key.get("rules")
    if rules is not None and not (
        isinstance(rules, list) and all(isinstance(x, str) and x for x in rules)
    ):
        out.append(f"case {cid}: {where}.rules must list the rule and SOP ids that apply")
    for st in key.get("state") or []:
        if not (
            isinstance(st, dict)
            and isinstance(st.get("collection"), str)
            and isinstance(st.get("match"), dict)
            and isinstance(st.get("fields"), dict)
        ):
            out.append(f"case {cid}: each {where}.state is {{collection, match, fields}}")
            break
    for e in key.get("events") or []:
        if not (
            isinstance(e, dict)
            and isinstance(e.get("operation_id"), str)
            and e["operation_id"]
            and isinstance(e.get("arguments_match", {}), dict)
            and isinstance(e.get("result", {}), dict)
        ):
            out.append(
                f"case {cid}: each {where}.events entry is {{operation_id, arguments_match?, result?}}"
            )
            break
    for k in ("state", "events", "critical_controls"):
        if k in key and not isinstance(key[k], list):
            out.append(f"case {cid}: {where}.{k} must be a list")
    return out


def _cases(body, pins, bound, profile):
    """(engine cases, keys, problems): each case's engine content (case_ref, clock, script) and its key."""
    cases = (body or {}).get("cases")
    if not isinstance(cases, list) or not cases:
        return [], [], ["the task has no cases"]
    decisions = template_v2.decision_values(profile)
    fields = template_v2.output_fields(profile)
    read = template_key_fields(profile)
    engine, keys, problems, seen = [], [], [], {}
    for cs in cases:
        cid = cs.get("case_id") if isinstance(cs, dict) else None
        if not isinstance(cid, str) or not CASE_ID.match(cid):
            problems.append(f"case id {cid!r} is not a case id")
            continue
        if cid.lower() in seen:
            problems.append(
                f"case {cid} repeats {seen[cid.lower()]} (case ids are unique, ignoring case)"
            )
            continue
        seen[cid.lower()] = cid
        ref = cs.get("case_ref")
        ref_ok = (
            isinstance(ref, dict)
            and isinstance(ref.get("dataset_alias"), str)
            and ref["dataset_alias"]
            and str(ref.get("dataset_version", "")).isdigit()
            and isinstance(ref.get("case_id"), str)
            and ref["case_id"]
            and SHA.match(str(ref.get("sha256", "")))
        )
        if not ref_ok:
            problems.append(
                f"case {cid}: case_ref must be {{dataset_alias, dataset_version, case_id, sha256}}"
            )
        elif ref["dataset_alias"] != pins["dataset"]["alias"]:
            problems.append(
                f"case {cid}: case_ref is from dataset {ref['dataset_alias']}, not the task's "
                f"{pins['dataset']['alias']}"
            )
        clock, why = _clock(cs, bound)
        problems += (
            why
            + _script_problems(cid, cs.get("script"))
            + _key_problems(cid, cs.get("expected"), decisions, fields, read)
        )
        engine.append(
            {
                "case_id": cid,
                "case_ref": ref,
                **{k: cs[k] for k in ("change", "variant") if isinstance(cs.get(k), str) and cs[k]},
                **({"clock": clock} if clock else {}),
                **({"script": cs["script"]} if cs.get("script") else {}),
            }
        )
        keys.append({"case_id": cid, "case_ref": ref, "key": cs.get("expected")})
    return engine, keys, problems


def _rubric_problems(rubric, profile):
    from anvil.rlgym.scoring import kinds, s7

    prof, why = s7.profile(rubric)
    if why:
        return [why]
    if prof.get("source") != "rubric":
        return ["the rubric doesn't declare its scale (criteria with points and awards, pass_mark)"]
    out = []
    allowed = template_v2.grader_kinds(profile)
    named = [*(rubric.get("criteria") or []), *(rubric.get("critical_failures") or [])]
    carrying = sorted(
        str(x.get("criterion_id") or x.get("id"))
        for x in named
        if isinstance(x, dict) and isinstance(x.get("grader"), dict) and "config_ref" in x["grader"]
    )
    if carrying:
        # contracts-e022 draft 3 §9: binding lives in the RL Gym (an Admin, per criterion), so the approved rubric names
        # only the kind; an evaluator id here would be an SME's pick or an edited rubric.
        out.append(
            "config_ref is not a rubric field (an Admin binds each criterion in the RL Gym): "
            + ", ".join(carrying)
        )
    for cid, g in sorted(prof["graders"].items()):
        kind = g.get("kind")
        if kind not in kinds.KINDS:
            out.append(f"{cid}: the RL Gym has no grader kind {kind!r}")
        elif allowed is not None and kind not in allowed:
            out.append(f"{cid}: the template doesn't allow grader kind {kind}")
    missing = sorted(set(prof["weights"]) - set(prof["graders"]))
    if missing:
        out.append("no grader kind for " + ", ".join(missing))
    # A1: a control the template gives a check carries it untouched, with its grader {kind, criterion}.
    return (
        out
        + template_v2.rubric_within_scale(rubric, profile)
        + template_v2.rubric_check_problems(rubric, profile)
    )


def private_part(p, bound, engine_cases):
    return {
        "schema": task_keys.PRIVATE_V2,
        "envelopes": {k: content.ref(p[k]) for k in ("task", "task_cases", "rubric")},
        "pins": p["pins"],
        "bound_profile": content.ref(bound) if bound else None,
        "rubric": p["rubric"]["body"],
        **(
            {
                "diagnostic_reference_index": {
                    case: sorted(scoped) for case, scoped in protected.items()
                }
            }
            if (protected := p.get("diagnostic_references"))
            else {}
        ),
        "cases": engine_cases,
    }


def _check(project_id, p, profile):
    """(actor part, private part, selector, keys, problems by code) for one verified task."""
    body = p["task"]["body"] if isinstance(p["task"]["body"], dict) else {}
    problems = {}
    bound, why = _bound_profile(project_id, body, p["profiles"])
    sections, join_problems = template_v2.join(
        profile, body, (p["library"] or {}).get("body"), bound
    )
    if (p["library"]["body"] or {}).get("schema_version") not in template_v2.LIBRARY_FORMATS:
        why = why + [
            f"the pinned library revision's format {p['library']['body'].get('schema_version')!r} is not one "
            f"of {', '.join(template_v2.LIBRARY_FORMATS)}"
        ]
    problems["TASK_SECTIONS_INVALID"] = why + join_problems
    engine, keys, case_problems = _cases(p["task_cases"]["body"], p["pins"], bound, profile)
    protected = p.get("diagnostic_references") or {}
    for item in keys:
        if isinstance(item["key"], dict) and (scoped := protected.get(item["case_id"])):
            item["key"] = {**item["key"], task_keys.DIAGNOSTIC_REFERENCES: scoped}
    problems["TASK_CASES_INVALID"] = case_problems
    problems["TASK_RUBRIC_INVALID"] = _rubric_problems(p["rubric"]["body"], profile)
    actor = {"schema": ACTOR_V2, "sections": sections, "task": body}
    no_text = instructions.problem(actor)
    problems["TASK_NO_INSTRUCTIONS"] = [no_text] if no_text else []
    # E-023: each case's variation (Authoring's `variant`) too, so a suite can run the first N of each variation. It is
    # never sent to the engine or shown to the agent.
    variants = {
        e["case_id"]: e["variant"]
        for e in engine
        if isinstance(e.get("variant"), str) and e["variant"]
    }
    selector = {
        "case_ids": [k["case_id"] for k in keys],
        "case_refs": {k["case_id"]: k["case_ref"] for k in keys if isinstance(k["case_ref"], dict)},
        **({"case_variants": variants} if variants else {}),
    }
    return (
        actor,
        private_part(p, bound, engine),
        selector,
        keys,
        {k: v for k, v in problems.items() if v},
    )


# --- receive ------------------------------------------------------------------------------------------------------


def receive(c, ws, actor, project_id, body):
    """POST /projects/{project_id}/exports with an rlgym.project-export.v2 body."""
    from anvil.rlgym.projects import service as projects

    projects.check_export_fields(body, project_id)
    expected = export_sha256(body)
    restrict_digest = isinstance(body["tasks"], list) and any(
        isinstance(task, dict) and "diagnostic_references" in task for task in body["tasks"]
    )
    require(
        body["export_sha256"] == expected,
        "HASH_MISMATCH",
        "export_sha256 does not match the export body",
        **({} if restrict_digest else {"expected": expected, "got": body["export_sha256"]}),
    )
    replayed = projects.replayed_export(c, ws, project_id, body)
    if replayed:
        return replayed
    t = body["template"]
    _template_block(t)
    activation = projects.active_template(c, ws, body, t)
    profile = activation.get(template_v2.PROFILE_FIELD)
    if not profile:
        raise GymError(
            "TEMPLATE_NOT_V2",
            f"Template {t['id']} v{t['version']} is activated without template v2 sections; a v2 export needs them "
            "(Studio activates template v2 with its authoring profile)",
        )
    require(
        t["profile_id"] == profile.get("profileId"),
        "VALIDATION_FAILED",
        f"the export's template profile {t['profile_id']} is not the activated one ({profile.get('profileId')})",
    )
    require(isinstance(body["tasks"], list), "VALIDATION_FAILED", "tasks must be a list")
    # Verify every task first: nothing is imported from a partially valid export.
    prepared = [_prepare(c, ws, entry) for entry in body["tasks"]]
    ids = [p["task_id"] for p in prepared]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    require(not dup, "VALIDATION_FAILED", "a task appears more than once: " + ", ".join(dup))
    moved = projects.project_for_export(c, ws, actor, project_id, body, activation, t)
    counts = {"new": 0, "superseding": 0, "unchanged": 0, "map_attached": 0}
    blocked, bindable = [], projects._bindable(c, ws, project_id)
    for p in prepared:
        _import_task(c, ws, project_id, body, p, profile, bindable, counts, blocked)
    pilot = None
    if "pilot_protocol" in body:
        from anvil.rlgym.projects.pilot_preparation import prepare

        pilot = prepare(c, ws, project_id, activation, prepared, body["pilot_protocol"])
    return projects.finish_export(
        c, ws, actor, project_id, body, counts, blocked, bindable, moved, pilot_preparation=pilot
    )


def _import_task(c, ws, project_id, body, p, profile, bindable, counts, blocked):
    existing = c.execute(
        "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND task_id=%s ORDER BY revision DESC",
        (ws, project_id, p["task_id"]),
    ).fetchall()
    same_rev = next((e for e in existing if e["revision"] == p["revision"]), None)
    if same_rev:
        require(
            same_rev["package_sha256"] == p["package_sha256"],
            "VALIDATION_FAILED",
            f"{p['task_id']} r{p['revision']} already exists with other content; a correction is a new revision",
        )
        require(
            task_keys.matches_diagnostic_references(
                c,
                ws,
                environment_version_id(p["pins"]),
                p["task_id"],
                p["revision"],
                p["diagnostic_references"],
            ),
            "VALIDATION_FAILED",
            "diagnostic references for this approved task revision cannot be changed",
        )
        counts["unchanged"] += 1
        return
    latest = existing[0] if existing else None
    require(
        not latest or p["revision"] > latest["revision"],
        "VALIDATION_FAILED",
        f"{p['task_id']} r{p['revision']} is older than imported r{latest['revision'] if latest else 0}",
    )
    actor_part, private, selector, keys, problems = _check(project_id, p, profile)
    if not problems.get("TASK_CASES_INVALID"):
        stored = task_keys.store(
            c, ws, p["task_id"], p["revision"], environment_version_id(p["pins"]), keys
        )
        if stored:
            problems["TASK_CASES_INVALID"] = stored
    for part, payload in (("actor", actor_part), ("private", private)):
        c.execute(
            """INSERT INTO projects.task_payloads(package_sha256,workspace_id,part,content,content_sha256) VALUES(%s,%s,%s,%s,%s)
               ON CONFLICT DO NOTHING""",
            (p["package_sha256"], ws, part, Jsonb(payload), sha(payload)),
        )
    state, reason = (
        ("ready", None)
        if bindable["ok"]
        else ("blocked", f"BINDING_UNRESOLVED: {bindable['reason']}")
    )
    if not bindable["ok"]:
        blocked.append(
            {"task_id": p["task_id"], "reason": "BINDING_UNRESOLVED", "alias": bindable["alias"]}
        )
    if problems:
        state = "blocked"
        reason = "; ".join(f"{code}: " + "; ".join(why[:5]) for code, why in problems.items())
        blocked += [{"task_id": p["task_id"], "reason": code} for code in problems]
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
            p["task_id"],
            p["revision"],
            template_v2.title_of(profile, p["task"]["body"]) or p["task_id"],
            f"authoring://content/task/{p['task_id']}/versions/{p['revision']}",
            p["package_sha256"],
            Jsonb(selector),
            f"rlgym-pkg://{p['package_sha256']}/actor",
            f"rlgym-pkg://{p['package_sha256']}/private",
            state,
            reason,
            latest["id"] if latest else None,
            None,
            None,
            None,
            None,
            None,
        ),
    )
    if latest:
        c.execute(
            "UPDATE projects.task_imports SET state='superseded', state_reason=%s WHERE id=%s",
            (f"superseded by r{p['revision']} in {body['export_id']}", latest["id"]),
        )
        emit(
            c,
            ws,
            "task.superseded",
            f"{project_id}:{p['task_id']}",
            {"project_id": project_id, "task_id": p["task_id"], "revision": latest["revision"]},
        )
        counts["superseding"] += 1
    else:
        counts["new"] += 1
