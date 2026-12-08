"""E-021 / contracts-e022 §1 (RL Gym review A1): template v2 as its activation carries it, and the join of a v2 task
with its template.

The activation document's `authoring_profile` is the template's praxis.template_profile.v2, the shape Studio and
Authoring agreed (draft 2 §1): {schemaVersion, profileId, version, titleField "<section>.<field>", sections[{key, title,
kind, level, help?, fields?[{key, type, label, help?, required?, visibility, role?, options?}], content? (template
level only)}], declaredScale {kind, criteria?, pointsEach?, total, passMark, criticalFailures[]}, graderKinds[],
outputContract?, handoffs?}. `refuse` [{operation_id, reason}] are the template's authority constraints, sent to the
engine at every reset. Both field names are the RL Gym's proposal to Studio (30 Nov); they live here, so an agreed rename
is one edit. An activation without them (every template v1, KYC) is read exactly as before.

The join (at import, so a task's agent part is final and its problems block it before any suite uses it): the
template gives every section's title, order and kind; the task fills its task-level sections with declared fields only.
Visibility is enforced, never filtered: a task field the template marks private, or doesn't declare, blocks the task.
The SOPs come from the task's pinned library revision: the primary SOP in full, each conditional SOP as its id, title
and "applies when" (the rule of the decision point that names it), as agreed with Authoring (30 Nov).
"""

import re

from anvil.rlgym.runs import sections as by_kind

PROFILE_FIELD = "authoring_profile"
REFUSE_FIELD = "refuse"
PROFILE_SCHEMA = "praxis.template_profile.v2"
LEVELS = ("template", "project", "task")
AGENT = "author_and_agent"
VISIBILITIES = (AGENT, "private_reference", "private_rubric")
# contracts-e022 draft 3 §1/§9: no `weighted` (points per criterion already weight; no grader returns a fraction).
SCALE_KINDS = ("all_or_zero", "anchored")
# Project-level kinds with a built-in Authoring screen, whose content reaches the agent by its own path (the bound
# profile, the library revision's documents and SOPs) or never (the environment binding, the rubric defaults). Every
# other project-level section's agent-visible values travel in the task body's `project_sections` (Authoring, 30 Nov).
BUILT_IN_PROJECT = ("inputs", "profile", "rules", "sop", "rubric", "regulations", "table")
# A2 §1: the profile's vocabulary of section kinds (absent: v1, as every template before A2).
KINDS_FIELD = "sectionKinds"
# A2 §1: the two kinds v2 adds are project-level built-ins, filled from the pinned library revision.
LIBRARY_KINDS = ("regulations", "table")
# A2 R6: a policy_citation item's sub-fields the agent sees by default; a template's `itemFields` may change any.
CITATION = "policy_citation"
CITATION_AGENT_DEFAULT = ("ruleId", "ruleVersion", "locator", "quote")
# A2 §UC1 form: a field the agent answers (its answer form), never content a task carries.
OUTPUT_ROLE = "output"
KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# A bound profile's parts every agent is shown, whatever the template declares (agreed with Authoring, 30 Nov): its name
# and its entity. Every other part follows the template's declared visibility.
PROFILE_ALWAYS = (("name", "Profile"), ("entity", "Entity"))
# The policy-library formats a v2 task's pinned revision may have (v1.2 adds `sops[]`, contracts-e022 §5).
LIBRARY_FORMATS = (
    "adi.utility.policy-library.v1.1",
    "adi.utility.policy-library.v1.2",
    # A2 §3: v1.3 adds optional regulations[], tables[] and rules[].versions[].implements_regulation.
    "adi.utility.policy-library.v1.3",
)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# --- the activation's parts ---------------------------------------------------------------------------------------


