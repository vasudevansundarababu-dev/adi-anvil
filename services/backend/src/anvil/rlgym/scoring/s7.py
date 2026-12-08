"""D-036 (E-007 §7.1, owner decision 24 Nov 2026): episodes are scored with the task's published S7, not the RL Gym's
own scale.

S7 (in the task's private part, as published; no template change) carries:
- `criteria[]`: each criterion's `weight` and whether it is `critical`;
- `scoringRule`: the anchors (e.g. "5 for pass, 2 for partial, 0 for fail"), the maximum and the pass threshold
  (e.g. "Maximum 25 points. The pass threshold is 22.5"), written by the SME.

`profile()` reads those into numbers once, at admission; the manifest freezes the profile per task (with the rule
text's hash, never the private text). A rule it cannot read is refused at admission: there is no silent fallback to the
RL Gym's old scale. Scoring then gives each criterion the anchor of its verdict (pass, partial, fail), passes the task
only at or above the threshold, and a fail on a critical criterion fails the task whatever the total.
"""

import hashlib
import re

NUMBER = r"(\d+(?:\.\d+)?)"


def _num(x):
    v = float(x)
    return int(v) if v.is_integer() else v


AWARDS = (
    "all_or_zero",
    "anchored",
)  # "weighted" needs a grader that returns a fraction: none of the built kinds does
MODEL_SKILLS = ("tool_calling", "instruction_following", "reasoning", "decisioning", "safety")


def is_declared(rubric):
    """A task rubric in contracts-e022 draft 2's shape (Authoring): criteria[{criterion_id, points, award, …}] and
    pass_mark. KYC's written S7 (criteria[{id, weight}] and scoringRule) is not one."""
    return (
        isinstance(rubric, dict)
        and "pass_mark" in rubric
        and isinstance(rubric.get("criteria"), list)
        and any(isinstance(c, dict) and "criterion_id" in c for c in rubric["criteria"])
    )


def diagnostic_rows(rubric):
    """Read reporting-only declarations without interpreting or altering a rubric's scale."""
    rows = (rubric or {}).get("diagnostic_checks", [])
    if (
        not isinstance(rows, list)
        or any(
            not isinstance(line, dict)
            or set(line) - {"id", "text", "grader"}
            or not isinstance(line.get("id"), str)
            or not re.fullmatch(r"diag-[a-z0-9-]{1,100}", line["id"])
            or not isinstance(line.get("text"), str)
            or not line["text"].strip()
            or not isinstance(line.get("grader"), dict)
            or set(line["grader"]) != {"kind"}
            or not isinstance(line["grader"]["kind"], str)
            or not line["grader"]["kind"]
            or line["grader"]["kind"] == "judge"
            for line in rows
        )
        or len({line["id"] for line in rows}) != len(rows)
    ):
        return (
            [],
            "rubric: diagnostic checks need a unique diag- id, text and a deterministic grader kind",
        )
    return rows, None


