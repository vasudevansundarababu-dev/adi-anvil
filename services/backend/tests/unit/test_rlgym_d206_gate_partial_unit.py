"""D-206 (owner, 30 Nov 2026, on the run-0256 report's question "Is a partial on a gate criterion meant to fail the whole
case?": "No, only a fail"): a gate criterion fails the case only on "fail". A partial earns its partial points and counts
toward the threshold as usual. Invented evidence (a critical verdict) and S7's critical criteria fail the case as
before. Every scoring pass records its gate rule (migration 087): a pass from before D-206 keeps the rule it was scored
with, in its scores and in its report. The real score_case runs here, with its database, graders and judge stubbed;
synthetic criteria only."""

import pytest

from anvil.rlgym.common import sha
from anvil.rlgym.results import report
from anvil.rlgym.scoring import rationale_judge, s7
from anvil.rlgym.scoring import service as scoring

# Ten criteria of 5 points, pass at 42 of 50 (84%): one partial (2 of 5) leaves 47, one fail leaves 45. Either is
# above the threshold, so only the gate rule decides.
RULE = "5 points for pass, 2 points for partial, 0 points for fail. Maximum 50 points. The pass threshold is 42."
CRITERIA = [f"C{i:02d}" for i in range(1, 11)]
GATE = "C01"
REFERENCE = {"case_id": "case-1", "expected": "synthetic"}


def _profile(critical=()):
    prof, why = s7.profile(
        {
            "criteria": [
                {"id": cid, "weight": 5, **({"critical": True} if cid in critical else {})}
                for cid in CRITERIA
            ],
            "scoringRule": RULE,
        }
    )
    assert why is None
    return prof


class Cursor:
    """The reference read and every write score_case makes."""

    def __init__(self):
        self.receipts, self.scores = {}, []

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        if text.startswith("SELECT * FROM scoring.case_references"):
            row = {"reference": REFERENCE, "reference_sha256": sha(REFERENCE)}
            return type("R", (), {"fetchone": staticmethod(lambda: row)})
        if text.startswith("INSERT INTO scoring.criterion_receipts"):
            self.receipts[params[3]] = {
                "verdict": params[6],
                "points": params[7],
                "weight": params[8],
            }
        elif text.startswith("INSERT INTO scoring.episode_scores"):
            self.scores.append({"score": params[3], "passed": params[4], "failed": params[6]})
        return type("R", (), {"fetchone": staticmethod(lambda: None)})


def score(monkeypatch, verdicts, gate_rule=scoring.GATE_FAIL_ONLY, critical=(), invented=()):
    """Score one synthetic episode whose criteria get `verdicts` ({criterion: verdict}, the rest pass)."""
    evaluators = [
        {
            "criterion_id": cid,
            "configuration_id": f"cfg-{cid}",
            "version": 1,
            "weight": 5,
            "is_gate": cid == GATE,
        }
        for cid in CRITERIA
    ]
    configs = [
        (
            ev,
            {
                "framework_id": "fw",
                "runtime_id": "rt",
                "installed_locally": True,
                "framework_state": "ready",
                "config": {"runner": "synthetic"},
                "config_sha256": "c" * 64,
                "evidence_type": "final_output",
            },
        )
        for ev in evaluators
    ]
    monkeypatch.setattr(scoring, "read_sealed", lambda sealed: {"final_output": {"decision": "x"}})
    monkeypatch.setattr(scoring.final_reader, "scored_bundle", lambda bundle, manifest: bundle)
    monkeypatch.setattr(scoring, "verifier_context", lambda *a: None)
    monkeypatch.setattr(scoring, "_configs", lambda c, ws, versions: configs)
    monkeypatch.setattr(scoring, "judgment_results", lambda *a, **k: {})
    monkeypatch.setattr(rationale_judge, "scorer_call", lambda *a, **k: None)
    monkeypatch.setattr(
        scoring.sandbox,
        "run_batch",
        lambda framework, cfgs, evidence, reference, extras=None: [
            {
                "verdict": verdicts.get(ev["criterion_id"], "pass"),
                "points": None,
                "detail": [],
                **({"critical": True} if ev["criterion_id"] in invented else {}),
            }
            for ev in evaluators
        ],
    )
    manifest = {
        "tasks": [{"task_id": "T1", "revision": 1, "scoring": _profile(critical)}],
        "template": {"pass_mark": 84},
        "environment": {"version_id": "env@1"},
    }
    episode = {
        "id": "ep-1",
        "task_id": "T1",
        "task_revision": 1,
        "case_id": "case-1",
        "run_id": "run-x",
    }
    pass_row = {
        "id": "pass-1",
        "evaluator_versions": evaluators,
        "draft": None,
        **({"gate_rule": gate_rule} if gate_rule else {}),
    }
    c = Cursor()
    out = scoring.score_case(
        c,
        "ws",
        episode,
        pass_row,
        manifest,
        {"bundle_ref": "local-evidence://x", "sealed_sha256": "e" * 64},
    )
    assert c.scores[-1]["passed"] == out["passed"]
    return out, c