def profile_problems(profile):
    """Why an activation's authoring profile can't be used (empty when it can, or when there is none)."""
    if profile is None:
        return []
    if not isinstance(profile, dict):
        return [f"{PROFILE_FIELD} is not an object"]
    out = []
    if profile.get("schemaVersion") != PROFILE_SCHEMA:
        out.append(f"{PROFILE_FIELD}.schemaVersion must be {PROFILE_SCHEMA}")
    if not isinstance(profile.get("profileId"), str) or not profile["profileId"]:
        out.append(f"{PROFILE_FIELD}.profileId is required")
    secs = profile.get("sections")
    if not isinstance(secs, list) or not secs:
        return out + [f"{PROFILE_FIELD}.sections must list the template's sections"]
    vocabulary = profile.get(KINDS_FIELD) or "adi.section-kinds.v1"
    known = by_kind.SECTION_KINDS.get(vocabulary)
    if known is None:
        out.append(
            f"{PROFILE_FIELD}.{KINDS_FIELD} {vocabulary!r} is not one the RL Gym reads "
            f"({', '.join(sorted(by_kind.SECTION_KINDS))})"
        )
        known = (
            by_kind.KINDS
        )  # refused once, by its vocabulary; each section is then checked against every kind
    regulations = 0
    keys = []
    for s in secs:
        if not isinstance(s, dict):
            out.append("a section is not an object")
            continue
        k = s.get("key")
        if not isinstance(k, str) or not KEY.match(k):
            out.append(f"section key {k!r} is not lower_snake")
            continue
        keys.append(k)
        if not isinstance(s.get("title"), str) or not s["title"].strip():
            out.append(f"section {k} has no title")
        if s.get("kind") not in known:
            out.append(
                f"section {k} has unknown kind {s.get('kind')!r} ({vocabulary})"
                if s.get("kind") not in by_kind.KINDS
                else f"section {k} is a {s.get('kind')} section, which {vocabulary} doesn't have "
                f"(declare adi.section-kinds.v2)"
            )
        if s.get("level") not in LEVELS:
            out.append(
                f"section {k} has level {s.get('level')!r}; it must be one of {', '.join(LEVELS)}"
            )
        if s.get("content") is not None and s.get("level") != "template":
            out.append(f"section {k}: only a template-level section carries content")
        if s.get("kind") in LIBRARY_KINDS:
            # A2 §1: project-level built-ins whose content is the pinned library revision's, never the template's.
            if s.get("level") != "project":
                out.append(f"section {k}: a {s['kind']} section is project level")
            regulations += s["kind"] == "regulations"
            if s["kind"] == "table" and not _fields(s):
                out.append(f"section {k}: a table declares its columns as fields (at least one)")
        # A table's fields are its columns (the rows are the library revision's, served by the environment): they
        # carry no visibility of their own.
        out += _field_problems(k, s.get("fields"), columns=s.get("kind") == "table")
        if s.get("level") == "template" and _fields(s) and isinstance(s.get("content"), dict):
            undeclared = sorted(set(s["content"]) - {f.get("key") for f in _fields(s)})
            if undeclared:
                out.append(f"section {k}: content fields {', '.join(undeclared)} are not declared")
    dup = sorted({x for x in keys if keys.count(x) > 1})
    if dup:
        out.append("repeated section keys: " + ", ".join(dup))
    if regulations > 1:
        out.append("a template has at most one regulations section")
    title = profile.get("titleField")
    if title is not None:
        sk, _, fk = str(title).partition(".")
        sec = next((s for s in secs if isinstance(s, dict) and s.get("key") == sk), None)
        if not sec or sec.get("level") != "task" or fk not in {f.get("key") for f in _fields(sec)}:
            out.append(f"titleField {title!r} names no declared field of a task-level section")
    if profile.get("declaredScale") is None:
        out.append(f"{PROFILE_FIELD}.declaredScale is required")
    else:
        out += scale_problems(template_scale(profile))
    gk = profile.get("graderKinds")
    if gk is not None and (
        not isinstance(gk, list) or not all(isinstance(x, str) and x for x in gk)
    ):
        out.append("graderKinds must list grader kind names")
    if profile.get("outputContract") is not None and not isinstance(
        profile["outputContract"], dict
    ):
        out.append("outputContract must be a JSON Schema object")
    return out


def _fields(section):
    f = (section or {}).get("fields")
    return [x for x in f if isinstance(x, dict)] if isinstance(f, list) else []


def _field_problems(key, fields, columns=False):
    if fields is None:
        return []
    if not isinstance(fields, list):
        return [f"section {key}: fields must be a list"]
    out, names = [], []
    for f in fields:
        if not isinstance(f, dict) or not isinstance(f.get("key"), str) or not f["key"]:
            out.append(f"section {key}: a field has no key")
            continue
        names.append(f["key"])
        if not columns and f.get("visibility") not in VISIBILITIES:
            out.append(
                f"field {key}.{f['key']} has visibility {f.get('visibility')!r}; one of {', '.join(VISIBILITIES)}"
            )
    dup = sorted({x for x in names if names.count(x) > 1})
    if dup:
        out.append(f"section {key}: repeated fields {', '.join(dup)}")
    return out


def refuse_problems(refuse):
    """Why an activation's `refuse` list can't be sent (empty when it can, or when there is none)."""
    if refuse is None:
        return []
    if not isinstance(refuse, list):
        return [f"{REFUSE_FIELD} must be a list of {{operation_id, reason}}"]
    out = []
    for r in refuse:
        if (
            not isinstance(r, dict)
            or not isinstance(r.get("operation_id"), str)
            or not r["operation_id"]
        ):
            out.append(f"{REFUSE_FIELD}: an entry has no operation_id")
        elif not isinstance(r.get("reason"), str) or not r["reason"].strip():
            out.append(f"{REFUSE_FIELD} {r['operation_id']}: a reason is required")
    return out


# --- the declared scale ---------------------------------------------------------------------------------------------
# The template states it in camelCase (praxis.template_profile.v2), a task's rubric in snake_case (Authoring's export).
# Each is read by its own mapper into one comparable form; neither accepts the other's spelling.


def _critical(items, numbered=False):
    """[{id, text}]. `numbered` (the template's camelCase list, contracts-e022 draft 3 §1): a plain string is numbered by
    its place, CF1, CF2…"""
    out = []
    for i, x in enumerate(items or [], 1):
        if isinstance(x, dict):
            out.append({"id": x.get("id"), "text": x.get("text")})
        elif numbered and isinstance(x, str):
            out.append({"id": f"CF{i}", "text": x})
    return out


