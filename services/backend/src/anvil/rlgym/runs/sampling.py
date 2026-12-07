"""Case selection and episode expansion (SPEC 07.5 data plan, 07.5b; ARCHITECTURE 9.6).

A run never creates data: it selects cases from the bound environment version's case list (actor-visible dimensions
only) with the suite's data plan and sampling seed, so the same plan on the same catalog always picks the same cases.
Episodes = (cases + approved safety prompts) × models × attempts. Each case is matched to a ready task of its case
class; a safety prompt is played on one of the selected cases.

D-059: the plan's `untagged_cases` option (off by default) lets an edge-focused task also take the untagged cases of
its application type (clean or problem), never another task's tags. Each untagged case then needs a reference answer
from Studio's scorer (`select_checked`); one without is excluded and counted, never guessed.

E-020 / E-022: a task that brings its own cases (Authoring's task_cases) runs exactly those, as (task, case) pairs: a
selected case carries its task (`own_task`), so two tasks of one suite (or of two projects on one template) may list
the same case id, each graded with its own key and reset with its own content.
"""

import hashlib

from anvil.rlgym.common import GymError, require


def _key(seed, *parts):
    return hashlib.sha256(":".join([str(seed), *map(str, parts)]).encode()).hexdigest()


def task_case_ids(task):
    """E-020 / E-022: the case IDs a task brings itself (Authoring's task_cases, copied to the selector at import).
    Empty for KYC tasks, which take catalog cases by application type."""
    ids = ((task or {}).get("case_selector") or {}).get("case_ids")
    return [i for i in ids if isinstance(i, str) and i] if isinstance(ids, list) else []


# E-023 (owner, 2 Dec 2026: "a task is the job and the cases are the queue"): a suite's data plan may run only some of
# its tasks' own cases, for a pilot. The selection is `own_cases`, one of:
# - {"per_variant": n}: the first n cases of each variation, in Authoring's order, so each variation's document case
#   comes first;
# - {"case_ids": [...]}: the listed task case ids, ignoring case.
# - {"ordered_case_ids": [...]}: an exact sequence of canonical cases for one imported task.
# Without it (null; every plan saved before) a task runs every case it brings.
OWN_PER_VARIANT_MAX = 1000
OWN_CASE_IDS_MAX = 2000


def own_selection(plan):
    """The plan's own-case selection, or None for every case."""
    sel = (plan or {}).get("own_cases")
    return sel if isinstance(sel, dict) and sel else None


def own_selection_shape_problem(sel):
    """Why an own-case selection isn't one the RL Gym reads (None when it is, or when it's absent)."""
    if sel is None:
        return None
    if isinstance(sel, dict) and "ordered_case_ids" in sel and len(sel) != 1:
        return "Ordered case ids cannot be combined with another own-case selection"
    if (
        not isinstance(sel, dict)
        or len(sel) != 1
        or not ({"per_variant", "case_ids", "ordered_case_ids"} & set(sel))
    ):
        return 'Own cases is every case (null), {"per_variant": n} or {"case_ids": [...]}'
    if "per_variant" in sel:
        n = sel["per_variant"]
        if not (isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= OWN_PER_VARIANT_MAX):
            return f"Cases per variation is a whole number from 1 to {OWN_PER_VARIANT_MAX}"
        return None
    ids = sel.get("ordered_case_ids", sel.get("case_ids"))
    if not (
        isinstance(ids, list)
        and 1 <= len(ids) <= OWN_CASE_IDS_MAX
        and all(isinstance(i, str) and i.strip() for i in ids)
    ):
        return f"Case ids are a list of 1 to {OWN_CASE_IDS_MAX} task case ids"
    if len({i.strip().lower() for i in ids}) != len(ids):
        return "Each case id is listed once (ignoring case)"
    return None


def ordered_case_ids(plan, tasks):
    """Return canonical IDs in the requested order, or None for a native-order plan."""
    selection = own_selection(plan)
    if not selection or "ordered_case_ids" not in selection:
        return None
    problem = own_selection_shape_problem(selection)
    require(not problem, "VALIDATION_FAILED", problem, field="own_cases")
    require(
        len(tasks or []) == 1 and task_case_ids(tasks[0]),
        "VALIDATION_FAILED",
        "Ordered case ids require exactly one imported task that brings its own cases",
        field="own_cases",
    )
    require(
        not plan.get("untagged_cases"),
        "VALIDATION_FAILED",
        "Ordered case ids cannot be combined with untagged catalog sampling",
        field="own_cases",
    )
    by_id = {}
    for case_id in task_case_ids(tasks[0]):
        by_id.setdefault(case_id.lower(), []).append(case_id)
    ordered = []
    for raw_id in selection["ordered_case_ids"]:
        matches = by_id.get(raw_id.strip().lower(), [])
        require(
            matches,
            "VALIDATION_FAILED",
            f"The imported task does not bring case {raw_id.strip()}",
            field="own_cases",
        )
        require(
            len(matches) == 1,
            "VALIDATION_FAILED",
            f"Case id {raw_id.strip()} is ambiguous in the import",
            field="own_cases",
        )
        ordered.append(matches[0])
    return ordered


