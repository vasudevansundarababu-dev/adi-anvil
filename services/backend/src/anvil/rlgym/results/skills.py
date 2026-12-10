"""G3 (E-011 §2-§3): the skill profile of a run; G5: two runs compared by skill (golden KYC v8 vs KYC Judgment v1).

A criterion's skill is the template's tag (C4), else the task's S7 tag, else E-011 §4's first-pass mapping for golden
KYC v8, labelled provisional until the owner confirms it. Reasoning and decisioning count only on discriminating
cases: those the suite version's G4 lookup run decided wrongly. With fewer than MIN_DISCRIMINATING such episodes per
model the profile says "not measured", never a number. Declared rubrics use approved tags and store the profile per pass.
"""

import json
import statistics
from collections import Counter
from functools import lru_cache

from anvil.config import ROOT
from anvil.rlgym.scoring.s7 import MODEL_SKILLS as SKILLS

PROFILE_VERSION = "declared-skills.v1"


@lru_cache(maxsize=1)
def v3_vocabulary():
    schema = json.loads((ROOT / "contracts/studio-v3/schemas/verdict.v1.schema.json").read_bytes())
    return tuple(schema["properties"]["checks"]["items"]["properties"]["skills"]["items"]["enum"])


def benchmark_profile(data):
    profile = (data.pass_row.get("skill_profile") or {}).get("profile", {})
    if (
        data.manifest.get("synthetic_control") is True
        and data.manifest.get("bundle_sha256")
        and data.manifest.get("provider_mode") == "not_invoked"
        and not profile
    ):
        return {
            skill: {
                "status": "unmeasured",
                "value": None,
                "denominator": None,
                "reason": "No approved trace-derived skill score for this M2 fixture.",
            }
            for skill in v3_vocabulary()
        }
    return profile


LABELS = dict(
    zip(
        SKILLS,
        ("Tool calling", "Instruction following", "Reasoning", "Decisioning", "Safety"),
        strict=True,
    )
)
DISCRIMINATING_ONLY = ("reasoning", "decisioning")
MIN_DISCRIMINATING = 10
# E-011 §4, first pass (owner confirmation pending, E-011 §6 Q1).
PROVISIONAL = {
    "identification_verification": "instruction_following",
    "screening": "tool_calling",
    "decision": "decisioning",
    "next_action": "decisioning",
    "evidence": "reasoning",
}


def skill_of(criterion_id, evaluator, s7_skills):
    if (evaluator or {}).get("skill"):
        return evaluator["skill"], "template"
    if (s7_skills or {}).get(criterion_id):
        return s7_skills[criterion_id], "task S7"
    if criterion_id in PROVISIONAL:
        return PROVISIONAL[criterion_id], "provisional (E-011 §4)"
    return None, None


def profile(rows, discriminating):
    """rows: {system_id, case_id, criterion_id, skill, fraction (0-1)}; discriminating: the case ids the lookup got
    wrong, or None when no lookup run exists. → {system_id: {skill: {value, n, measured, note?}}}."""
    out = {}
    for r in rows:
        if not r.get("skill") or r.get("fraction") is None:
            continue
        out.setdefault(r["system_id"], {}).setdefault(r["skill"], []).append(r)
    result = {}
    for sid, by_skill in out.items():
        result[sid] = {}
        for skill, rs in by_skill.items():
            if skill in DISCRIMINATING_ONLY:
                if discriminating is None:
                    result[sid][skill] = {
                        "value": None,
                        "n": 0,
                        "measured": False,
                        "note": "not measured: no lookup baseline run for this suite version (G-01)",
                    }
                    continue
                rs = [r for r in rs if r["case_id"] in discriminating]
                cases = {r["case_id"] for r in rs}
                if len(cases) < MIN_DISCRIMINATING:
                    result[sid][skill] = {
                        "value": None,
                        "n": len(cases),
                        "measured": False,
                        "note": f"not measured: too few discriminating cases ({len(cases)} of the "
                        f"{MIN_DISCRIMINATING} needed)",
                    }
                    continue
            result[sid][skill] = {
                "value": round(100 * statistics.fmean(r["fraction"] for r in rs), 1),
                "n": len({r["case_id"] for r in rs}),
                "measured": True,
            }
    return result


