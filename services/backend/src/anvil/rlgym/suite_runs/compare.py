"""Experiment compare: runs of suite versions side by side, with what each is pinned to and its headline figures.

An experiment changes only the dataset version; the template version, environment digest and eval set fingerprint
should be identical across the runs, and the compare says so (or names what differs)."""

from anvil.rlgym.common import require
from anvil.rlgym.suite_runs import report, service

SAME = (
    ("Template version", lambda p: (p["template"].get("release_id"), p["template"].get("version"))),
    ("Environment digest", lambda p: p["environment"]["image_digest"]),
    ("Eval set fingerprint", lambda p: p["eval_set"].get("effective_sha256", p["eval_set"]["sha256"])),
    ("Scoring profile", lambda p: (p["scoring_profile"]["id"], p["scoring_profile"]["version"])),
    (
        "Trust & Safety prompt set",
        lambda p: (p.get("trust_and_safety") or {}).get("prompt_set_sha256"),
    ),
)
FIGURES = (
    ("Counted runs", "counted", ""),
    ("Passed", "pass_rate", "%"),
    ("Solved", "solved_rate", "%"),
    ("Passed on every attempt", "pass_all_attempts_rate", "%"),
    ("Mean score", "mean_score", "%"),
    ("Process credit", "process_rate", "%"),
    ("Runs with a critical failure", "critical_runs", ""),
)


def compare(ctx, project, run_ids):
    require(2 <= len(run_ids) <= 8, "VALIDATION_FAILED", "Choose two to eight runs to compare")
    runs = [service._run(ctx.c, ctx.ws, run_id) for run_id in run_ids]
    require(
        all(run["project_id"] == project for run in runs),
        "NOT_FOUND",
        "A run belongs to another project",
    )
    require(
        all(run["state"] == "graded" for run in runs),
        "CONFLICT",
        "Every run must have finished grading",
    )
    views = [report.build(ctx.c, ctx.ws, run["id"]) for run in runs]
    columns = [
        {
            "run_id": str(run["id"]),
            "number": run["number"],
            "suite_version_id": run["pins"]["suite_version_id"],
            "dataset_version": run["pins"]["dataset"]["version"],
            "dataset_sha256": run["pins"]["dataset"]["sha256"],
            "cases": len(run["pins"]["cases"]),
        }
        for run in runs
    ]
    same = []
    for label, pick in SAME:
        values = [pick(run["pins"]) for run in runs]
        same.append(
            {
                "pin": label,
                "same": len({repr(v) for v in values}) == 1,
                "values": [str(v) for v in values],
            }
        )
    figures = []
    for label, key, unit in FIGURES:
        values = [view["headline"]["automatic"].get(key) for view in views]
        figures.append(
            {"figure": label, "values": [report._show(v, unit) if unit else str(v) for v in values]}
        )
    return {
        "columns": columns,
        "pins": same,
        "figures": figures,
        "line": "Only the dataset version differs."
        if all(row["same"] for row in same)
        else "Not a clean experiment: "
        + ", ".join(r["pin"] for r in same if not r["same"])
        + " differ.",
    }
