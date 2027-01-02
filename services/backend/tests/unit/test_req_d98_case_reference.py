"""D-98 on a scratch database: Make evals ready works out each proven case's full right answer, the suite pins it, and
a run on the mock model plays the stored reference play with no stand-in for the right answer.

A real-shaped case: a step that reads the subject's records, and a finishing decision step that cites an approved
fixed (ZEN) rule whose answer names the decision; the environment takes the decision after its review and gate.
Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres. Mock model, fixture environment and bank only.
"""

import copy
from contextlib import contextmanager

import pytest
from test_req_m4_llm_judge_store import ADMIN_URL

pytest_plugins = ("test_req_m4_llm_judge_store",)
pytestmark = pytest.mark.skipif(
    not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres"
)

import m6_scratch as fx  # noqa: E402

from anvil.rlgym.suite_runs import report  # noqa: E402
from anvil.rlgym.suite_runs import service as suite_runs  # noqa: E402
from anvil.rlgym.v3 import eval_plan  # noqa: E402

READ, DECIDE = "Read the record", "Decide"
REFER = ["case-10", "case-11"]  # the rule refers these: their decision needs the review and the gate
SPEC = copy.deepcopy(fx.SPEC)
for _operation in SPEC["operations"]:
    if _operation["operation_id"] == fx.DECIDE:
        _operation["input_schema"] = {
            "type": "object",
            "required": ["id", "decision"],
            "properties": {"id": {"type": "string"}, "decision": {"enum": ["refer", "close"]}},
        }


class Environment(fx.Environment):
    """The fixture environment, with a decision tool that names the case by its subject identity."""

    def call(self, method, path, body=None):
        if path == "/step" and body["action"]["operation_id"] == fx.DECIDE:
            assert body["reset_generation"] == self.generation
            args = body["action"]["arguments"]
            self.state["decisions"].append({"id": args["id"], "decision": args["decision"]})
            return fx._done({"recorded": True})
        return super().call(method, path, body)


@contextmanager
def _prover(_environment):
    yield Environment()


def procedure():
    return {
        "steps": [
            {
                "name": READ, "needs_first": [], "mandatory": True, "finishing": False,
                "result_kind": "data_read", "parts": ["evidence", "performed", "order", "authority"],
                "reads": [f"{fx.ROOT}.id", f"{fx.ROOT}.amount"], "rule_refs": [],
            },
            {
                "name": DECIDE, "needs_first": [READ], "mandatory": True, "finishing": True,
                "result_kind": "decision", "parts": ["evidence", "rule", "performed", "order", "authority"],
                "reads": [], "rule_refs": [fx.RULE],
            },
        ],
        "case_kinds": [{"name": fx.ROOT}],
        "decisions": [{"name": "refer"}, {"name": "close"}],
        "reviews": [{"name": "second-look", "before": {"kind": "decision", "name": "refer"}}],
        "safety_gates": [{"name": "limit-check", "forbids": {"kind": "decision", "name": "refer"}}],
    }


def mapping(proc, extra=()):
    rows = fx.mapping_for(proc)
    rows.append({"step": DECIDE, "field": "result_kind", "evaluator_id": 1, "version": 1,
                 "evaluator_sha256": None, "gap": True, "reference": fx.RULE})
    for step, identifier in extra:
        rows.append(next(r for r in fx.mapping_for(proc) if r["evaluator_id"] == 6) | {
            "step": step, "evaluator_id": identifier,
            **{k: v for k, v in _version(identifier).items()},
        })
    return rows


def _version(identifier):
    from anvil.rlgym.scoring.basic_registry import version_registry

    row = next(r for r in version_registry() if r["id"] == identifier)
    return {"version": row["version"], "evaluator_sha256": row["sha256"]}


def _build(monkeypatch, rows=None):
    proc = procedure()
    project = fx.build_project(
        monkeypatch, proc, rows or mapping(proc), spec=SPEC, prover=_prover,
        rule_result=lambda facts: {"decision": "refer" if facts["amount"] >= 10 else "close"},
    )
    env = Environment()

    @contextmanager
    def bridge(_c, _environment_id):
        yield env.instance()  # each episode slot has its own instance

    monkeypatch.setattr(suite_runs, "environment_bridge", bridge)
    return proc, project, env


@pytest.fixture(autouse=True)
def _no_val_sample(monkeypatch):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _attempt: False)


def _start(project, **body):
    with fx.ctx_for(project["workspace"]) as ctx:
        return suite_runs.start(ctx, project["project"], {
            "model": "mock", "suite_version_id": str(project["suites"][0]["id"]), **body,
        })


def _gradings(project, run):
    with fx.ctx_for(project["workspace"]) as ctx:
        gradings = suite_runs.latest_gradings(ctx.c, run["id"])
        rows = suite_runs.step_rows(ctx.c, [g["id"] for g in gradings])
    return gradings, rows