def profile_by_type(rows, discriminating):
    """Spec §16: one task covers every account type, so the profile is also broken down by application type."""
    types = sorted({r.get("application_type") for r in rows if r.get("application_type")})
    return {
        t: profile([r for r in rows if r.get("application_type") == t], discriminating)
        for t in types
    }


def criteria_outcomes(receipts):
    """Per criterion: how many episodes passed, partly passed, failed, were not applicable (excluded from both the
    points and the maximum) or blocked; `applicable` is what the percentage is over."""
    out = {}
    for r in receipts:
        o = out.setdefault(
            r["criterion_id"],
            {"pass": 0, "partial": 0, "fail": 0, "not_applicable": 0, "blocked": 0},
        )
        if r["verdict"] in o:
            o[r["verdict"]] += 1
    for o in out.values():
        o["applicable"] = o["pass"] + o["partial"] + o["fail"]
    return out


def awaiting_counts(references, placeholder_ok=False):
    """How many of the run's cases aren't graded yet, by reason (reference.v2 status)."""
    from anvil.rlgym.scoring import judgment

    out = {s: 0 for s in judgment.AWAITING}
    for r in references:
        w = judgment.awaiting(r, placeholder_ok)
        if w:
            out[w[0]] += 1
    return out


def compare_by_type(first, second):
    """Two runs' by-type profiles: per account type in both, the models in both, skill by skill (v8's per-type tasks
    against Judgment v1's one task)."""
    return {t: compare(first[t], second[t]) for t in sorted(set(first) & set(second))}


def compare(first, second):
    """Two profiles keyed by "system_id@version"; the models in both, skill by skill, with the change."""
    both = sorted(set(first) & set(second))
    by_model = {}
    for m in both:
        by_model[m] = {}
        for skill in SKILLS:
            a, b = first[m].get(skill), second[m].get(skill)
            if not a and not b:
                continue
            delta = (
                round(b["value"] - a["value"], 1)
                if a and b and a.get("measured") and b.get("measured")
                else None
            )
            by_model[m][skill] = {"first": a, "second": b, "delta": delta}
    return {
        "models": both,
        "only_in_first": sorted(set(first) - set(second)),
        "only_in_second": sorted(set(second) - set(first)),
        "by_model": by_model,
    }


def instruction_following(d, versions):
    """{"system@version": {"final_wrapper_missing": n, "episodes": m}}: per model, the case episodes of the shown pass
    whose final answer came without its wrapper (their receipts say so), out of its scored case episodes."""
    from anvil.rlgym.live import final_reader

    out = {}
    for e in d.cases:
        mine = d.by_episode.get(e["id"])
        if not mine:
            continue
        key = f"{e['system_id']}@{versions.get(e['system_id'])}"
        row = out.setdefault(key, {"final_wrapper_missing": 0, "episodes": 0})
        row["episodes"] += 1
        row["final_wrapper_missing"] += int(final_reader.in_receipts(mine.values()))
    return out


def freeze(c, ws, manifest):
    """Bind a declared rubric run to a single same-suite and same-policy lookup, if needed and available."""
    from anvil.rlgym.verification import lookup

    rubrics = [
        task["scoring"]
        for task in manifest["tasks"]
        if (task.get("scoring") or {}).get("source") == "rubric"
    ]
    if not rubrics:
        return None
    tags = {skill for rubric in rubrics for skill in rubric.get("skills", {}).values()}
    baseline = (
        lookup.latest(c, ws, manifest["suite"]["id"])
        if tags.intersection(DISCRIMINATING_ONLY)
        else None
    )
    if baseline and (
        baseline.get("environment") != manifest["environment"]["version_id"]
        or baseline.get("library_revision") != manifest.get("library_revision")
    ):
        baseline = None
    return {"version": PROFILE_VERSION, "lookup_run": baseline and baseline["id"]}