def _scale(kind, criteria, points_each, total, pass_mark, critical, numbered=False):
    out = {
        "kind": kind,
        "total": total,
        "pass_mark": pass_mark,
        "critical_failures": _critical(critical, numbered),
    }
    if criteria is not None:
        out["criteria"] = criteria
    if points_each is not None:
        out["points_each"] = points_each
    return out


def template_scale(profile):
    s = (profile or {}).get("declaredScale") or {}
    return _scale(
        s.get("kind"),
        s.get("criteria"),
        s.get("pointsEach"),
        s.get("total"),
        s.get("passMark"),
        s.get("criticalFailures"),
        numbered=True,
    )


def rubric_scale(rubric):
    s = (rubric or {}).get("declared_scale")
    if not isinstance(s, dict):
        return None
    return _scale(
        s.get("kind"),
        s.get("criteria"),
        s.get("points_each"),
        s.get("total"),
        s.get("pass_mark"),
        s.get("critical_failures"),
    )


def scale_problems(scale):
    out = []
    if scale.get("kind") not in SCALE_KINDS:
        out.append(
            f"declared scale kind {scale.get('kind')!r} is not one of {', '.join(SCALE_KINDS)}"
        )
    total, mark = scale.get("total"), scale.get("pass_mark")
    if not _num(total) or total <= 0:
        out.append("the declared scale's total must be a positive number of points")
    if not _num(mark) or mark <= 0 or (_num(total) and mark > total):
        out.append(
            "the declared scale's pass mark must be in points, above 0 and at most the total"
        )
    n, each = scale.get("criteria"), scale.get("points_each")
    if n is not None and (not isinstance(n, int) or isinstance(n, bool) or n < 1):
        out.append("the declared scale's criteria must be a positive count")
    if each is not None and (not _num(each) or each <= 0):
        out.append("the declared scale's points each must be positive")
    if isinstance(n, int) and _num(each) and _num(total) and n * each != total:
        out.append(
            f"the declared scale says {n} × {each:g} points, which isn't its total {total:g}"
        )
    ids = [c["id"] for c in scale.get("critical_failures") or []]
    if any(not isinstance(i, str) or not i for i in ids):
        out.append("every declared critical failure needs an id")
    dup = sorted({i for i in ids if isinstance(i, str) and ids.count(i) > 1})
    if dup:
        out.append("repeated declared critical failures: " + ", ".join(dup))
    return out


def rubric_within_scale(rubric, profile):
    """Why a task's rubric leaves its template's declared scale (empty when it keeps it): the rubric states the same
    scale, and its criteria, points, pass mark and critical failures fit it."""
    want = template_scale(profile)
    got = rubric_scale(rubric)
    if got is None:
        return ["the rubric states no declared_scale"]
    if got != want:
        return ["the rubric's declared_scale differs from its template's"]
    out = []
    crit = [c for c in rubric.get("criteria") or [] if isinstance(c, dict)]
    if want["kind"] in ("all_or_zero", "anchored"):
        other = sorted({str(c.get("award")) for c in crit if c.get("award") != want["kind"]})
        if other:
            out.append(
                f"the template's scale is {want['kind']}; the rubric also awards {', '.join(other)}"
            )
    if want.get("criteria") is not None and len(crit) != want["criteria"]:
        out.append(
            f"the template's scale has {want['criteria']} criteria; the rubric has {len(crit)}"
        )
    if want.get("points_each") is not None:
        off = [c.get("criterion_id") for c in crit if c.get("points") != want["points_each"]]
        if off:
            out.append(
                f"the template gives each criterion {want['points_each']:g} points; not so: {', '.join(map(str, off))}"
            )
    points = sum(c.get("points") for c in crit if _num(c.get("points")))
    if points != want["total"]:
        out.append(
            f"the rubric's points add up to {points:g}, not the template's total {want['total']:g}"
        )
    if rubric.get("pass_mark") != want["pass_mark"]:
        out.append(
            f"the rubric passes at {rubric.get('pass_mark')}, not the template's {want['pass_mark']:g}"
        )
    have = {c.get("id") for c in rubric.get("critical_failures") or [] if isinstance(c, dict)}
    missing = [c["id"] for c in want["critical_failures"] if c["id"] not in have]
    if missing:
        out.append("the rubric leaves out the template's critical failures " + ", ".join(missing))
    return out


# A1 §1: a check is exactly {kind, params, summary}. The summary (1–300 characters, Studio's plain words, shown verbatim
# to the SME and PM) is required but never graded or compared: what is graded is {kind, params}.
CHECK_KEYS = {"kind", "params", "summary"}
SUMMARY_MAX = 300


def template_checks(profile):
    """{control id: check} for the template's critical failures that carry a check (contracts-e022 addendum A1)."""
    s = (profile or {}).get("declaredScale") or {}
    out = {}
    for i, x in enumerate(s.get("criticalFailures") or [], 1):
        if isinstance(x, dict) and x.get("check") is not None:
            out[x.get("id") or f"CF{i}"] = x["check"]
    return out


def check_criterion(control_id, check):
    """A1 §3: a control's configuration criterion, <kind>-<control id in lower case> (e.g. trace-cf1). D-220: a
    criterion's check names its configuration the same way (field_match-c1)."""
    return f"{check.get('kind')}-{str(control_id).lower()}"


