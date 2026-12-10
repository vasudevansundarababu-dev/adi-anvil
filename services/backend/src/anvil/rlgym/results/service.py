"""Report revisions, PDF renders, RL engineer diagnoses and packages (SPEC 07.6; SCREENS 3.32, 3.36, 3.17).

Export PDF stores the exact view as a report revision (a new revision only when the view changed, for example after a
re-score), prints it with headless Chromium (scripts/render-report-pdf.mjs), and keeps the PDF write-once with its
hash. A diagnosis never changes a score, a task or an evaluator; it can send a Studio inbox item when the S7
criterion itself must change or the case is a kind the template does not have (a grader defect is fixed as a new RL
Gym configuration version instead). A package bundles completed runs' manifests, scores and report revisions with a
data card, write-once with its hash.
"""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from psycopg.types.json import Jsonb

from anvil.config import ROOT
from anvil.rlgym.catalog import inbox
from anvil.rlgym.common import GymError, audit, emit, new_id, require, sha
from anvil.rlgym.results import benchmark, benchmark_pdf, report

PDF_RENDERER = Path(__file__).resolve().parents[6] / "scripts/render-report-pdf.mjs"
REPORT_ROOT = ROOT / ".local/rlgym/reports"
PACKAGE_ROOT = ROOT / ".local/rlgym/packages"
UC1_REPORT_REVISION = "enterprise-benchmark.v5"
PDF_VERIFICATION_SETTING = ROOT / ".local/rlgym/pdf-under-verification"
RENDERER = "headless Chromium via @playwright/test 1.58.2 (scripts/render-report-pdf.mjs)"
WRITERS = ("admin", "rl_engineer")
FINDINGS = {
    "task_finding": ("unresolved", "task_correct", "task_defect"),
    "attributed_to": ("unresolved", "agent", "task", "rubric", "grader", "environment"),
    "evaluator_finding": ("unresolved", "evaluator_correct", "grader_defect", "criterion_defect"),
    "strength": ("unresolved", "strong", "moderate", "weak"),
}
EVIDENCE_ITEMS = ("K1", "K2", "K3", "K4")


def _writer(actor):
    actor.require_person()
    require(actor.profile in WRITERS, "FORBIDDEN", "Viewers cannot change results")


