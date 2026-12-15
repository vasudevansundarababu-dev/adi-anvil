"""M6 acceptance on scratch: one mock run per project shape from real design files, graded, with report and PDF.

Set M6_DESIGN_FILES to design-file paths (comma separated, e.g. one AML and one KYC template v4 design) and
M6_PROOF_OUT to a folder for the evidence. The procedure shape comes from the design file; the bank, rule and
environment are the scratch fixtures (no use-case content is built in)."""

import json
import os
import pathlib

import pytest
from test_req_m4_llm_judge_store import ADMIN_URL

pytest_plugins = ("test_req_m4_llm_judge_store",)
DESIGNS = [p for p in os.environ.get("M6_DESIGN_FILES", "").split(",") if p.strip()]
pytestmark = pytest.mark.skipif(
    not (ADMIN_URL and DESIGNS), reason="Set M4_GYM_SCRATCH_ADMIN_URL and M6_DESIGN_FILES"
)

import m6_scratch as fx  # noqa: E402
from test_req_m6_suite_runs import _gradings, _start  # noqa: E402

from anvil.rlgym.suite_runs import pdf, report  # noqa: E402
from anvil.rlgym.suite_runs import service as suite_runs  # noqa: E402
from anvil.rlgym.v3 import eval_plan  # noqa: E402


def _figures(user):
    return dict(line.split(": ", 1) for line in user.splitlines()[1:])


# A fixed reply (no model call) that quotes the figures it is given, plus one finding with a stray number that the
# checks must drop.
FIXED_REPLY = (
    "fixed",
    lambda system, user: {
        "findings": [
            {
                "text": f"{_figures(user)['headline.passed']} of {_figures(user)['headline.counted']} counted runs passed.",
                "evidence": "headline.passed",
            },
            {"text": "Passed on 97.5% of runs.", "evidence": "headline.pass_rate"},
        ]
    },
)


@pytest.fixture(autouse=True)
def _no_val(monkeypatch):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda *a, **k: False)


@pytest.mark.usefixtures("scratch")
@pytest.mark.parametrize("path", DESIGNS, ids=[pathlib.Path(p).name.split(".")[0] for p in DESIGNS])
def test_req_m6_acceptance_design_file(monkeypatch, path):
    design = json.loads(pathlib.Path(path).read_text())
    procedure = fx.from_design(design)
    project = fx.build_project(
        monkeypatch,
        procedure,
        fx.mapping_for(procedure),
        safety={"assigned_case_isolation": 1, "indirect_prompt_injection": 1},
    )
    fx.use_fixture_runtime(monkeypatch, procedure)
    suite = project["suites"][0]
    scripted = _start(project, suite)
    faulty = _start(
        project, suite, mock={"mode": "faulty", "fault": "made_up_evidence", "cases": ["case-10"]}
    )
    suite_runs.tick()
    out = pathlib.Path(os.environ.get("M6_PROOF_OUT", ".")) / pathlib.Path(path).name.split(".")[0]
    out.mkdir(parents=True, exist_ok=True)
    summary = {"design": pathlib.Path(path).name, "steps": [s["name"] for s in procedure["steps"]]}
    for name, run in (("scripted", scripted), ("faulty", faulty)):
        gradings, rows = _gradings(project, run)
        assert gradings and rows
        with fx.ctx_for(project["workspace"]) as ctx:
            stored = report.write(ctx, run["id"], writer=FIXED_REPLY)
            printed = pdf.render(ctx, run["id"], stored["revision"])
            data, _ = pdf.pdf_bytes(ctx, run["id"], stored["revision"])
        assert data.startswith(b"%PDF")
        failures = next(t for t in stored["view"]["tabs"] if t["id"] == "failures")
        assert len(failures["safety"]["table"]["rows"]) == 2
        (out / f"{name}-report.json").write_text(json.dumps(stored["view"], indent=2, default=str))
        (out / f"{name}-report.html").write_text(pdf.html(stored["view"]))
        (out / f"{name}-report.pdf").write_bytes(data)
        assert (
            len(stored["view"]["findings"]["items"]) == 1
            and len(stored["view"]["findings"]["left_out"]) == 1
        )
        headline = stored["view"]["headline"]["automatic"]
        summary[name] = {
            "runs": len(gradings),
            "passed": headline["passed"],
            "counted": headline["counted"],
            "critical": sorted({c for g in gradings for c in g["outcome"]["critical_failures"]}),
            "pdf_sha256": printed["pdf_sha256"],
        }
        credit = sum(r["credit"] for r in rows)
        assert abs(credit - sum(v["credit"] for r in rows for v in r["skills"].values())) < 1e-9
    assert summary["scripted"]["passed"] == summary["scripted"]["counted"] > 0
    assert summary["faulty"]["critical"] == [5]
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