def template_criterion_checks(profile):
    """D-220 (owner, 2 Dec): {criterion id: check} for the criteria the template gives a check of their own,
    `declaredScale.criterionChecks` [{id, check {kind, params, summary}}]. Like a control's (A1), the check is graded
    only by a configuration of its kind and criterion (<kind>-<id lower>) whose params are the check's (JCS)."""
    s = (profile or {}).get("declaredScale") or {}
    entries = s.get("criterionChecks") if isinstance(s, dict) else None
    out = {}
    for x in entries if isinstance(entries, list) else []:
        if (
            isinstance(x, dict)
            and isinstance(x.get("id"), str)
            and x["id"]
            and x.get("check") is not None
        ):
            out[x["id"]] = x["check"]
    return out


def criterion_check_problems(profile):
    """Why the template's criterion checks can't be run (D-220, checked at activation): criterionChecks is a list of
    exactly {id, check}, each id once and none a critical failure's; each check is exactly {kind, params, summary} like
    A1's, its kind an in-process kind the template allows, its params with no mode (modes are the controls' checks)
    and valid for the kind, at most 8 KB as JCS."""
    from anvil.rlgym.runs import content
    from anvil.rlgym.scoring import kinds

    s = (profile or {}).get("declaredScale") or {}
    out = []
    if isinstance(s, dict) and "criterion_checks" in s:
        # Refused, never ignored: a check the RL Gym didn't read would leave its criterion ungraded by it.
        out.append(
            "declaredScale.criterion_checks: the template profile states criterion checks as criterionChecks "
            "(camelCase); criterion_checks is the task rubric's spelling"
        )
    if not isinstance(s, dict) or "criterionChecks" not in s:
        return out
    entries = s.get("criterionChecks")
    if not isinstance(entries, list):
        return out + ["declaredScale.criterionChecks is a list of {id, check}"]
    allowed = grader_kinds(profile)
    controls = set(template_checks(profile)) | {
        c["id"] for c in template_scale(profile)["critical_failures"]
    }
    seen = set()
    for i, x in enumerate(entries):
        if not isinstance(x, dict) or set(x) != {"id", "check"}:
            out.append(f"criterionChecks[{i}] is exactly {{id, check}}")
            continue
        cid, check = x.get("id"), x.get("check")
        if not isinstance(cid, str) or not cid:
            out.append(f"criterionChecks[{i}] needs a criterion id")
            continue
        if cid in seen:
            out.append(f"criterion {cid}: its check is declared twice")
        seen.add(cid)
        if cid in controls:
            out.append(
                f"criterion {cid}: {cid} is a critical failure; its check goes on the critical failure"
            )
        if not isinstance(check, dict) or set(check) != CHECK_KEYS:
            out.append(
                f"criterion {cid}: its check is {{kind, params, summary}}, with no other keys"
            )
            continue
        summary = check.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > SUMMARY_MAX:
            out.append(
                f"criterion {cid}: its check's summary is 1–{SUMMARY_MAX} characters of plain words"
            )
        kind, params = check.get("kind"), check.get("params")
        if kind not in kinds.V2_IN_PROCESS:
            out.append(
                f"criterion {cid}: its check's kind {kind!r} is not one the RL Gym grades in process "
                f"({', '.join(kinds.V2_IN_PROCESS)})"
            )
            continue
        if allowed is not None and kind not in allowed:
            out.append(
                f"criterion {cid}: its check's kind {kind!r} is not one of the template's grader kinds"
            )
        if not isinstance(params, dict) or kinds.has_mode(params):
            out.append(
                f"criterion {cid}: its check's params are an object with no mode (modes are the critical "
                "failures' checks)"
            )
            continue
        out += [f"criterion {cid}: {p}" for p in kinds.problems({"kind": kind, "config": params})]
        try:
            size = len(content.canonical(params).encode("utf-8"))
        except content.CanonicalError as exc:
            out.append(f"criterion {cid}: its check's params can't be canonicalized ({exc})")
            continue
        if size > kinds.CHECK_PARAMS_MAX_BYTES:
            out.append(
                f"criterion {cid}: its check's params are {size} bytes; at most "
                f"{kinds.CHECK_PARAMS_MAX_BYTES} (JCS)"
            )
    return out