def _write_once(path, data):
    """Write-once and read-only. The name carries the content hash, so a retry after a failed transaction finds the
    identical file instead of overwriting anything."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != hashlib.sha256(data).hexdigest():
            raise GymError("CONFLICT", "A different file already exists under this name")
        return
    with open(path, "xb") as handle:
        handle.write(data)
    os.chmod(path, 0o444)


def _read_checked(root, ref, digest):
    path = (root / ref).resolve()
    if root.resolve() not in path.parents:
        raise GymError("VALIDATION_FAILED", "Reference outside its store")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise GymError("HASH_MISMATCH", "Stored file does not match its hash")
    return raw


# --- appendices (part of the printed view) ---------------------------------------------------------------------------


def appendices(d, view):
    from anvil.rlgym.suites.service import selector_label

    c, ws, m = d.c, d.ws, d.manifest
    task_scores = {t["task_id"]: t["per_model"] for t in view["tasks"]["tasks"]}
    env = c.execute(
        "SELECT * FROM catalog.environment_versions WHERE id=%s", (m["environment"]["version_id"],)
    ).fetchone()
    selected = {}
    for e in d.cases:
        if e["system_id"] == d.models[0]["system_id"] and e["attempt"] == 1:
            key = f"{e['application_type']}|{e['completeness']}"
            selected[key] = selected.get(key, 0) + 1
            for tag in e["edge_cases"]:
                selected[f"edge:{tag}"] = selected.get(f"edge:{tag}", 0) + 1
    cells = c.execute(
        "SELECT cell_key, quota, available FROM suites.data_plan_cells WHERE suite_version_id=%s ORDER BY cell_key",
        (d.run["suite_version_id"],),
    ).fetchall()
    frameworks = sorted({ev["framework"] for ev in m["evaluators"]})
    models = []
    for x in m["models"]:
        v = c.execute(
            "SELECT kind, provider, model_id, limits, config_sha256 FROM systems.system_versions WHERE workspace_id=%s AND system_id=%s AND version=%s",
            (ws, x["system_id"], x["version"]),
        ).fetchone()
        models.append(
            {**x, **(v or {}), "limits": json.dumps((v or {}).get("limits") or {}, sort_keys=True)}
        )
    counts = {}
    for e in d.episodes:
        counts[e["state"]] = counts.get(e["state"], 0) + 1
    return {
        "tasks": [
            {
                "task_id": t["task_id"],
                "revision": t["revision"],
                "selector": selector_label(t["case_selector"]),
                "package_sha256": t["package_sha256"],
                "per_model": {
                    s: v.get("mean") for s, v in (task_scores.get(t["task_id"]) or {}).items()
                },
            }
            for t in m["tasks"]
        ],
        "environment": {
            "version": m["environment"]["version_id"],
            "registry image digest": m["environment"]["registry_image_digest"],
            "local image": (m["environment"].get("local_image") or {}).get("id"),
            "seed family": m["environment"]["seed_family"],
            "seed sha256": m["environment"]["seed_sha256"],
            "runtime profile": env and env["runtime_profile"],
            "tools": env and env["tools"],
            "released": env and env["released_at"] and env["released_at"].isoformat(),
            "selection rule": m["environment"]["rule"],
            "frameworks": ", ".join(frameworks),
            "data plan": f"{m['data_plan']['sample_size']} cases · quotas {json.dumps(m['data_plan']['completeness_quotas'], sort_keys=True)} · seed {m['data_plan']['sampling_seed']} · {m['data_plan']['missing_policy']}"
            + (
                f" · untagged cases on ({len(m['data_plan'].get('untagged_case_ids') or [])} taken, {len(m['data_plan'].get('untagged_without_reference') or [])} excluded without a reference)"
                if m["data_plan"].get("untagged_cases")
                else ""
            ),
        },
        "cells": [{**cl, "selected": selected.get(cl["cell_key"], 0)} for cl in cells],
        "rubric": [
            {
                "criterion_id": ev["criterion_id"],
                "capability": ev.get("skill_group"),
                "weight": ev["weight"],
                "is_gate": ev.get("is_gate"),
                "evaluator": f"{ev['configuration_id']} v{ev['version']}",
                "framework": ev["framework"],
                "evidence": (
                    c.execute(
                        "SELECT evidence_type FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s AND version=%s",
                        (ws, ev["configuration_id"], ev["version"]),
                    ).fetchone()
                    or {}
                ).get("evidence_type"),
            }
            for ev in d.pass_row["evaluator_versions"]
        ],
        "models": models,
        "prompts": m["trust_and_safety"]["prompts"],
        "provenance": {
            "manifest sha256": d.manifest_sha256,
            "suite sha256": m["suite"]["suite_sha256"],
            "case ids sha256": m["data_plan"]["case_ids_sha256"],
            "episodes": ", ".join(f"{k} {v}" for k, v in sorted(counts.items())),
            "scoring pass": f"{d.pass_row['pass']} ({d.pass_row['reason']})",
            "evaluator versions sha256": d.pass_row["evaluator_versions_sha256"],
            "how scores were reviewed": (
                "Automated scores kept; reviewed scores from SME decisions in ADI Forge: "
                + view["overview"]["review_sample"]["state"]
            ),
            "execution": m["note"],
            "limits": (
                "Evaluators: Python checks and Studio verifier blocks, with Promptfoo 0.125.1 as a scoring plug-in "
                "only (its red-team generator and grader are not used); Trust & Safety prompts from the generator "
                "recorded with the suite, graded by the local safety oracle; environment as recorded in the manifest."
            ),
        },
    }


# --- report revisions and PDF ----------------------------------------------------------------------------------------


def _revision(c, ws, d, view, actor):
    digest = report.view_sha(view)
    row = c.execute(
        "SELECT * FROM results.reports WHERE run_id=%s AND view_sha256=%s", (d.run["id"], digest)
    ).fetchone()
    if row:
        return row, False
    n = c.execute(
        "SELECT coalesce(max(revision),0)+1 n FROM results.reports WHERE run_id=%s", (d.run["id"],)
    ).fetchone()["n"]
    row = c.execute(
        "INSERT INTO results.reports(run_id,workspace_id,revision,pass_id,view,view_sha256,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (d.run["id"], ws, n, d.pass_row["id"], Jsonb(view), digest, actor.id),
    ).fetchone()
    return row, True


def _render_file(cmd, while_rendering=None):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    if executable := os.environ.get("RLGYM_PDF_EXECUTABLE"):
        env["RLGYM_PDF_EXECUTABLE"] = executable
    with subprocess.Popen(
        cmd,
        cwd=PDF_RENDERER.parent.parent,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env=env,
    ) as child:
        deadline = time.monotonic() + 120
        try:
            while time.monotonic() < deadline:
                if while_rendering:
                    while_rendering()
                try:
                    _, stderr = child.communicate(timeout=1)
                    return child.returncode, stderr
                except subprocess.TimeoutExpired:
                    continue
            raise GymError("VALIDATION_FAILED", "PDF rendering timed out")
        finally:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)


def _renderer_diagnostic(stderr):
    text = stderr.decode(errors="replace")
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    for directory in (str(PDF_RENDERER.parent.parent), str(Path.home())):
        text = text.replace(directory + "/", "")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    # Node often puts the actual error before a long stack trace.
    lines = [line for line in lines if line and not line.startswith("at ")]
    return " ".join(lines)[:1200]


def uc1_report_revision():
    # Include the PDF-only setting in the export identity so a new request cannot reuse a stale PDF.
    try:
        disabled = PDF_VERIFICATION_SETTING.read_text(encoding="utf-8").strip() == "0"
    except FileNotFoundError:
        disabled = False
    return UC1_REPORT_REVISION + ".without-verification" if disabled else UC1_REPORT_REVISION


def benchmark_view(d, export_scope="summary", *, report_presentation=False):
    """Return the exact immutable view shared by the API and PDF renderer."""
    from anvil.rlgym.results import efficiency, enterprise_view, governed, skills
    from anvil.rlgym.v3 import fault_receipts, owner_paid

    # Keep the original canonical view for already-sealed Gate 9 certificates.
    owner_report = report_presentation and str(d.manifest.get("suite", {}).get("id")) == owner_paid.SUITE_ID
    pass_report = report_presentation and report.is_uc1_pass_report(d.manifest)
    rows = benchmark.index(d)
    view = {
        "schema": "enterprise-report.v1",
        "presentation_revision": (
            uc1_report_revision() if pass_report
            else "enterprise-benchmark.v3" if owner_report else "enterprise-benchmark.v2"
        ),
        "agent_skills": skills.benchmark_profile(d),
        "scope": export_scope,
        "header": report.header(d, frozen_scoring_note=True),
        "benchmark": benchmark.scorecard(d, rows, case_range=owner_report),
        "skills": (d.pass_row.get("skill_profile") or {}).get("profile", {}),
        "criteria": {},
    }
    if cost_and_effort := efficiency.project(
        d.c, d.ws, d.run["id"], d.manifest, d.pass_row, summary=True
    ):
        view["efficiency"] = cost_and_effort
    for row in rows:
        for cid, verdict in row["criteria"].items():
            counts = view["criteria"].setdefault(cid, {"pass": 0})
            counts[verdict] = counts.get(verdict, 0) + 1
    if pass_report:
        view["pass_explanations"] = report.uc1_report_pass_explanations(d)
    if export_scope != "summary":
        selected, _ = benchmark.search(
            rows, d.models, state="unsuccessful" if export_scope == "failed" else "all"
        )
        view["details"] = benchmark.evidence(d, selected)
        if pass_report:
            report.uc1_add_pass_explanations(view["details"], view["pass_explanations"])
        for row in view["details"]:
            if scope_note := row.get("reporting_fixture_scope"):
                view["reporting_fixture_scope"] = scope_note
            for trace in row["traces"]:
                trace["call_count"] = len(trace.get("calls", []))
    from fastapi.encoders import jsonable_encoder

    if d.manifest.get("bundle_sha256") or d.manifest.get("effective_binding"):
        view["governed"] = governed.project(d)
        if mapping := view["governed"].get("failure_code_mapping"):
            view["header"]["failure_code_mapping"] = mapping
        if replay := view["governed"].get("record_set_replay"):
            view["header"]["record_set_replay"] = replay
        if review := view["governed"].get("review_evidence"):
            view["header"]["review_evidence"] = review
        if observed := governed.observed_skills(d, view["governed"]):
            view["agent_skills"] = observed
        if origins := d.manifest.get("case_origin_counts"):
            view["governed"]["case_origin_counts"] = origins
        if bundle_digest := d.manifest.get("bundle_sha256"):
            from anvil.rlgym.v3.compiled_bundle import review_tables, variant_counts

            activation = d.c.execute(
                """SELECT bundle_sha256,envelope,artifacts,receipt FROM catalog.compiled_bundles
                   WHERE workspace_id=%s AND bundle_sha256=%s AND template_id=%s AND version=%s""",
                (
                    d.ws,
                    bundle_digest,
                    d.manifest["template"]["id"],
                    d.manifest["template"]["version"],
                ),
            ).fetchone()
            variants = (
                variant_counts(review_tables(activation), d.manifest["data_plan"]["case_ids"])
                if activation
                else None
            )
            view["governed"]["variant_cohorts"] = (
                variants
                if variants is not None
                else governed.unavailable("No structured variant declaration is pinned to this run")
            )
    if control_summary := fault_receipts.synthetic_summary(d.manifest):
        view["synthetic_controls"] = control_summary
        if mapping := control_summary.get("failure_code_mapping"):
            view["header"].setdefault("failure_code_mapping", mapping)
    execution_notes = enterprise_view.execution_notes(d.manifest)
    if scripted := view["benchmark"].get("scripted_ledger"):
        view["header"]["scripted_e13"] = scripted
        if scripted["estimates"]:
            for estimate in scripted["estimates"]:
                qualifier = (
                    "approximate tokenizer" if estimate["approximate_tokenizer"] else "tokenizer"
                )
                execution_notes.append(
                    f"{estimate['label']}. USD {estimate['estimated_usd']:.8f} total, "
                    f"USD {estimate['usd_per_verified_success']:.8f} per verified success. "
                    f"{qualifier}: {estimate['tokenizer']}."
                )
        else:
            execution_notes.append("Scripted E13 unavailable. " + scripted["note"])
    view["presentation"] = enterprise_view.presentation(
        view,
        index=rows,
        safety=d.safety,
        trajectories=governed.trajectory_compliance(d, view.get("governed", {}))
        if view.get("governed")
        else {},
        approvals=enterprise_view.approval_notes(d.manifest),
        execution=execution_notes,
    )
    return jsonable_encoder(view)


def pilot_rollup(c, ws, run_ids):
    """Descriptive readback across explicit use-case runs on the same frozen model lineup."""
    from anvil.rlgym.results import enterprise_view

    require(
        2 <= len(run_ids) <= 40 and len(set(run_ids)) == len(run_ids),
        "VALIDATION_FAILED",
        "Supply distinct scoped pilot run IDs",
    )
    slices, sources, seen = [], [], set()
    shared = models = None
    for run_id in run_ids:
        d = report.Data(c, ws, run_id)
        require(
            d.run["state"] == "completed" and report.available(d.run, d.pass_row),
            "CONFLICT",
            "Every selected pilot run needs finalized scoring",
        )
        manifest = d.manifest
        scripted = (
            manifest.get("synthetic_control") is True
            and manifest.get("provider_mode") == "not_invoked"
        )
        pins = sorted(
            (
                row["system_id"],
                str(row["version"]),
                row.get("provider") or "",
                row.get("model_id") or "",
                row.get("config_sha256") or "",
            )
            for row in manifest["models"]
        )
        require(
            pins and (scripted or all(all(pin) for pin in pins)),
            "CONFLICT",
            "A pilot row lacks exact model pins",
        )
        scope = scripted, manifest["attempts"], pins
        require(
            shared is None or shared == scope,
            "CONFLICT",
            "Pilot runs require the same model version lineup, attempts and evidence scope",
        )
        shared = scope
        template = manifest.get("effective_binding", {}).get("template") or manifest["template"]
        family = template.get("key") or template.get("id")
        require(family and family not in seen, "CONFLICT", "Use each verified use-case slice once")
        seen.add(family)
        view = benchmark_view(d)
        presentation = view["presentation"]
        models = presentation["models"]
        cells = {
            row["id"]: row["cells"] for pillar in presentation["pillars"] for row in pillar["rows"]
        }
        repeat = cells.get(f"pass_all_{manifest['attempts']}") or cells["E01"]
        measured = {sid: row["value"] for sid, row in repeat.items() if row["status"] == "measured"}
        best = max(measured.values(), default=None)
        leaders = sorted(sid for sid, value in measured.items() if value == best)
        pvr = [
            cells["E05"][sid]["value"]
            for sid in leaders
            if cells["E05"][sid]["status"] == "measured"
        ]
        spend = [
            cell["numerator"] for cell in cells["E13"].values() if cell["status"] == "measured"
        ]
        assigned = sum(row["assigned"] for row in view["benchmark"]["outcomes"].values())
        rows = [
            {
                "system_id": sid,
                "composite": cells["composite"][sid]["value"],
                "pass_pct": repeat[sid]["value"],
            }
            for sid in repeat
        ]
        slices.append(
            {
                "use_case": family,
                "cases": view["header"]["cases"],
                "capability": manifest.get("primary_capability"),
                "leader": ", ".join(
                    next(m["name"] for m in models if m["system_id"] == sid) for sid in leaders
                )
                or None,
                "pass_pct": best,
                "pvr_pct": pvr[0] if len(pvr) == 1 else None,
                "average_cost_usd": round(sum(spend) / assigned, 8)
                if assigned and len(spend) == len(models)
                else None,
                "models": rows,
            }
        )
        sources.append(
            {
                "run_id": run_id,
                "manifest_sha256": d.manifest_sha256,
                "view_sha256": report.view_sha(view),
            }
        )
    view = {
        "schema_version": "adi.pilot-rollup.v1",
        "synthetic_control": shared[0],
        "attempts": shared[1],
        "models": models,
        "sources": sources,
        "use_case_slices": {"status": "measured", "rows": slices},
        "figures": [enterprise_view.capability_scatter(models, slices)],
    }
    return {"view": view, "view_sha256": report.view_sha(view)}


def render_pdf(
    c,
    ws,
    actor,
    run_id,
    export_scope="summary",
    *,
    pass_id=None,
    before_publish=None,
    while_rendering=None,
):
    if pass_id is None:
        actor.require_person()
    require(
        export_scope in {"summary", "failed", "all"}, "VALIDATION_FAILED", "Unknown appendix scope"
    )
    d = report.Data(c, ws, run_id, pass_id)
    require(
        report.available(d.run, d.pass_row),
        "CONFLICT",
        "Export PDF is available after the scoring pass finishes",
    )
    c.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"rlgym-pdf:{ws}:{run_id}",)
    )
    view = benchmark_view(d, export_scope, report_presentation=True)
    rev, _ = _revision(c, ws, d, view, actor)
    existing = c.execute(
        "SELECT * FROM results.report_renders WHERE run_id=%s AND revision=%s",
        (run_id, rev["revision"]),
    ).fetchone()
    if existing:
        if before_publish:
            before_publish()
        return _render_view(existing, rev)
    html = benchmark_pdf.render(
        view,
        {
            "revision": f"rep-{run_id}-r{rev['revision']}",
            "view_sha256": rev["view_sha256"],
            "under_verification": view["presentation_revision"] == UC1_REPORT_REVISION,
        },
    )
    node = shutil.which("node")
    require(node, "VALIDATION_FAILED", "Node.js is required to render the PDF")
    with tempfile.TemporaryDirectory(prefix="rlgym-report-") as tmp:
        src, out = os.path.join(tmp, "report.html"), os.path.join(tmp, "report.pdf")
        with open(src, "w", encoding="utf-8") as handle:
            handle.write(html)
        footer = f"{run_id} · rep-{run_id}-r{rev['revision']} · manifest {d.manifest_sha256}"
        returncode, stderr = _render_file(
            [node, str(PDF_RENDERER), src, out, footer],
            while_rendering,
        )
        if returncode != 0 or not os.path.exists(out):
            raise GymError(
                "VALIDATION_FAILED",
                "PDF rendering failed",
                {"stderr": _renderer_diagnostic(stderr)},
            )
        data = open(out, "rb").read()
    pages = len(re.findall(rb"/Type\s*/Page[^s]", data))
    require(pages > 0, "VALIDATION_FAILED", "The report PDF has no pages")
    if before_publish:
        before_publish()
    rel = f"{ws}/{run_id}/report-{run_id}-r{rev['revision']}-{hashlib.sha256(data).hexdigest()[:12]}.pdf"
    target = REPORT_ROOT / rel
    _write_once(target, data)
    row = c.execute(
        """INSERT INTO results.report_renders(run_id,revision,workspace_id,pdf_ref,pdf_sha256,pages,bytes,renderer,created_by)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (
            run_id,
            rev["revision"],
            ws,
            rel,
            hashlib.sha256(data).hexdigest(),
            pages,
            len(data),
            RENDERER,
            actor.id,
        ),
    ).fetchone()
    audit(
        c,
        ws,
        actor,
        "report.rendered",
        f"{run_id}:r{rev['revision']}",
        details={"pages": pages, "pdf_sha256": row["pdf_sha256"]},
    )
    emit(
        c,
        ws,
        "report.rendered",
        f"{run_id}:r{rev['revision']}",
        {"run_id": run_id, "revision": rev["revision"], "pages": pages},
    )
    return _render_view(row, rev)