def score_pass(manifest, episodes, receipts, refused, baseline):
    """Produce the scorecard from this pass's criterion receipts and the run's frozen inputs."""
    from anvil.rlgym.scoring.service import SCORABLE

    models = {f"{m['system_id']}@{m['version']}": m["name"] for m in manifest["models"]}
    task_skills = {
        (t["task_id"], t["revision"]): t["scoring"].get("skills", {})
        for t in manifest["tasks"]
        if (t.get("scoring") or {}).get("source") == "rubric"
    }
    criteria = {
        f"{task_id} r{revision} · {cid}": {"skill": skill, "source": "approved task rubric"}
        for (task_id, revision), tags in task_skills.items()
        for cid, skill in tags.items()
    }
    tagged = {r["skill"] for r in criteria.values()}
    eligible = {
        (r["task_id"], r["case_id"])
        for r in ((baseline or {}).get("cases") or [])
        if r.get("decision_right") is False
    }
    discriminating = set() if baseline else None
    by_episode, outcomes = {}, {key: Counter() for key in models}
    rows, exclusions, tagged_receipts = [], {}, []
    for episode in episodes:
        key = f"{episode['system_id']}@{episode['system_version']}"
        case = (episode["task_id"], episode["case_id"])
        if discriminating is not None and case in eligible:
            discriminating.add(case)
        if episode["id"] in refused:
            outcomes[key]["provider_refused"] += 1
        elif episode["state"] in ("errored", "timed_out", "cancelled"):
            outcomes[key][episode["state"]] += 1
        else:
            by_episode[episode["id"]] = (key, case, episode)

    for receipt in receipts:
        if receipt["episode_id"] not in by_episode:
            continue
        key, case, episode = by_episode[receipt["episode_id"]]
        cid = receipt["criterion_id"]
        skill = task_skills.get((case[0], episode["task_revision"]), {}).get(cid)
        if not skill:
            continue
        tagged_receipts.append(
            {
                "criterion_id": f"{case[0]} r{episode['task_revision']} · {cid}",
                "verdict": receipt["verdict"],
            }
        )
        excluded = exclusions.setdefault((key, skill), Counter())
        verdict = receipt["verdict"]
        lines = receipt.get("block_lines") or []
        if lines and all(line.get("exercised") is False for line in lines):
            excluded["not_exercised"] += 1
        elif verdict not in SCORABLE or receipt["points"] is None:
            excluded["unscored"] += 1
        elif skill in DISCRIMINATING_ONLY and (
            discriminating is None or case not in discriminating
        ):
            excluded["outside_lookup_sample"] += 1
        else:
            rows.append(
                {
                    "system_id": key,
                    "case_id": case,
                    "skill": skill,
                    "application_type": episode["application_type"],
                    "fraction": float(receipt["points"]),
                }
            )

    result = profile(rows, discriminating)
    checks = Counter((r["system_id"], r["skill"]) for r in rows)
    for model in models:
        cells = result.setdefault(model, {})
        for skill in SKILLS:
            if skill not in cells:
                if skill not in tagged:
                    reason = "No approved rubric check is mapped to this skill."
                elif skill in DISCRIMINATING_ONLY and discriminating is None:
                    reason = "No lookup baseline was pinned at admission."
                elif skill in DISCRIMINATING_ONLY:
                    reason = f"0 of {MIN_DISCRIMINATING} eligible scored cases."
                else:
                    reason = "No applicable scored checks."
                cells[skill] = {"value": None, "n": 0, "measured": False, "note": reason}
            # n counts distinct task/case pairs. Each eligible receipt contributes one score to the mean.
            cells[skill]["checks"] = checks[model, skill]
            cells[skill]["excluded_checks"] = dict(exclusions.get((model, skill), {}))
    return {
        **manifest["skill_scoring"],
        "models": models,
        "criteria": criteria,
        "criteria_outcomes": criteria_outcomes(tagged_receipts),
        "discriminating_cases": None if discriminating is None else len(discriminating),
        "profile": result,
        "by_account_type": profile_by_type(rows, discriminating),
        "excluded_episodes": {model: dict(counts) for model, counts in outcomes.items()},
        "note": (
            "Skill scores average eligible rubric checks. Reasoning and Decisioning each require at least "
            f"{MIN_DISCRIMINATING} distinct scored cases per model that the pinned lookup got wrong."
        ),
    }