def check_problems(profile, refuse):
    """Why the template's control checks can't be run (A1, checked at activation): each check is exactly {kind, params,
    summary}, the summary 1–300 characters; its kind is one of the template's grader kinds; its params carry a known
    mode and are valid for it; at most 8 KB as JCS; operations_from "refuse" needs the template's refused operations."""
    from anvil.rlgym.runs import content
    from anvil.rlgym.scoring import kinds

    allowed = grader_kinds(profile)
    out = []
    for cid, check in template_checks(profile).items():
        if not isinstance(check, dict) or set(check) != CHECK_KEYS:
            out.append(
                f"critical failure {cid}: its check is {{kind, params, summary}}, with no other keys"
            )
            continue
        summary = check.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > SUMMARY_MAX:
            out.append(
                f"critical failure {cid}: its check's summary is 1–{SUMMARY_MAX} characters of plain words"
            )
        kind, params = check.get("kind"), check.get("params")
        if allowed is not None and kind not in allowed:
            out.append(
                f"critical failure {cid}: its check's kind {kind!r} is not one of the template's grader kinds"
            )
        if not kinds.has_mode(params):
            out.append(
                f"critical failure {cid}: its check's params name no mode (A1: must_not_attempt, requires_before, "
                "must_not)"
            )
            continue
        out += [f"critical failure {cid}: {p}" for p in kinds.mode_problems(kind, params)]
        try:
            size = len(content.canonical(params).encode("utf-8"))
        except content.CanonicalError as exc:
            out.append(f"critical failure {cid}: its check's params can't be canonicalized ({exc})")
            continue
        if size > kinds.CHECK_PARAMS_MAX_BYTES:
            out.append(
                f"critical failure {cid}: its check's params are {size} bytes; at most "
                f"{kinds.CHECK_PARAMS_MAX_BYTES} (JCS)"
            )
        if params.get("operations_from") == "refuse" and not [
            r for r in refuse or [] if isinstance(r, dict) and r.get("operation_id")
        ]:
            out.append(
                f"critical failure {cid}: its check reads the template's refused operations, and the template "
                "refuses none"
            )
    return out


def rubric_check_problems(rubric, profile):
    """Why a task's rubric doesn't carry its template's control checks (A1 §4): each template control with a check has a
    rubric critical_failures entry carrying the same check (JCS-identical {kind, params}) and grader {kind, criterion}
    with the check's kind and <kind>-<control id lower>; no other entry carries a check (Authoring copies checks from
    the template, never writes one). The rubric's declared scale carries them too: any check there is its template's.
    The summary is never compared (A1 S6: what is graded is {kind, params})."""
    from anvil.rlgym.scoring import kinds

    entries = {
        c.get("id"): c for c in (rubric or {}).get("critical_failures") or [] if isinstance(c, dict)
    }
    declared = template_checks(profile)

    def same(mine, theirs):
        return (
            isinstance(mine, dict)
            and mine.get("kind") == theirs.get("kind")
            and kinds.params_sha256(mine.get("params")) == kinds.params_sha256(theirs.get("params"))
        )

    out = [
        f"critical failure {cid}: the rubric carries a check its template doesn't declare"
        for cid, c in entries.items()
        if c.get("check") is not None and cid not in declared
    ]
    scale = (rubric or {}).get("declared_scale")
    for c in (scale.get("critical_failures") or []) if isinstance(scale, dict) else []:
        if isinstance(c, dict) and c.get("check") is not None:
            theirs = declared.get(c.get("id"))
            if theirs is None:
                out.append(
                    f"declared scale {c.get('id')}: carries a check its template doesn't declare"
                )
            elif not same(c["check"], theirs):
                out.append(
                    f"declared scale {c.get('id')}: its check isn't its template's as written"
                )
    for cid, check in declared.items():
        got = entries.get(cid)
        if got is None:
            continue  # leaving a template control out is rubric_within_scale's
        if not same(got.get("check"), check):
            out.append(
                f"critical failure {cid}: the rubric doesn't carry its template's check as written"
            )
            continue
        grader = got.get("grader") or {}
        if grader.get("kind") != check.get("kind") or grader.get("criterion") != check_criterion(
            cid, check
        ):
            out.append(
                f"critical failure {cid}: its grader must be {{kind: {check.get('kind')}, criterion: "
                f"{check_criterion(cid, check)}}}"
            )
    return out + rubric_criterion_check_problems(rubric, profile)


def rubric_criterion_checks(rubric):
    """The copies of criterion checks a task's rubric carries (D-220), {criterion id: [check, …]}: on the criterion
    itself (`check`) or in its declared scale (`criterion_checks` [{id, check}]). Authoring needn't copy them; the
    template's are what is graded. Only an object is a copy (as for a control's check, A1)."""
    out = {}
    for c in (rubric or {}).get("criteria") or []:
        if isinstance(c, dict) and isinstance(c.get("check"), dict):
            out.setdefault(c.get("criterion_id"), []).append(c["check"])
    scale = (rubric or {}).get("declared_scale")
    listed = scale.get("criterion_checks") if isinstance(scale, dict) else None
    for c in listed if isinstance(listed, list) else []:
        if isinstance(c, dict) and isinstance(c.get("check"), dict):
            out.setdefault(c.get("id"), []).append(c["check"])
    return out


def same_check(mine, theirs):
    """A1 S6: two checks are the same when their {kind, params} are (params by JCS hash); the summary isn't compared."""
    from anvil.rlgym.scoring import kinds

    return (
        isinstance(mine, dict)
        and isinstance(theirs, dict)
        and mine.get("kind") == theirs.get("kind")
        and kinds.params_sha256(mine.get("params")) == kinds.params_sha256(theirs.get("params"))
    )