def _render_view(row, rev):
    return {
        "run_id": row["run_id"],
        "revision": row["revision"],
        "label": f"rep-{row['run_id']}-r{row['revision']}",
        "pages": row["pages"],
        "bytes": row["bytes"],
        "pdf_sha256": row["pdf_sha256"],
        "view_sha256": rev["view_sha256"],
        "renderer": row["renderer"],
        "created_at": row["created_at"],
        "file_name": f"report-{row['run_id']}-r{row['revision']}.pdf",
    }


def renders(c, run_id):
    return [
        _render_view(r, {"view_sha256": r["view_sha256"]})
        for r in c.execute(
            """SELECT rr.*, r.view_sha256 FROM results.report_renders rr JOIN results.reports r USING (run_id, revision)
               WHERE rr.run_id=%s ORDER BY rr.revision DESC""",
            (run_id,),
        ).fetchall()
    ]


def pdf_bytes(c, ws, actor, run_id, revision):
    row = c.execute(
        "SELECT * FROM results.report_renders WHERE workspace_id=%s AND run_id=%s AND revision=%s",
        (ws, run_id, int(revision)),
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "No PDF for this revision")
    data = _read_checked(REPORT_ROOT, row["pdf_ref"], row["pdf_sha256"])
    audit(c, ws, actor, "report.downloaded", f"{run_id}:r{revision}")
    return data, f"report-{run_id}-r{revision}.pdf"