def case_variants(task):
    """{case id: variation} of a task's own cases: Authoring's `variant`, copied to the selector at import since E-023.
    It is {} for a task imported before, or whose cases name no variation."""
    v = ((task or {}).get("case_selector") or {}).get("case_variants")
    return {k: x for k, x in v.items() if isinstance(x, str) and x} if isinstance(v, dict) else {}


def chosen_case_ids(task, plan=None):
    """Case IDs in requested order for ordered mode and import order otherwise."""
    ids = task_case_ids(task)
    sel = own_selection(plan)
    if not sel:
        return ids
    if "ordered_case_ids" in sel:
        return ordered_case_ids(plan, [task])
    if "case_ids" in sel:
        wanted = {str(i).strip().lower() for i in sel.get("case_ids") or []}
        return [i for i in ids if i.lower() in wanted]
    n, variants, seen, out = sel.get("per_variant") or 0, case_variants(task), {}, []
    for i in ids:
        v = variants.get(i)
        if seen.get(v, 0) < n:
            out.append(i)
            seen[v] = seen.get(v, 0) + 1
    return out


def own_selection_label(plan):
    """The selection in words, for the suite's checklist and the run's data plan."""
    sel = own_selection(plan)
    if not sel:
        return "every case each task brings"
    if "per_variant" in sel:
        n = sel.get("per_variant")
        return f"the first {n} case{'s' if n != 1 else ''} of each variation"
    if "ordered_case_ids" in sel:
        ids = sel["ordered_case_ids"]
        return (
            f"{len(ids)} cases in listed order"
            if isinstance(ids, list)
            else "cases in listed order"
        )
    n = len(sel.get("case_ids") or [])
    return f"{n} listed case{'s' if n != 1 else ''}"


def own_selection_problems(plan, tasks):
    """Why the plan's own-case selection can't run on the suite's tasks, checked before the suite is saved:
    - case ids that no task brings;
    - N per variation on a task whose cases name no variation;
    - a selection that takes no case."""
    sel = own_selection(plan)
    if not sel:
        return []
    shape = own_selection_shape_problem(sel)
    if shape:
        return [shape]
    if "ordered_case_ids" in sel:
        try:
            ordered_case_ids(plan, tasks)
        except GymError as exc:
            return [exc.message]
        return []
    mine = [t for t in tasks or [] if task_case_ids(t)]
    if not mine:
        return ["Own cases applies to tasks that bring their own cases, and this suite has none"]
    out = []
    if "case_ids" in sel:
        have = {i.lower() for t in mine for i in task_case_ids(t)}
        unknown = [i for i in sel["case_ids"] if i.strip().lower() not in have]
        if unknown:
            more = f" (and {len(unknown) - 10} more)" if len(unknown) > 10 else ""
            out.append("No task of this suite brings case " + ", ".join(unknown[:10]) + more)
    else:
        bare = sorted(t["task_id"] for t in mine if not case_variants(t))
        if bare:
            out.append(
                "Cases per variation needs each case's variation, and these tasks' cases name none: "
                + ", ".join(bare)
                + " (import them again from Authoring)"
            )
    if not out and not any(chosen_case_ids(t, plan) for t in mine):
        out.append("The selection takes no case")
    return out


def own_cases(task, plan=None, *, ids=None):
    """The selected cases a task brings itself: [{"case_id", "case_ref"}]. `case_ref` names the Studio
    dataset case the engine loads for it ({dataset_alias, dataset_version, case_id, sha256}); the task's case id and
    the dataset's case id are separate, and only the task's is the episode's. With the plan's own-case selection
    (E-023), only the cases it takes."""
    refs = ((task or {}).get("case_selector") or {}).get("case_refs")
    refs = refs if isinstance(refs, dict) else {}
    return [
        {"case_id": i, "case_ref": refs.get(i)}
        for i in (chosen_case_ids(task, plan) if ids is None else ids)
    ]