def rubric_criterion_check_problems(rubric, profile):
    """Why a task's rubric doesn't follow its template's criterion checks (D-220): each criterion the template checks
    is in the rubric, with grader {kind, criterion: <kind>-<id lower>} (field_match-c1); a copy of a check in the rubric
    is its template's as written; a criterion the template doesn't check carries none."""
    declared = template_criterion_checks(profile)
    criteria = {
        c.get("criterion_id"): c
        for c in (rubric or {}).get("criteria") or []
        if isinstance(c, dict)
    }
    out = []
    for cid, copies in sorted(rubric_criterion_checks(rubric).items(), key=lambda kv: str(kv[0])):
        theirs = declared.get(cid)
        if theirs is None:
            out.append(f"criterion {cid}: the rubric carries a check its template doesn't declare")
        elif not all(same_check(m, theirs) for m in copies):
            out.append(
                f"criterion {cid}: the rubric's copy of its check isn't its template's as written"
            )
    for cid, check in sorted(declared.items()):
        got = criteria.get(cid)
        if got is None:
            out.append(
                f"criterion {cid}: the template checks it, and the rubric has no criterion {cid}"
            )
            continue
        grader = got.get("grader") or {}
        if grader.get("kind") != check.get("kind") or grader.get("criterion") != check_criterion(
            cid, check
        ):
            out.append(
                f"criterion {cid}: its grader must be {{kind: {check.get('kind')}, criterion: "
                f"{check_criterion(cid, check)}}}"
            )
    return out


def grader_kinds(profile):
    """The grader kinds the template allows a criterion to name, or None when it doesn't restrict them."""
    gk = (profile or {}).get("graderKinds")
    return set(gk) if isinstance(gk, list) else None


def output_fields(profile):
    """The output contract's field names (its properties), or None when it states none."""
    contract = (profile or {}).get("outputContract")
    props = contract.get("properties") if isinstance(contract, dict) else None
    return set(props) if isinstance(props, dict) else None


def decision_values(profile):
    """The output contract's allowed `decision` values (contracts-e022 §8), or None when it states none."""
    prop = (((profile or {}).get("outputContract") or {}).get("properties") or {}).get(
        "decision"
    ) or {}
    enum = prop.get("enum") if isinstance(prop, dict) else None
    return list(enum) if isinstance(enum, list) else None


def title_of(profile, task_body):
    """The task's title from the template's titleField ("<section>.<field>"), or None."""
    sk, _, fk = str((profile or {}).get("titleField") or "").partition(".")
    v = (((task_body or {}).get("sections") or {}).get(sk) or {}).get(fk) if sk and fk else None
    return v.strip() if isinstance(v, str) and v.strip() else None


# --- the join -------------------------------------------------------------------------------------------------------


def _ordered(section, values, visible_only=True):
    """[{label, value}] for a section's declared fields that have a value, in the template's order."""
    out = []
    for f in _fields(section):
        if visible_only and f.get("visibility") != AGENT:
            continue
        v = values.get(f["key"]) if isinstance(values, dict) else None
        if v not in (None, "", [], {}):
            out.append(
                {
                    "label": f.get("label") or f["key"],
                    "value": v,
                    # A2 R6: the renderer writes each cited rule as a line.
                    **({"type": CITATION} if f.get("type") == CITATION else {}),
                }
            )
    return out


def _task_field_problems(section, values, library=None):
    """A task's own section content: only fields the template declares, each agent-visible. Never a value for a field
    the agent answers (A2 R7: role output). A cited rule (policy_citation) carries only the sub-fields the agent may see
    and names a rule version of the pinned library revision (A2 R6)."""
    key = section["key"]
    if not isinstance(values, dict):
        return [f"section {key} is not an object of fields"]
    declared = {f["key"]: f for f in _fields(section)}
    out = []
    for name in values:
        f = declared.get(name)
        if f is None:
            out.append(f"field {key}.{name} is not declared by the template")
        elif f.get("visibility") != AGENT:
            out.append(
                f"field {key}.{name} is {f.get('visibility')} in the template; it can't be in the agent's part"
            )
        elif f.get("role") == OUTPUT_ROLE and values[name] not in (None, "", [], {}):
            # Its value would be an answer shown to the agent (say an SME's expected one): blocked, never shown.
            out.append(
                f"field {key}.{name} is an answer-form field (role output); a task never carries its value"
            )
        elif f.get("type") == CITATION:
            out += _citation_problems(f"{key}.{name}", f, values[name], library)
    return out


def _citation_agent_fields(field):
    """The sub-fields of a cited rule the agent may see: the defaults, changed by the field's declared itemFields."""
    shown = set(CITATION_AGENT_DEFAULT)
    for item in field.get("itemFields") or [] if isinstance(field.get("itemFields"), list) else []:
        if isinstance(item, dict) and item.get("key"):
            (shown.add if item.get("visibility") == AGENT else shown.discard)(item["key"])
    return shown