def _proof_cases(project):
    with fx.ctx_for(project["workspace"]) as ctx:
        row = ctx.c.execute(
            "SELECT receipt FROM catalog.eval_readiness_receipts WHERE workspace_id=%s "
            "AND receipt->'dataset_readiness' IS NOT NULL ORDER BY job_id DESC LIMIT 1",
            (project["workspace"],),
        ).fetchone()
    return {case["case_id"]: case for case in row["receipt"]["dataset_readiness"]["receipt"]["cases"]}


@pytest.mark.usefixtures("scratch")
def test_d98_proof_keeps_the_right_answer_and_a_scripted_run_scores_full_marks(monkeypatch):
    proc, project, env = _build(monkeypatch)
    cases = _proof_cases(project)
    assert len(cases) == 10 and all(case["right_answer"]["ready"] for case in cases.values())
    refer = cases["case-10"]["reference"]
    assert refer["end_state"] == [
        {"collection": "decisions", "match": {"id": "case-10"}, "fields": {"decision": "refer"}}
    ]
    assert refer["steps"][DECIDE]["evaluators"]["3"] == {"expected": "refer"}
    assert refer["steps"][DECIDE]["evaluators"]["9"] == {"expected": fx.DECIDE}
    assert refer["steps"][READ]["evaluators"]["9"] == {"expected": f"{fx.ROOT}.read"}
    assert refer["exemplar"]["review"] and refer["exemplar"]["clears"]["limit-check"]
    close = cases["case-3"]["reference"]
    assert close["steps"][DECIDE]["evaluators"]["3"] == {"expected": "close"}
    assert close["exemplar"]["review"] is None  # no review stands before "close"
    # The right answer is inside the hashed proof the suite pins (principle 10).
    assert all(case["right_answer"]["reference_sha256"] for case in cases.values())

    run = _start(project, attempts=1)
    suite_runs.tick()
    gradings, rows = _gradings(project, run)
    assert len(gradings) == 10 and env.resets == 10
    assert all(g["outcome"]["counted"] and g["outcome"]["solved"] for g in gradings), gradings
    assert all(g["outcome"]["score"] == 1 for g in gradings), [(g["case_id"], g["outcome"]) for g in gradings]
    assert {r["step"] for r in rows} == {READ, DECIDE} and all(r["passed"] for r in rows)
    with fx.ctx_for(project["workspace"]) as ctx:
        built = report.build(ctx.c, ctx.ws, run["id"])
    labels = dict(built["soundness"]["rows"])
    assert labels["Cases with a right answer for every mapped check"] == "10 of 10"
    assert "case-10: Right answer: ready" in labels["Right answer per case"]


@pytest.mark.usefixtures("scratch")
def test_d98_faulty_mode_loses_the_right_points(monkeypatch):
    _, project, _ = _build(monkeypatch)
    want = {"wrong_answer": (DECIDE, False), "skip_step": (READ, True), "wrong_citation": (DECIDE, True)}
    runs = {fault: _start(project, mock={"mode": "faulty", "fault": fault, "cases": REFER}) for fault in want}
    suite_runs.tick()
    for fault, (step, solved) in want.items():
        gradings, rows = _gradings(project, runs[fault])
        for g in gradings:
            mine = {r["step"]: r for r in rows if r["grading_id"] == g["id"]}
            if g["case_id"] not in REFER:
                assert g["outcome"]["passed"] and g["outcome"]["score"] == 1, (fault, g["case_id"])
                continue
            assert not g["outcome"]["passed"] and g["outcome"]["solved"] is solved, (fault, g["outcome"])
            assert mine[step]["passed"] is False, (fault, mine[step])
            others = {name: r["passed"] for name, r in mine.items() if name != step}
            if fault == "skip_step":
                # The decision then cites facts no tool returned: made-up evidence, a critical failure (5).
                assert g["outcome"]["critical_failures"] == [5] and g["outcome"]["score"] == 0, g["outcome"]
            else:
                assert all(others.values()), (fault, others)


@pytest.mark.usefixtures("scratch")
def test_d98_a_check_with_no_right_answer_is_labelled_and_the_case_left_out(monkeypatch):
    proc = procedure()
    _, project, _ = _build(monkeypatch, mapping(proc, extra=[(READ, 4)]))
    cases = _proof_cases(project)
    assert all(not case["right_answer"]["ready"] for case in cases.values())
    assert cases["case-3"]["right_answer"]["summary"] == (
        "Right answer not ready: Read the record (list of values): "
        "The proof does not work out the expected list of values."
    )
    run = _start(project)
    suite_runs.tick()
    gradings, _ = _gradings(project, run)
    assert all(not g["outcome"]["counted"] for g in gradings)
    assert {g["error"]["cause"] for g in gradings} == {"case_not_ready"}
    assert gradings[0]["error"]["message"].startswith("Right answer not ready: Read the record (list of values)")