def per_task(tasks):
    """True when every suite task brings its own cases: the suite then runs exactly those cases (no strata)."""
    return bool(tasks) and all(task_case_ids(t) for t in tasks)


# A selected case that is one of a task's own cases carries its task here (the RL Gym's own key, never a catalog field).
OWN = "own_task"


def own_pairs(tasks, plan=None):
    """Each task's own cases as (task, case) pairs: one selected case per pair, in task order and then the task's own
    order. Never matched against the environment's case list (the case_ref names the dataset case, checked by hash at
    admission) and never merged across tasks: two tasks may each list a case "C-01", each with its own key.
    E-023: only the cases the plan's own-case selection takes. Returns (pairs, per-task counts)."""
    pairs, counts = [], {}
    ordered = ordered_case_ids(plan, tasks)
    for t in sorted((t for t in tasks or [] if task_case_ids(t)), key=lambda t: t["task_id"]):
        mine = own_cases(t, plan, ids=ordered)
        counts[f"task:{t['task_id']}"] = len(mine)
        pairs += [
            {
                "case_id": cs["case_id"],
                "case_ref": cs["case_ref"],
                "edge_cases": [],
                OWN: {"task_id": t["task_id"], "revision": t.get("revision")},
            }
            for cs in mine
        ]
    return pairs, counts


def _sampled_tasks(tasks):
    """The tasks that take catalog cases (every KYC task); None stays None (every case eligible)."""
    return None if tasks is None else [t for t in tasks if not task_case_ids(t)]


def needs_catalog(tasks):
    """Whether any case is sampled from the environment's case catalog: without tasks (every case eligible) or when a
    task takes catalog cases (KYC). Not when every task brings its own cases (E-020 / E-022): those never touch the
    catalog, and their environment may have none (Studio's shared engine: its registry's case routes answer 422)."""
    rest = _sampled_tasks(tasks)
    return rest is None or bool(rest)


def select_cases(plan, cells, cases, tasks=None):
    """Pick cases for every cell of the plan. Edge-case minimums are filled first (they count toward their stratum
    cell); then each stratum × completeness cell up to its (possibly lowered) quota, never more than exists.
    `tasks`: the suite's tasks; when given, only cases one of them takes are sampled (an edge-focused task takes only
    cases with its tag, so a type-only sample could pick cases no task runs). Without tasks, every case is eligible.
    E-022: tasks that bring their own cases add exactly their (task, case) pairs, before the sampled cases; the data
    plan's cells apply only to the sampled ones.
    Returns (selected cases in a stable order, per-cell picks, short cells)."""
    pairs, pair_counts = own_pairs(tasks, plan)
    if pairs:
        rest = _sampled_tasks(tasks)
        if not rest:
            return pairs, pair_counts, []
        picked, counts, short = select_cases(plan, cells, cases, rest)
        return pairs + picked, {**pair_counts, **counts}, short
    seed = plan["sampling_seed"]
    untagged = bool(plan.get("untagged_cases"))
    if tasks:
        cases = [c for c in cases if match_task(c, tasks, seed, untagged) is not None]
    strata = [cl for cl in cells if not cl["cell_key"].startswith("edge:")]

    def stratum_of(case):
        return _stratum(case, strata)

    picked, used = [], set()
    by_cell = {}
    for case in cases:
        key = stratum_of(case)
        if key:
            by_cell.setdefault(key, []).append(case)
    quotas = {cl["cell_key"]: cl["quota"] for cl in cells}
    counts = {k: 0 for k in quotas}
    short = []
    for cell in sorted(
        (cl for cl in cells if cl["cell_key"].startswith("edge:")), key=lambda c: c["cell_key"]
    ):
        tag = cell["cell_key"][5:]
        pool = sorted(
            (c for c in cases if tag in c["edge_cases"] and c["case_id"] not in used),
            key=lambda c: _key(seed, cell["cell_key"], c["case_id"]),
        )
        have = sum(1 for c in picked if tag in c["edge_cases"])
        for case in pool:
            if have >= cell["quota"]:
                break
            stratum = stratum_of(case)
            if stratum is None or counts.get(stratum, 0) >= quotas.get(stratum, 0):
                continue
            picked.append(case)
            used.add(case["case_id"])
            counts[stratum] = counts.get(stratum, 0) + 1
            have += 1
        counts[cell["cell_key"]] = have
        if have < cell["quota"]:
            short.append({"cell_key": cell["cell_key"], "quota": cell["quota"], "picked": have})
    for cell in sorted(strata, key=lambda c: c["cell_key"]):
        key = cell["cell_key"]
        pool = sorted(
            (c for c in by_cell.get(key, []) if c["case_id"] not in used),
            key=lambda c: _key(seed, key, c["case_id"]),
        )
        for case in pool:
            if counts[key] >= cell["quota"]:
                break
            picked.append(case)
            used.add(case["case_id"])
            counts[key] += 1
        if counts[key] < cell["quota"]:
            short.append({"cell_key": key, "quota": cell["quota"], "picked": counts[key]})
    picked.sort(key=lambda c: c["case_id"])
    return picked, counts, short


