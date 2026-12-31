"""Experiment compare: runs of suite versions side by side, with what each is pinned to and its headline figures.

An experiment changes only the dataset version, or (several models started together on one suite) only the model; the
template version, environment digest and eval set fingerprint should be identical across the runs, and the compare says
so (or names what differs)."""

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


def _model(run):
    agent = run["agent"] or {}
    if agent.get("label"):
        return agent["label"]
    if agent.get("live"):
        return f"{agent.get('name') or agent.get('model_id')} (live)"
    detail = ", ".join(x for x in (agent.get("mode") or "scripted", agent.get("fault")) if x)
    return f"{agent.get('model_id') or 'mock'} ({detail})"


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
            "model": _model(run),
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
    models = [column["model"] for column in columns]
    model_row = {"pin": "Model", "same": len(set(models)) == 1, "values": models}
    datasets = {column["dataset_sha256"] for column in columns}
    if not all(row["same"] for row in same):
        line = "Not a clean experiment: " + ", ".join(r["pin"] for r in same if not r["same"]) + " differ."
    elif len(datasets) == 1 and not model_row["same"]:
        line = "Same suite and pins; only the model differs."
    elif len(datasets) == 1:
        line = "Same suite, pins and model."
    else:
        line = "Only the dataset version differs." if model_row["same"] else \
            "The dataset version and the model differ."
    return {
        "columns": columns,
        "pins": [model_row, *same],
        "figures": figures,
        "line": line,
    }