# --- diagnoses ------------------------------------------------------------------------------------------------------


def _episode(c, ws, episode_id):
    row = c.execute(
        """SELECT e.*, r.project_id, r.state run_state, m.manifest FROM runs.episodes e JOIN runs.runs r ON r.id=e.run_id
           JOIN runs.run_manifests m ON m.run_id=e.run_id WHERE e.workspace_id=%s AND e.id=%s""",
        (ws, episode_id),
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "Episode not found")
    return row


def _with_task_tags(c, e, edge):
    """Slice tags default to the episode's task (complexity, archetype from its authored package)."""
    edge = dict(edge or {})
    tags = dict(edge.get("slice_tags") or {})
    task = c.execute(
        "SELECT complexity, archetype FROM projects.task_imports WHERE id=%s",
        (e["task_import_id"],),
    ).fetchone()
    for key in ("complexity", "archetype"):
        if not tags.get(key) and task and task[key]:
            tags[key] = task[key]
    edge["slice_tags"] = tags
    return edge


def save_diagnosis(c, ws, actor, episode_id, body):
    _writer(actor)
    e = _episode(c, ws, episode_id)
    require(e["kind"] == "case", "VALIDATION_FAILED", "Diagnoses are for benchmark episodes")
    values = {}
    for field, allowed in FINDINGS.items():
        value = body.get(field, "unresolved")
        require(
            value in allowed,
            "VALIDATION_FAILED",
            f"{field} must be one of {', '.join(allowed)}",
            field=field,
        )
        values[field] = value
    items = body.get("evidence_items") or []
    require(
        isinstance(items, list) and set(items) <= set(EVIDENCE_ITEMS),
        "VALIDATION_FAILED",
        "Evidence items are K1-K4",
        field="evidence_items",
    )
    why = (body.get("why") or "").strip()
    require(len(why) <= 4000, "VALIDATION_FAILED", "Why is at most 4000 characters", field="why")
    if values["attributed_to"] != "unresolved" or values["evaluator_finding"] not in (
        "unresolved",
        "evaluator_correct",
    ):
        require(why, "VALIDATION_FAILED", "Say why the evidence supports the finding", field="why")
    row = c.execute(
        """INSERT INTO results.diagnoses(episode_id,workspace_id,task_finding,attributed_to,evaluator_finding,strength,evidence_items,why,saved_by)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (episode_id) DO UPDATE SET task_finding=EXCLUDED.task_finding, attributed_to=EXCLUDED.attributed_to,
             evaluator_finding=EXCLUDED.evaluator_finding, strength=EXCLUDED.strength, evidence_items=EXCLUDED.evidence_items,
             why=EXCLUDED.why, saved_by=EXCLUDED.saved_by, saved_at=now() RETURNING *""",
        (
            episode_id,
            ws,
            values["task_finding"],
            values["attributed_to"],
            values["evaluator_finding"],
            values["strength"],
            sorted(items),
            why,
            actor.id,
        ),
    ).fetchone()
    audit(c, ws, actor, "diagnosis.saved", episode_id, details=values)
    return row