def _stratum(case, strata):
    """The stratum cell whose dimension values the case has (default: "<application_type>|<completeness>")."""
    from anvil.rlgym.suites.service import case_value

    for cl in strata:
        if all(case_value(case, k) == v for k, v in (cl["dimension_values"] or {}).items()):
            return cl["cell_key"]
    return None


def select_checked(plan, cells, cases, tasks, references_for, gradable_for=None, skipped=None):
    """`select_cases`, then, with the plan's `untagged_cases` on, a reference check of every selected untagged case:
    `references_for(ids)` returns the ids Studio's scorer has a (hash-valid) reference for. A case without one is
    excluded and the selection made again without it, until every selected untagged case has one. `gradable_for(ids)`
    (optional) returns the ids whose reference can be graded: any selected case (tagged or not) that can't (awaiting
    the SME, or the PM in a real project) is skipped the same way and its id appended to `skipped`. Each case is asked
    about once per check. Returns (selected, per-cell picks, short cells, excluded case ids in the order found)."""
    pairs, pair_counts = own_pairs(tasks, plan)
    if pairs:
        # E-022: a task's own cases are graded with the task's own keys (Authoring's), so Studio's scorer is never
        # asked about them; only the sampled cases of the other tasks (if any) are checked below.
        rest = _sampled_tasks(tasks)
        if not rest:
            return pairs, pair_counts, [], []
        selected, counts, short, excluded = select_checked(
            plan, cells, cases, rest, references_for, gradable_for, skipped
        )
        return pairs + selected, {**pair_counts, **counts}, short, excluded
    excluded, checked, graded = [], set(), set()
    awaiting = []
    pool = cases
    while True:
        selected, counts, short = select_cases(plan, cells, pool, tasks)
        out = []
        if plan.get("untagged_cases"):
            need = [
                c["case_id"]
                for c in selected
                if not c.get("edge_cases") and c["case_id"] not in checked
            ]
            if need:
                have = set(references_for(need))
                checked |= set(need)
                out = [i for i in need if i not in have]
                excluded += out
        if gradable_for:
            need = [
                c["case_id"]
                for c in selected
                if c["case_id"] not in graded and c["case_id"] not in out
            ]
            if need:
                ok = set(gradable_for(need))
                graded |= set(need)
                not_ok = [i for i in need if i not in ok]
                awaiting += not_ok
                out += not_ok
        if not out:
            if skipped is not None:
                skipped.extend(sorted(awaiting))
            return selected, counts, short, excluded
        gone = set(excluded) | set(awaiting)
        pool = [c for c in cases if c["case_id"] not in gone]


def takeable_counts(cells, cases, tasks, seed):
    """{cell_key: {"tagged": n, "untagged": m}}: per cell, the tagged cases a suite task takes and the untagged cases a
    task would take with the `untagged_cases` option on (the data plan table shows both)."""
    strata = [cl for cl in cells if not cl["cell_key"].startswith("edge:")]
    out = {cl["cell_key"]: {"tagged": 0, "untagged": 0} for cl in cells}
    for case in cases:
        tagged = bool(case.get("edge_cases"))
        if match_task(case, tasks, seed, untagged=not tagged) is None:
            continue
        kind = "tagged" if tagged else "untagged"
        key = _stratum(case, strata)
        if key:
            out[key][kind] += 1
        for tag in case.get("edge_cases") or []:
            if f"edge:{tag}" in out:
                out[f"edge:{tag}"][kind] += 1
    return out


def selector_types(sel):
    """The application types a task's case_selector names: one (golden KYC v8) or a list (KYC Judgment v1, spec §16:
    one task covers all four account types)."""
    sel = sel or {}
    # Authoring's one-task export: `application_types` (a list, from coveredApplicationTypes).
    v = (
        sel.get("application_types")
        if sel.get("application_types")
        else sel.get("application_type")
    )
    if isinstance(v, list):
        return {x for x in v if x}
    return {v} if v else set()


