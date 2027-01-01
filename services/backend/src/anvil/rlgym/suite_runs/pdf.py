"""The report's PDF: the same view as the screen, in the same order, printed by the RL Gym's existing headless
Chromium renderer (scripts/render-report-pdf.mjs). No script and no network in the page."""

import hashlib
import tempfile
from pathlib import Path

from anvil.rlgym.common import GymError, require
from anvil.rlgym.results import pdf as look
from anvil.rlgym.results import trace_report
from anvil.rlgym.suite_runs import report

e = look.e
CSS = (
    look.CSS
    + """
.line { margin: 2px 0 6px; }
.chart .row { display: flex; align-items: center; gap: 4px; margin: 1px 0; }
.chart .name { width: 170px; }
.chart .track { flex: 1; background: #f4f6f8; }
.synthetic { background: #fff8e1; border: 1px solid #f0d78c; padding: 4px 6px; margin: 4px 0; }
.judge-calibration th { overflow-wrap: anywhere; }
"""
)


def _rows(rows):
    body = "".join(f"<tr><th>{e(name)}</th><td>{e(value)}</td></tr>" for name, value in rows)
    return f"<table><tbody>{body}</tbody></table>"


def _chart(chart):
    data = chart["data"]
    if not data["rows"]:
        return f'<div class="chart"><h3>{e(chart["title"])}</h3><p class="muted">Nothing to draw.</p></div>'
    values = [v for s in data["series"] for v in s["values"] if v is not None]
    top = data.get("to") or max(values + [1])
    unit = data.get("unit", "")
    out = [f'<div class="chart"><h3>{e(chart["title"])}</h3>']
    for index, name in enumerate(data["rows"]):
        for k, series in enumerate(data["series"]):
            value = series["values"][index]
            width = 0 if value is None else max(0, min(100, 100 * value / top))
            label = f"{name} · {series['name']}" if len(data["series"]) > 1 else name
            out.append(
                f'<div class="row"><span class="name muted">{e(label)}</span><div class="track">'
                f'<div class="bar {look.ALT[k % 5]}" style="width:{width:.1f}%"></div></div>'
                f"<span>{e(value)}{e(unit)}</span></div>"
            )
    out.append("</div>")
    return "".join(out)


def _table(table):
    return look.table(table["head"], [[e(cell) for cell in row] for row in table["rows"]])


def html(view):
    """The whole report as one HTML page, drawn from the view in `view["order"]`."""
    parts = [f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>"]
    parts.append(
        f'<section class="cover"><div class="brand"><img src="{look._logo_uri()}" alt=""></div>'
        f"<h1>Benchmark report · run {e(view['run']['number'])}</h1>"
        f'<p class="muted">Project {e(view["run"]["project_id"])} · grading version '
        f"{e(view['run']['grading_version'])}</p>"
        + (
            '<p class="synthetic">Mock model: these results are synthetic. They prove the grading and the report, '
            "not a model's performance.</p>"
            if view["run"].get("synthetic")
            else ""
        )
        + "</section>"
    )
    tabs = {tab["id"]: tab for tab in view["tabs"]}
    for key in view["order"]:
        if key in ("setup", "soundness"):
            block = view[key]
            parts.append(f"<section><h2>{e(block['title'])}</h2>{_rows(block['rows'])}</section>")
        elif key == "judge_calibration":
            block = view[key]
            rows = _rows(block["rows"]) if block["rows"] else ""
            parts.append(
                f'<section class="judge-calibration"><h2>{e(block["title"])}</h2>'
                f'<p class="line">{e(block["line"])}</p>{rows}</section>'
            )
        elif key == "findings":
            block = view["findings"]
            items = "".join(
                f"<li>{e(item['text'])} <span class='muted'>(opens {e(item['opens'])})</span></li>"
                for item in block["items"]
            )
            body = (
                f"<ul>{items}</ul><p class='muted'>{e(block['label'])}</p>"
                if block["items"]
                else f"<p class='muted'>{e(findings_note(block))}</p>"
            )
            parts.append(f"<section><h2>{e(block['title'])}</h2>{body}</section>")
        elif key == "headline":
            block = view["headline"]
            parts.append(
                f"<section><h2>{e(block['title'])}</h2><p class='line'>{e(block['covers'])}</p>"
                + look.table(
                    ["Figure", "Count", "Automatic", "Reviewed"],
                    [[e(c) for c in row] for row in block["cards"]],
                )
                + "<p class='muted'>Reviewed figures: the same measures on the cases still standing "
                f"({e(block['reviewed']['set_aside'])} set aside).</p></section>"
            )
        else:
            tab = tabs[key]
            parts.append(
                f"<section><h2>{e(tab['title'])}</h2><p class='line'>{e(tab['line'])}</p>"
                + _chart(tab["chart"])
                + _table(tab["table"])
                + (f"<h3>{e(tab['judgment']['title'])}</h3>" + _table(tab["judgment"]["table"])
                   if tab.get("judgment") else "")
                + _safety(tab.get("safety"))
                + trace_report.html_blocks(tab)
                + "</section>"
            )
    parts.append("</body></html>")
    return "".join(parts)


def _safety(block):
    """The Trust & Safety part of Failures and evidence, as on screen: its line, then its table."""
    if not block:
        return ""
    table = _table(block["table"]) if block["table"]["rows"] else ""
    return f"<h3>{e(block['title'])}</h3><p class='line'>{e(block['line'])}</p>{table}"


def findings_note(block):
    """What the findings block says when it holds no finding: not written, failed, or every finding left out."""
    if block.get("error"):
        return block["error"]
    if block.get("left_out"):
        return (
            f"No finding passed the checks: {len(block['left_out'])} left out because a number was not in "
            "the tables or no figure was named."
        )
    return "Key findings are written with the report."


def headings(view):
    """The section titles in printed order (the screen shows the same order)."""
    tabs = {tab["id"]: tab["title"] for tab in view["tabs"]}
    return [
        view[key]["title"]
        if key in view and isinstance(view[key], dict) and "title" in view[key]
        else tabs[key]
        for key in view["order"]
    ]


def render(ctx, run_id, revision):
    """Print a stored report revision to PDF once and keep it with the revision."""
    from anvil.rlgym.results.service import PDF_RENDERER, _render_file, _renderer_diagnostic

    ctx.actor.require_person()
    row = ctx.c.execute(
        "SELECT * FROM results.v4_reports WHERE workspace_id=%s AND run_id=%s AND revision=%s",
        (ctx.ws, run_id, revision),
    ).fetchone()
    require(row, "NOT_FOUND", "No such report revision")
    if row["pdf_sha256"]:
        return {"revision": revision, "pdf_sha256": row["pdf_sha256"]}
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder, "report.html"), Path(folder, "report.pdf")
        source.write_text(html(row["view"]), encoding="utf-8")
        footer = f"{look.RUNNING_HEADER} · run {row['view']['run']['number']} · report revision {revision}"
        code, stderr = _render_file(["node", str(PDF_RENDERER), str(source), str(target), footer])
        if code or not target.exists():
            raise GymError(
                "VALIDATION_FAILED", "The PDF could not be printed: " + _renderer_diagnostic(stderr)
            )
        data = target.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    ctx.c.execute(
        "UPDATE results.v4_reports SET pdf=%s,pdf_sha256=%s WHERE id=%s", (data, digest, row["id"])
    )
    return {"revision": revision, "pdf_sha256": digest}