def test_a_gate_partial_with_a_high_total_passes(monkeypatch):
    out, c = score(monkeypatch, {GATE: "partial"})
    assert out["passed"] is True and out["score"] == 94.0
    # The partial earns its partial points (2 of 5) and is still listed as not passed.
    assert c.receipts[GATE] == {"verdict": "partial", "points": 0.4, "weight": 5.0}
    assert out["failed"] == [GATE]


def test_a_gate_partial_counts_toward_the_threshold_as_usual(monkeypatch):
    # 7 passes (35) and three partials (6) make 41 of 50, under the 42 threshold: failed on points, not on the gate.
    out, _ = score(monkeypatch, {GATE: "partial", "C02": "partial", "C03": "partial"})
    assert out["passed"] is False and out["score"] == 82.0


def test_a_gate_fail_fails_the_case_whatever_its_total(monkeypatch):
    out, _ = score(monkeypatch, {GATE: "fail"})
    assert out["score"] == 90.0 and out["passed"] is False


def test_invented_evidence_fails_the_case_regardless(monkeypatch):
    # Every criterion passes (50 of 50), but one verdict is critical (§15.4 invented evidence).
    out, _ = score(monkeypatch, {}, invented={"C05"})
    assert out["score"] == 100.0 and out["passed"] is False


def test_s7_critical_criteria_fail_only_on_fail_as_before(monkeypatch):
    out, _ = score(monkeypatch, {"C04": "fail"}, critical={"C04"})
    assert out["score"] == 90.0 and out["passed"] is False
    out, _ = score(monkeypatch, {"C04": "partial"}, critical={"C04"})
    assert out["passed"] is True


def test_a_pass_from_before_d206_keeps_its_gate_rule(monkeypatch):
    out, _ = score(monkeypatch, {GATE: "partial"}, gate_rule=None)
    assert out["score"] == 94.0 and out["passed"] is False


@pytest.mark.parametrize(
    "rule, verdict, fails",
    [
        (scoring.GATE_FAIL_ONLY, "pass", False),
        (scoring.GATE_FAIL_ONLY, "partial", False),
        (scoring.GATE_FAIL_ONLY, "fail", True),
        (None, "pass", False),
        (None, "partial", True),
        (None, "fail", True),
    ],
)
def test_the_gate_rule_by_pass(rule, verdict, fails):
    assert scoring.gate_fails({"gate_rule": rule}, verdict) is fails


def test_every_new_pass_records_the_d206_rule():
    import inspect

    src = inspect.getsource(scoring.create_pass)
    assert "gate_rule" in src and "GATE_FAIL_ONLY" in src


class Data:
    """The report's view of one scored pass (only what failed_gates reads)."""

    failed_gates = report.Data.failed_gates
    rubric_critical = report.Data.rubric_critical

    def __init__(self, gate_rule, verdicts):
        self.pass_row = {"gate_rule": gate_rule}
        self.evaluators = {cid: {"criterion_id": cid, "is_gate": cid == GATE} for cid in CRITERIA}
        self.manifest = {"tasks": []}
        self.by_episode = {"ep-1": {cid: {"verdict": v} for cid, v in verdicts.items()}}


def test_the_reports_gate_note_follows_its_pass(monkeypatch):
    episode = {"id": "ep-1", "task_id": "T1", "task_revision": 1, "failed_criteria": [GATE, "C02"]}
    # D-206 pass: a gate partial is not a gate failure; a gate fail is.
    assert (
        Data(scoring.GATE_FAIL_ONLY, {GATE: "partial", "C02": "fail"}).failed_gates(episode)
        == set()
    )
    assert Data(scoring.GATE_FAIL_ONLY, {GATE: "fail", "C02": "partial"}).failed_gates(episode) == {
        GATE
    }
    # A pass from before D-206 reads as it did: any gate that didn't pass.
    assert Data(None, {GATE: "partial", "C02": "fail"}).failed_gates(episode) == {GATE}