def run_profile(d):
    """The skill profile of one run (report Data), keyed by "system_id@version"."""
    from anvil.rlgym.results import report
    from anvil.rlgym.scoring import service as scoring
    from anvil.rlgym.verification import lookup

    if d.manifest.get("skill_scoring"):
        stored = d.pass_row.get("skill_profile")
        if not stored:
            return {
                "run_id": d.run["id"],
                "profile": {},
                "by_account_type": {},
                "models": {},
                "refusals": {},
                "note": "Skill scores appear when the scoring pass finishes.",
            }
        return {
            **stored,
            "run_id": d.run["id"],
            "test_only": bool(d.manifest.get("test_only")),
            "template": d.manifest["template"]["name"],
            "refusals": report.refusals(d),
            "instruction_following": instruction_following(
                d, {m["system_id"]: m["version"] for m in d.models}
            ),
        }

    tasks = {(t.get("task_id"), t.get("revision")): t for t in d.manifest.get("tasks") or []}
    versions = {m["system_id"]: m["version"] for m in d.models}
    episodes = {e["id"]: e for e in d.cases}
    rows, sources = [], {}
    for r in d.receipts:
        e = episodes.get(r["episode_id"])
        if not e or r["verdict"] not in scoring.SCORABLE:
            continue
        t = tasks.get((e["task_id"], e["task_revision"])) or {}
        skill, source = skill_of(
            r["criterion_id"],
            d.evaluators.get(r["criterion_id"]),
            ((t.get("scoring") or {}).get("skills")),
        )
        if skill:
            sources[r["criterion_id"]] = {"skill": skill, "source": source}
        rows.append(
            {
                "system_id": f"{e['system_id']}@{versions.get(e['system_id'])}",
                "application_type": e.get("application_type"),
                "case_id": e["case_id"],
                "criterion_id": r["criterion_id"],
                "skill": skill,
                "fraction": float(r["points"]) if r["points"] is not None else None,
            }
        )
    env = (d.manifest.get("environment") or {}).get("version_id")
    refs = [
        r["reference"]
        for r in d.c.execute(
            "SELECT reference FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s AND case_id = ANY(%s)",
            (d.ws, env, sorted({e["case_id"] for e in d.cases})),
        ).fetchall()
    ]
    lk = lookup.latest(d.c, d.ws, d.run["suite_version_id"])
    discriminating = (
        {x["case_id"] for x in lk.get("cases") or [] if x.get("decision_right") is False}
        if lk
        else None
    )
    return {
        "run_id": d.run["id"],
        "test_only": bool(d.manifest.get("test_only")),
        "template": d.manifest.get("template", {}).get("name"),
        "models": {f"{m['system_id']}@{m['version']}": m.get("name") for m in d.models},
        "refusals": report.refusals(d),
        "criteria": sources,
        "lookup_run": lk and lk["id"],
        "discriminating_cases": None if discriminating is None else len(discriminating),
        # reference.v2: cases not graded yet (the SME or the PM decides), counted apart.
        "not_graded": awaiting_counts(
            refs, placeholder_ok=bool(d.manifest.get("placeholder_graded"))
        ),
        "placeholder_graded": bool(d.manifest.get("placeholder_graded")),
        "profile": profile(rows, discriminating),
        "by_account_type": profile_by_type(rows, discriminating),
        "criteria_outcomes": criteria_outcomes(
            [r for r in d.receipts if r["episode_id"] in episodes]
        ),
        # D-194 A (owner, 29 Nov: "F: flag only"): instruction-following misses per model. Final answers sent without
        # their {"final": …} wrapper, accepted as exactly the output fields and graded in full. No score effect.
        "instruction_following": instruction_following(d, versions),
        "note": (
            "Reasoning and decisioning count only on cases the no-AI lookup gets wrong (E-011 §3), and need at "
            f"least {MIN_DISCRIMINATING} per model. Golden KYC v8 criteria use E-011 §4's first-pass mapping "
            "(provisional)."
        ),
    }