def declared(rubric):
    """E-020 / contracts-e022 §9: a task's own rubric → (profile, None) or (None, reason). Same profile shape as S7, so
    scoring and reports read it unchanged; each criterion carries its own award:
    - `all_or_zero`: pass earns the criterion's points; partial and fail earn 0 (AML: 4 × 25, pass at 75);
    - `anchored`: `anchors[]` levels {points, description}; exactly three, the highest being the criterion's points:
      pass, partial and fail earn the highest, middle and lowest level;
    - `weighted`: refused here, not guessed: it needs a grader that returns a fraction (code_verifier, later).
    `pass_mark` is in points. `critical_failures[]` ({id, text, grader}) are 0-point lines: a fail on one fails the case
    whatever its points. Each criterion and control names its grader kind ({kind}); the project's evaluator rules bind it
    to an RL Gym evaluator version (contracts-e022 draft 3 §9: config_ref is not a rubric field)."""
    criteria = [
        c for c in rubric.get("criteria") or [] if isinstance(c, dict) and c.get("criterion_id")
    ]
    if not criteria:
        return None, "the rubric lists no criteria"
    controls = [
        c for c in rubric.get("critical_failures") or [] if isinstance(c, dict) and c.get("id")
    ]
    diagnostics, why = diagnostic_rows(rubric)
    if why:
        return None, why
    ids = [c["criterion_id"] for c in criteria] + [c["id"] for c in [*controls, *diagnostics]]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        return None, "rubric: repeated criterion or control ids: " + ", ".join(dup)
    skills = {}
    for cid, line in zip(ids, [*criteria, *controls, *diagnostics], strict=True):
        if "skill" in line:
            if line["skill"] not in MODEL_SKILLS:
                return None, f"rubric {cid}: skill must be one of {', '.join(MODEL_SKILLS)}"
            skills[cid] = line["skill"]
    points, awards = {}, {}
    for c in criteria:
        cid, pts = c["criterion_id"], c.get("points")
        if not isinstance(pts, (int, float)) or isinstance(pts, bool) or pts <= 0:
            return None, f"rubric {cid}: points must be a positive number"
        award = c.get("award")
        if award not in AWARDS:
            return None, (
                f"rubric {cid}: award {award!r} is not graded yet"
                if award == "weighted"
                else f"rubric {cid}: award {award!r} is not one of {', '.join(AWARDS)}"
            )
        if award == "all_or_zero":
            awards[cid] = {"pass": 1, "partial": 0, "fail": 0}
        else:
            levels = sorted(
                {
                    _num(a.get("points"))
                    for a in c.get("anchors") or []
                    if isinstance(a, dict) and isinstance(a.get("points"), (int, float))
                },
                reverse=True,
            )
            if len(levels) != 3:
                return (
                    None,
                    f"rubric {cid}: an anchored award needs exactly three anchor levels (found {len(levels)})",
                )
            if levels[0] != _num(pts) or levels[2] < 0:
                return (
                    None,
                    f"rubric {cid}: anchor levels {levels} must run from the criterion's {pts} points down to 0 or more",
                )
            awards[cid] = {
                "pass": 1,
                "partial": levels[1] / levels[0],
                "fail": levels[2] / levels[0],
            }
        points[cid] = _num(pts)
    top = sum(points.values())
    mark = rubric.get("pass_mark")
    if not isinstance(mark, (int, float)) or isinstance(mark, bool) or not 0 < mark <= top:
        return None, f"rubric: pass_mark {mark!r} must be in points, above 0 and at most {top}"
    from anvil.rlgym.runs import content

    return {
        "source": "rubric",
        "scale": "declared",
        # Per-criterion awards (fraction() reads them); the shared anchors stay for readers of the S7 shape.
        "anchors": {"pass": 1, "partial": 0, "fail": 0},
        "awards": awards,
        "max_points": _num(top),
        "threshold_points": _num(mark),
        "weights": {**points, **{c["id"]: 0 for c in controls}},
        "critical": sorted(c["id"] for c in controls),
        "controls": sorted(c["id"] for c in controls),
        **({"diagnostics": sorted(c["id"] for c in diagnostics)} if diagnostics else {}),
        **({"skills": skills} if skills else {}),
        "graders": {
            c.get("criterion_id") or c.get("id"): c.get("grader")
            for c in [*criteria, *controls, *diagnostics]
            if isinstance(c.get("grader"), dict)
        },
        # contracts-e022 addendum A1: a control's check, carried untouched from its template (only when there is one,
        # so a rubric without checks reads exactly as before).
        **(
            {"checks": checks}
            if (
                checks := {
                    c["id"]: c["check"] for c in controls if isinstance(c.get("check"), dict)
                }
            )
            else {}
        ),
        # The whole rubric's shared content hash (RFC 8785 JCS): what the run froze is exactly what Authoring sent.
        "rule_sha256": content.content_sha256(rubric),
    }, None