def _cases_html(c, run_id):
    """Every graded case of the run: its attempt, result and score, and each step's result with its reason."""
    from anvil.rlgym.suite_runs import service

    gradings = service.latest_gradings(c, run_id)
    rows = service.step_rows(c, [g["id"] for g in gradings])
    by = {}
    for r in rows:
        by.setdefault(r["grading_id"], []).append(r)
    out = ['<section class="page"><h2>Every case</h2>']
    for g in sorted(gradings, key=lambda x: (x["case_kind"], x["case_id"], x["attempt"])):
        o = g["outcome"]
        head = (f"{g['case_id']} · {g['case_kind']} · attempt {g['attempt']} · "
                + ("passed" if o.get("passed") else "not passed")
                + (f" · score {o['score']:.2f}" if isinstance(o.get("score"), int | float) else ""))
        steps = "".join(
            f"<tr><th>{e(r['step'])}</th><td>{'passed' if r['passed'] else 'failed'}</td><td>{e(r['reason'] or '')}</td></tr>"
            for r in by.get(g["id"], []))
        out.append(f"<h3>{e(head)}</h3><table><tbody>{steps}</tbody></table>")
    out.append("</section>")
    return "".join(out)


def detailed_bytes(ctx, run_id, revision):
    """The detailed report (owner, 1 Jan 2027): the stored report revision followed by every case, printed on request
    by the same renderer. Nothing is stored; the standard PDF stays as it is."""
    from anvil.rlgym.results.service import PDF_RENDERER, _render_file, _renderer_diagnostic

    row = ctx.c.execute(
        "SELECT view FROM results.v4_reports WHERE workspace_id=%s AND run_id=%s AND revision=%s",
        (ctx.ws, run_id, revision),
    ).fetchone()
    require(row, "NOT_FOUND", "No such report revision")
    page = html(row["view"]).replace("</body>", _cases_html(ctx.c, run_id) + "</body>")
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder, "report.html"), Path(folder, "report.pdf")
        source.write_text(page, encoding="utf-8")
        footer = f"{look.RUNNING_HEADER} · run {row['view']['run']['number']} · detailed report · revision {revision}"
        code, stderr = _render_file(["node", str(PDF_RENDERER), str(source), str(target), footer])
        if code or not target.exists():
            raise GymError("VALIDATION_FAILED", "The PDF could not be printed: " + _renderer_diagnostic(stderr))
        data = target.read_bytes()
    return data, f"benchmark-run-{row['view']['run']['number']}-r{revision}-detailed.pdf"


def pdf_bytes(ctx, run_id, revision):
    row = ctx.c.execute(
        "SELECT pdf,view FROM results.v4_reports WHERE workspace_id=%s AND run_id=%s AND revision=%s",
        (ctx.ws, run_id, revision),
    ).fetchone()
    require(row and row["pdf"], "NOT_FOUND", "This report revision has no PDF yet")
    return bytes(row["pdf"]), f"benchmark-run-{row['view']['run']['number']}-r{revision}.pdf"


assert report.SECTIONS[0] == "setup"