def send_inbox(c, ws, actor, episode_id, body):
    """From a saved diagnosis: evaluator_defect (the S7 criterion must change) or new_case_kind."""
    _writer(actor)
    e = _episode(c, ws, episode_id)
    diag = c.execute(
        "SELECT * FROM results.diagnoses WHERE episode_id=%s", (episode_id,)
    ).fetchone()
    require(diag, "CONFLICT", "Save the diagnosis first")
    require(
        not diag["inbox_item_id"],
        "CONFLICT",
        "This diagnosis already sent an inbox item",
        item=diag["inbox_item_id"],
    )
    kind = body.get("kind")
    m = e["manifest"]
    evidence = {
        "run_id": e["run_id"],
        "episode_id": episode_id,
        "case_id": e["case_id"],
        "task": {"task_id": e["task_id"], "revision": e["task_revision"]},
        "diagnosis": {
            k: diag[k]
            for k in (
                "task_finding",
                "attributed_to",
                "evaluator_finding",
                "strength",
                "evidence_items",
                "why",
            )
        },
        "manifest_sha256": c.execute(
            "SELECT manifest_sha256 FROM runs.run_manifests WHERE run_id=%s", (e["run_id"],)
        ).fetchone()["manifest_sha256"],
    }
    base = {
        "template_id": m["template"]["id"],
        "version": m["template"]["version"],
        "project_id": e["project_id"],
        "evidence": evidence,
    }
    if kind == "evaluator_defect":
        require(
            diag["evaluator_finding"] == "criterion_defect",
            "VALIDATION_FAILED",
            "Only a criterion defect goes to Studio; a grader defect is a new RL Gym configuration version (Admin → Evaluators)",
        )
        criterion = body.get("criterion_id")
        ev = next((x for x in m["evaluators"] if x["criterion_id"] == criterion), None)
        require(
            ev,
            "VALIDATION_FAILED",
            "Choose the criterion whose definition must change",
            field="criterion_id",
        )
        open_item = c.execute(
            """SELECT id FROM catalog.inbox_items WHERE workspace_id=%s AND kind='evaluator_defect' AND evaluator_configuration=%s
               AND state NOT IN ('declined','closed','released')""",
            (ws, ev["configuration_id"]),
        ).fetchone()
        require(
            not open_item,
            "CONFLICT",
            "An item is already open for this criterion",
            item=open_item and open_item["id"],
        )
        item = inbox.create(
            c,
            ws,
            actor,
            {
                **base,
                "kind": "evaluator_defect",
                "criterion_text_must_change": True,
                "evaluator_configuration": ev["configuration_id"],
                "summary": body.get("summary")
                or f"Criterion {criterion} must change (from {episode_id})",
            },
        )
    elif kind == "new_case_kind":
        item = inbox.create(
            c,
            ws,
            actor,
            {
                **base,
                "kind": "new_case_kind",
                "summary": body.get("summary")
                or f"Case {e['case_id']} is a kind the template does not have",
                "edge_case": _with_task_tags(c, e, body.get("edge_case")),
            },
        )
    else:
        raise GymError(
            "VALIDATION_FAILED", "kind must be evaluator_defect or new_case_kind", {"field": "kind"}
        )
    c.execute(
        "UPDATE results.diagnoses SET inbox_item_id=%s WHERE episode_id=%s",
        (item["id"], episode_id),
    )
    return item