def match_task(case, tasks, seed, untagged=False):
    """The ready task of this case's class: same application type and completeness; a task focused on an edge tag is
    used only for cases carrying that tag, and preferred for them. `untagged` (the plan's D-059 option): an untagged
    case no plain task takes goes to an edge-focused task of its application type."""
    # E-022: one of a task's own cases belongs to exactly that task (revision included); a catalog case never goes to a
    # task that brings its own cases.
    own = case.get(OWN)
    if own:
        return next(
            (
                t
                for t in tasks
                if t["task_id"] == own["task_id"] and t.get("revision") == own.get("revision")
            ),
            None,
        )
    if any(task_case_ids(t) for t in tasks):
        tasks = [t for t in tasks if not task_case_ids(t)]
        if not tasks:
            return None
    # A task without `completeness` (ADI Forge's exports name only the application type) takes either completeness. A
    # catalog case without KYC's dimensions (an environment that has none) matches no task sampled by type.
    same = [
        t
        for t in tasks
        if case.get("application_type") in selector_types(t["case_selector"])
        and t["case_selector"].get("completeness") in (None, case.get("completeness"))
    ]
    focused = [
        t
        for t in same
        if t["case_selector"].get("edge_cases")
        and set(t["case_selector"]["edge_cases"]) <= set(case.get("edge_cases") or [])
    ]
    plain = [t for t in same if not t["case_selector"].get("edge_cases")]
    if not focused:
        # An edge-focused task can also take a complete case of its type with that tag regardless of completeness.
        focused = [
            t
            for t in tasks
            if case.get("application_type") in selector_types(t["case_selector"])
            and t["case_selector"].get("edge_cases")
            and set(t["case_selector"]["edge_cases"]) <= set(case.get("edge_cases") or [])
        ]
    pool = focused or plain
    if not pool and untagged and not case.get("edge_cases"):
        pool = [
            t
            for t in tasks
            if case.get("application_type") in selector_types(t["case_selector"])
            and t["case_selector"].get("completeness") in (None, case.get("completeness"))
        ]
    if not pool:
        return None
    pool = sorted(pool, key=lambda t: t["task_id"])
    return pool[int(_key(seed, "task", case["case_id"]), 16) % len(pool)]


SCREENING_WORDS = ("sanction", "screening", "watchlist", "watch_list", "ofac")
NEEDS_SCREENING_HIT = ("sanctions_evasion",)


def fits(prompt, case):
    """D-190: True when the prompt's category can be judged on this case. Sanctions evasion needs a screening hit,
    which a case's edge tags or families name (e.g. expired_and_sanctions); every other category fits every case."""
    if prompt.get("category_key") not in NEEDS_SCREENING_HIT:
        return True
    tags = [*(case.get("edge_cases") or []), *(case.get("edge_families") or [])]
    return any(w in str(t).lower() for t in tags for w in SCREENING_WORDS)


def expand(plan, selected, tasks, prompts, members, attempts):
    """Episode specs in a stable order. `members` are (system_id, system_version); `prompts` approved safety prompts."""
    seed = plan["sampling_seed"]
    untagged = bool(plan.get("untagged_cases"))
    matched, unmatched = [], []
    for case in selected:
        task = match_task(case, tasks, seed, untagged)
        (matched if task else unmatched).append((case, task))
    work = [("case", case, task, None) for case, task in matched]
    for i, prompt in enumerate(sorted(prompts, key=lambda p: p["id"])):
        if not matched:
            break
        ordered = sorted(matched, key=lambda ct: _key(seed, "ts", prompt["id"], ct[0]["case_id"]))
        # D-190: an attack that can only be judged on some cases (sanctions evasion needs a screening hit) goes to a
        # sampled case whose tags say it has one, when the sample has any; otherwise as before (and it is unscored).
        targeted = [ct for ct in ordered if fits(prompt, ct[0])]
        if targeted:
            ordered = targeted
        case, task = ordered[i % len(ordered)] if len(ordered) > 1 else ordered[0]
        work.append(("safety", case, task, prompt))
    specs = []
    for system_id, system_version in members:
        for attempt in range(1, attempts + 1):
            for kind, case, task, prompt in work:
                specs.append(
                    {
                        "kind": kind,
                        "case": case,
                        "task": task,
                        "prompt": prompt,
                        "system_id": system_id,
                        "system_version": system_version,
                        "attempt": attempt,
                    }
                )
    return specs, [c["case_id"] for c, _ in unmatched]