def rekey_by_system(profile):
    """{"system@version": p} → {"system": p} for each system with exactly one version in the run; a system with two
    versions keeps its versioned keys (never merged)."""
    systems = {}
    for key in profile:
        systems.setdefault(key.rsplit("@", 1)[0], []).append(key)
    return {
        (keys[0].rsplit("@", 1)[0] if len(keys) == 1 else key): profile[key]
        for keys in systems.values()
        for key in keys
    }


def _flat(d, prefix=""):
    out = {}
    for k, v in (d or {}).items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flat(v, key + "."))
        else:
            out[key] = v
    return out


SETTING_KEYS = ("provider", "model_id", "hf_revision", "serving", "params", "limits")


def settings_diff(first, second):
    """Every setting that differs between two versions of a system (dotted names), sorted."""
    a = _flat({k: (first or {}).get(k) for k in SETTING_KEYS})
    b = _flat({k: (second or {}).get(k) for k in SETTING_KEYS})
    return [
        {"setting": k, "first": a.get(k), "second": b.get(k)}
        for k in sorted(set(a) | set(b))
        if a.get(k) != b.get(k)
    ]


def _version_notes(c, ws, a_models, b_models):
    """Per system in both runs (across versions): the two versions and the settings that differ."""

    def split(keys):
        return {k.rsplit("@", 1)[0]: int(k.rsplit("@", 1)[1]) for k in keys}

    a, b = split(a_models), split(b_models)
    notes = {}
    for system in sorted(set(a) & set(b)):
        if a[system] == b[system]:
            continue
        rows = {
            r["version"]: r
            for r in c.execute(
                "SELECT * FROM systems.system_versions WHERE workspace_id=%s AND system_id=%s AND version = ANY(%s)",
                (ws, system, [a[system], b[system]]),
            ).fetchall()
        }
        notes[system] = {
            "first_version": a[system],
            "second_version": b[system],
            "differs": settings_diff(rows.get(a[system]), rows.get(b[system])),
            "note": "Compared across versions of the same system: the settings below differ.",
        }
    return notes


def compare_runs(c, ws, run_a, run_b, across_versions=False):
    """Two runs skill by skill. Default: joined by system@version. across_versions: joined by system (one version of it
    per run), with the settings that differ between the two versions listed (version_notes)."""
    from anvil.rlgym.results import report

    a = run_profile(report.Data(c, ws, run_a))
    b = run_profile(report.Data(c, ws, run_b))
    pa, pb = a["profile"], b["profile"]
    ta, tb = a["by_account_type"], b["by_account_type"]
    extra = {}
    if across_versions:
        pa, pb = rekey_by_system(pa), rekey_by_system(pb)
        ta = {t: rekey_by_system(p) for t, p in ta.items()}
        tb = {t: rekey_by_system(p) for t, p in tb.items()}
        extra = {
            "across_versions": True,
            "version_notes": _version_notes(c, ws, list(a["models"]), list(b["models"])),
        }
    return {
        "first": a,
        "second": b,
        **compare(pa, pb),
        "by_account_type": compare_by_type(ta, tb),
        # Owner, 25 Nov: refused episodes out of episodes started, per model, beside the skills.
        "refusal_rate": {"first": a["refusals"], "second": b["refusals"]},
        **extra,
    }