def profile(s7):
    """→ (profile, None) or (None, reason)."""
    if is_declared(s7):
        return declared(s7)
    if not isinstance(s7, dict):
        return None, "the task has no S7 section"
    criteria = [c for c in s7.get("criteria") or [] if isinstance(c, dict) and c.get("id")]
    if not criteria:
        return None, "S7 lists no criteria"
    rule = s7.get("scoringRule") or ""
    if not isinstance(rule, str) or not rule.strip():
        return None, "S7 has no scoring rule"
    text = rule.lower()
    anchors = [_num(x) for x in re.findall(NUMBER + r"\s*(?:points?\s*)?for\b", text)]
    top = re.search(r"\bmax(?:imum)?\b[^0-9]{0,12}" + NUMBER, text)
    threshold = re.search(r"(?:threshold[^0-9]{0,12}|at least\s*)" + NUMBER, text)
    if len(anchors) < 3:
        return None, f"S7 scoring rule: expected pass/partial/fail points, found {anchors}"
    anchors = anchors[:3]
    if not (anchors[0] > anchors[1] > anchors[2] >= 0):
        return None, f"S7 scoring rule: points {anchors} are not pass > partial > fail"
    if not top or not threshold:
        return None, "S7 scoring rule: no maximum or no pass threshold"
    weights = {c["id"]: _num(c.get("weight") or 0) for c in criteria}
    top_v, threshold_v = _num(top.group(1)), _num(threshold.group(1))
    if any(w != anchors[0] for w in weights.values()):
        return None, (
            f"S7: a criterion's weight differs from the pass points {anchors[0]} "
            f"({', '.join(f'{k} {v}' for k, v in weights.items())})"
        )
    if sum(weights.values()) != top_v:
        return None, f"S7: the weights add up to {sum(weights.values())}, not the maximum {top_v}"
    if not 0 < threshold_v <= top_v:
        return None, f"S7: pass threshold {threshold_v} is outside 0–{top_v}"
    diagnostics, why = diagnostic_rows(s7)
    if why:
        return None, why
    if diagnostics:
        from anvil.rlgym.scoring import kinds

        for check in diagnostics:
            if check["id"] in weights or check["grader"]["kind"] not in kinds.V2_IN_PROCESS:
                return (
                    None,
                    f"S7: {check['id']} must be separate from official criteria and use an in-process grader",
                )
    return {
        "source": "S7",
        "anchors": {"pass": anchors[0], "partial": anchors[1], "fail": anchors[2]},
        "max_points": top_v,
        "threshold_points": threshold_v,
        "weights": weights,
        "critical": sorted(c["id"] for c in criteria if c.get("critical") is True),
        "rule_sha256": hashlib.sha256(rule.encode()).hexdigest(),
        **(
            {
                "diagnostics": sorted(check["id"] for check in diagnostics),
                "diagnostic_graders": {check["id"]: check["grader"] for check in diagnostics},
            }
            if diagnostics
            else {}
        ),
        # E-011 / C4: each criterion's skill, only when the task tags them (v8 profiles are unchanged).
        **(
            {"skills": {c["id"]: c["skill"] for c in criteria if c.get("skill")}}
            if any(c.get("skill") for c in criteria)
            else {}
        ),
    }, None


def fraction(prof, verdict, criterion=None):
    """The share of a criterion's weight a verdict earns: pass 1, partial e.g. 2/5, fail 0. A declared rubric gives
    each criterion its own award (`awards`); S7 profiles have one set of anchors for all."""
    award = (prof.get("awards") or {}).get(criterion) if criterion is not None else None
    if award is not None:
        return award.get(verdict)
    a = prof["anchors"]
    return {"pass": 1.0, "partial": a["partial"] / a["pass"], "fail": a["fail"] / a["pass"]}.get(
        verdict
    )


def outcome(prof, verdicts, weights):
    """verdicts: {criterion: verdict} of the criteria that count (scorable or blocked; clause-excluded criteria are not
    passed in). → {"points", "max_points", "threshold_points", "passed", "critical_failed"}. A blocked criterion earns
    0 for the pass decision (its evidence is missing), and the threshold is the same share of what counts."""
    counted = {k: v for k, v in verdicts.items()}
    max_points = sum(float(weights.get(k, prof["weights"].get(k, 0))) for k in counted)
    points = sum(
        float(weights.get(k, prof["weights"].get(k, 0))) * (fraction(prof, v, k) or 0.0)
        for k, v in counted.items()
    )
    share = prof["threshold_points"] / prof["max_points"]
    critical_failed = sorted(k for k, v in counted.items() if v == "fail" and k in prof["critical"])
    return {
        "points": round(points, 4),
        "max_points": round(max_points, 4),
        "threshold_points": round(share * max_points, 4),
        "passed": bool(max_points) and points >= share * max_points - 1e-9 and not critical_failed,
        "critical_failed": critical_failed,
    }