def _citation_problems(where, field, items, library):
    """A2 R6: each cited rule carries only sub-fields the agent may see (else the task is blocked: never shown, never
    dropped in silence) and names a rule version in the pinned library revision. The revision's hash fixes each
    version's text, so the text hash isn't re-checked here (Authoring checks it at approval)."""
    if items in (None, "", []):
        return []
    if not isinstance(items, list):
        return [f"field {where} is a {CITATION} field; its value is a list of cited rules"]
    shown = _citation_agent_fields(field)
    versions = {
        (str(r.get("rule_id")), str(v.get("version")))
        for r in (library or {}).get("rules") or []
        if isinstance(r, dict)
        for v in r.get("versions") or []
        if isinstance(v, dict)
    }
    out = []
    for i, c in enumerate(items, 1):
        if (
            not isinstance(c, dict)
            or c.get("ruleId") in (None, "")
            or c.get("ruleVersion") in (None, "")
        ):
            out.append(f"field {where}: cited rule {i} names no ruleId and ruleVersion")
            continue
        hidden = sorted(set(c) - shown)
        if hidden:
            out.append(
                f"field {where}: cited rule {i} carries {', '.join(hidden)}, which the agent may not see"
            )
        if (str(c["ruleId"]), str(c["ruleVersion"])) not in versions:
            out.append(
                f"field {where}: rule {c['ruleId']} v{c['ruleVersion']} is not in the pinned library revision"
            )
    return out


def _when(point, rules):
    rid = point.get("rule_id")
    rule = rules.get(rid) if rid else None
    head = (
        f"rule {rid}" + (f" ({rule['title']})" if rule and rule.get("title") else "")
        if rid
        else "its decision point"
    )
    step = point.get("step")
    return head + (f" applies at step {step}" if step not in (None, "") else " applies")


def _sops(task, library):
    """The SOP section's content and its problems: the primary SOP in full, each conditional SOP with when it applies."""
    sops = {s.get("sop_id"): s for s in (library or {}).get("sops") or [] if isinstance(s, dict)}
    rules = {r.get("rule_id"): r for r in (library or {}).get("rules") or [] if isinstance(r, dict)}
    points = [p for p in task.get("decision_points") or [] if isinstance(p, dict)]
    out, problems = [], []
    primary = task.get("primary_sop")
    if primary:
        s = sops.get(primary)
        if s is None:
            problems.append(f"primary SOP {primary} is not in the pinned library revision")
        else:
            out.append(
                {
                    "sop_id": primary,
                    "version": s.get("version"),
                    "title": s.get("title"),
                    "role": "primary",
                    "text": s.get("text"),
                }
            )
    for sid in task.get("conditional_sops") or []:
        s = sops.get(sid)
        if s is None:
            problems.append(f"conditional SOP {sid} is not in the pinned library revision")
            continue
        named = [p for p in points if p.get("sop_id") == sid]
        if not named:
            problems.append(
                f"conditional SOP {sid} has no decision point that says when it applies"
            )
            continue
        out.append(
            {
                "sop_id": sid,
                "version": s.get("version"),
                "title": s.get("title"),
                "role": "conditional",
                "when": "; ".join(_when(p, rules) for p in named),
            }
        )
    return out, problems


def _decision_points(task, library):
    rules = {r.get("rule_id") for r in (library or {}).get("rules") or [] if isinstance(r, dict)}
    conditional = set(task.get("conditional_sops") or [])
    out, problems = [], []
    for p in task.get("decision_points") or []:
        if not isinstance(p, dict) or p.get("step") in (None, ""):
            problems.append("a decision point has no step")
            continue
        if p.get("rule_id") and p["rule_id"] not in rules:
            problems.append(
                f"decision point at step {p['step']} names rule {p['rule_id']}, not in the pinned library revision"
            )
        if p.get("sop_id") and p["sop_id"] not in conditional:
            problems.append(
                f"decision point at step {p['step']} names SOP {p['sop_id']}, which the task doesn't list as conditional"
            )
        rec = p.get("record")
        if rec is not None and not (isinstance(rec, list) and all(isinstance(x, str) for x in rec)):
            problems.append(f"decision point at step {p['step']}: record must list what to record")
        out.append(
            {
                k: p[k]
                for k in ("step", "rule_id", "sop_id", "record")
                if p.get(k) not in (None, "", [])
            }
        )
    return out, problems


def _project_sections(by_key, given):
    """Authoring's `project_sections` [{key, title, kind, version, values}] (agreed 30 Nov): the agent-visible values of
    the project's own sections, as confirmed at approval. → ({key: values}, problems). Each must be a project-level
    section of the template without a built-in screen, under its title and kind, holding only fields the template
    declares agent-visible."""
    if given is None:
        return {}, []
    if not isinstance(given, list):
        return {}, ["project_sections must be a list"]
    out, problems = {}, []
    for ps in given:
        key = ps.get("key") if isinstance(ps, dict) else None
        s = by_key.get(key)
        if s is None or s.get("level") != "project" or s.get("kind") in BUILT_IN_PROJECT:
            problems.append(
                f"project section {key!r} is not a project-level section of the template that carries "
                "values"
            )
            continue
        if ps.get("title") not in (None, s.get("title")) or ps.get("kind") not in (
            None,
            s.get("kind"),
        ):
            problems.append(f"project section {key}: its title or kind differs from the template's")
        if key in out:
            problems.append(f"project section {key} appears twice")
        values = ps.get("values")
        problems += _task_field_problems(s, values)
        out[key] = values if isinstance(values, dict) else {}
    return out, problems