# --- packages -------------------------------------------------------------------------------------------------------


def create_package(c, ws, actor, body):
    from anvil.rlgym.results import efficiency

    _writer(actor)
    run_ids = sorted(set(body.get("run_ids") or []))
    require(run_ids, "VALIDATION_FAILED", "Choose at least one completed run", field="run_ids")
    runs = []
    for run_id in run_ids:
        d, view = report.build(c, ws, run_id)
        require(
            d.run["state"] == "completed",
            "VALIDATION_FAILED",
            f"{run_id} is {d.run['state']}; only completed runs are packaged",
        )
        rev = c.execute(
            """SELECT r.* FROM results.report_jobs j
               JOIN results.reports r ON r.workspace_id=j.workspace_id AND r.run_id=j.run_id AND r.revision=j.revision
               WHERE j.workspace_id=%s AND j.run_id=%s AND j.pass_id=%s AND j.scope='summary' AND j.state='done'""",
            (ws, run_id, d.pass_row["id"]),
        ).fetchone()
        if rev is None:
            rev, _ = _revision(c, ws, d, view, actor)
        render = c.execute(
            "SELECT pdf_sha256, pages FROM results.report_renders WHERE run_id=%s AND revision=%s",
            (run_id, rev["revision"]),
        ).fetchone()
        runs.append(
            {
                "run_id": run_id,
                "name": d.run["name"],
                "manifest_sha256": d.manifest_sha256,
                "manifest": d.manifest,
                "scoring_pass": {
                    "pass": d.pass_row["pass"],
                    "reason": d.pass_row["reason"],
                    "evaluator_versions_sha256": d.pass_row["evaluator_versions_sha256"],
                },
                "score_cards": view["overview"]["cards"],
                **(
                    {"efficiency": efficiency.project(c, ws, run_id, d.manifest, d.pass_row)}
                    if efficiency.enabled(d.manifest)
                    else {}
                ),
                "report": {
                    "revision": rev["revision"],
                    "view_sha256": rev["view_sha256"],
                    "pdf": render,
                },
            }
        )
    contents = {
        "schema": "rlgym.package.v1",
        "runs": runs,
        "data_card": {
            "data": "Synthetic Golden KYC V8 cases (synthetic-kyc-cases@1.0.0); no personal data",
            "agents": "Controlled mock agents (predetermined behaviour profiles); synthetic results, not model performance",
            "scoring": "Automated scoring passes from sealed evidence; no SME review in this package",
            "limits": (
                "Local build; Python checks and Studio verifier blocks, with Promptfoo 0.125.1 as a scoring "
                "plug-in only (red-team generator and grader not used)"
            ),
        },
    }
    raw = json.dumps(contents, sort_keys=True, separators=(",", ":"), default=str).encode()
    package_id = new_id("pkg-")
    rel = f"{ws}/{package_id}-{hashlib.sha256(raw).hexdigest()[:12]}.json"
    _write_once(PACKAGE_ROOT / rel, raw)
    digest = hashlib.sha256(raw).hexdigest()
    summary = {
        "run_ids": run_ids,
        "runs": [{k: r[k] for k in ("run_id", "manifest_sha256", "report")} for r in runs],
    }
    c.execute(
        "INSERT INTO results.packages(id,workspace_id,run_ids,contents,package_ref,package_sha256,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (package_id, ws, run_ids, Jsonb(summary), rel, digest, actor.id),
    )
    audit(
        c, ws, actor, "package.created", package_id, details={"run_ids": run_ids, "sha256": digest}
    )
    emit(
        c,
        ws,
        "package.created",
        package_id,
        {"id": package_id, "run_ids": run_ids, "sha256": digest},
    )
    return {
        "id": package_id,
        "run_ids": run_ids,
        "package_sha256": digest,
        "bytes": len(raw),
        "file_name": f"{package_id}.json",
    }


def package_bytes(c, ws, actor, package_id):
    row = c.execute(
        "SELECT * FROM results.packages WHERE workspace_id=%s AND id=%s", (ws, package_id)
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "Package not found")
    data = _read_checked(PACKAGE_ROOT, row["package_ref"], row["package_sha256"])
    audit(c, ws, actor, "package.downloaded", package_id)
    return data, f"{package_id}.json"


def list_packages(c, ws):
    return c.execute(
        "SELECT id, run_ids, package_sha256, created_by, created_at FROM results.packages WHERE workspace_id=%s ORDER BY created_at DESC",
        (ws,),
    ).fetchall()


def view_digest(view):
    return sha(view)