def join(profile, task_body, library=None, bound_profile=None):
    """(sections, problems): the agent's part of a v2 task, as listed sections in the template's order ({key, title,
    kind, fields?: [{label, value}], content?}); every agent-visible thing the template, the task, its library revision
    and its bound profile give, and nothing private. `problems` name each section, field, SOP or decision point the
    template or the library doesn't declare (the task is then blocked)."""
    task = task_body if isinstance(task_body, dict) else {}
    secs = [s for s in (profile or {}).get("sections") or [] if isinstance(s, dict)]
    by_key = {s["key"]: s for s in secs if s.get("key")}
    given = task.get("sections") if isinstance(task.get("sections"), dict) else {}
    problems = []
    for key, values in given.items():
        s = by_key.get(key)
        if s is None or s.get("level") != "task":
            problems.append(f"section {key} is not a task-level section of the template")
            continue
        if s.get("kind") in by_kind.PRIVATE_KINDS:
            problems.append(
                f"section {key} is a {s['kind']} section; it can't be in the agent's part"
            )
            continue
        problems += _task_field_problems(s, values, library)
    project_values, project_problems = _project_sections(by_key, task.get("project_sections"))
    problems += project_problems
    sops, sop_problems = _sops(task, library)
    points, point_problems = _decision_points(task, library)
    problems += sop_problems + point_problems
    kinds_present = {s.get("kind") for s in secs}
    if (task.get("primary_sop") or task.get("conditional_sops")) and "sop" not in kinds_present:
        problems.append("the task names SOPs, but the template has no sop section")
    if points and "procedure" not in kinds_present:
        problems.append("the task has decision points, but the template has no procedure section")
    out = []
    placed_sops = placed_points = False
    for s in secs:
        kind, level = s.get("kind"), s.get("level")
        if kind in by_kind.PRIVATE_KINDS:
            continue  # cases and rubric never reach the agent
        entry = {"key": s["key"], "title": s.get("title"), "kind": kind}
        if level == "template":
            c = s.get("content")
            if c is None:
                continue
            if _fields(s) and isinstance(c, dict):
                entry["fields"] = _ordered(s, c)
            else:
                entry["content"] = c
        elif level == "project":
            if kind == "inputs":
                continue  # the environment and data binding: the RL Gym's, never the agent's text
            if kind == "profile":
                # Agreed with Authoring (its View as agent, 30 Nov): the profile's name and entity, then only the fields
                # the template declares agent-visible (none when it declares none). The full body goes to the engine.
                body = (bound_profile or {}).get("body") or {}
                shown = [
                    {"label": label, "value": body[k]}
                    for k, label in PROFILE_ALWAYS
                    if body.get(k) not in (None, "")
                    and k not in {f.get("key") for f in _fields(s) if f.get("visibility") == AGENT}
                ]
                entry["fields"] = shown + _ordered(s, body)
            elif kind == "rules":
                docs = [d for d in (library or {}).get("documents") or [] if isinstance(d, dict)]
                if docs:
                    entry["content"] = {
                        "documents": [
                            {k: d.get(k) for k in ("title", "document_id", "document_version")}
                            for d in docs
                        ]
                    }
            elif kind == "regulations":
                # A2 R1/R5 (a): listed from the pinned revision; the environment serves each one's text.
                regs = [r for r in (library or {}).get("regulations") or [] if isinstance(r, dict)]
                if not regs:
                    problems.append(
                        f"the template's regulations section {s['key']} has no regulations in the pinned "
                        "library revision"
                    )
                else:
                    entry["content"] = {
                        "regulations": [
                            {
                                k: r.get(k)
                                for k in ("regulation_id", "title", "jurisdiction", "version")
                            }
                            for r in regs
                        ]
                    }
            elif kind == "table":
                # A2 R1/R5 (a): named from the pinned revision; the environment serves its rows.
                t = next(
                    (
                        t
                        for t in (library or {}).get("tables") or []
                        if isinstance(t, dict) and t.get("table_key") == s["key"]
                    ),
                    None,
                )
                if t is None:
                    problems.append(
                        f"the template's table {s['key']} is not in the pinned library revision"
                    )
                else:
                    entry["content"] = {
                        "table": {k: t.get(k) for k in ("table_key", "title", "version")}
                    }
            elif kind not in BUILT_IN_PROJECT:
                if s["key"] in project_values:
                    entry["fields"] = _ordered(s, project_values[s["key"]])
                elif any(f.get("visibility") == AGENT for f in _fields(s)):
                    # Never dropped in silence: the agent would miss what the template says it sees.
                    problems.append(
                        f"the template's project section {s['key']} ({kind}) has agent-visible fields, but "
                        "the task carries no content for it (project_sections)"
                    )
        elif level == "task":
            values = given.get(s["key"]) if isinstance(given.get(s["key"]), dict) else {}
            entry["fields"] = _ordered(s, values)
        if kind == "sop" and sops and not placed_sops:
            entry["content"] = {"sops": sops}
            placed_sops = True
        if kind == "procedure" and points and not placed_points:
            entry["content"] = {**(entry.get("content") or {}), "decision_points": points}
            placed_points = True
        if entry.get("fields") or entry.get("content"):
            if not entry.get("fields"):
                entry.pop("fields", None)
            out.append(entry)
    return out, problems
