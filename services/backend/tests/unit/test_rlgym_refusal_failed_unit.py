"""RL Gym change (owner, 25 Nov: "Yes, count refusal as failed"): a provider-refused case episode (D-054, stop reason
refusal) counts as a FAILED episode: score 0, every criterion fail with the owner's reason; its partial evidence is not
graded. A refusal rate per run and per model (refused episodes out of episodes started) is reported. Timeouts and
other no-answer errors are unchanged (unscored, listed)."""

from decimal import Decimal
from types import SimpleNamespace

from anvil.rlgym.results import report
from anvil.rlgym.scoring import service as scoring

EVS = [
    {
        "criterion_id": "rules_applied",
        "configuration_id": "c:rules_applied",
        "version": 2,
        "weight": 10,
    },
    {"criterion_id": "rationale", "configuration_id": "c:rationale", "version": 4, "weight": 5},
]


class Rec:
    """A connection that records what is written and answers nothing."""

    def __init__(self):
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append((" ".join(sql.split()), params))
        return self


def test_the_reason_is_the_owners():
    assert (
        scoring.REFUSED_REASON
        == "provider refused (safety classifier); counted as failed per owner, 25 Nov"
    )


def test_a_refused_episode_is_failed_at_zero_without_grading(monkeypatch):
    monkeypatch.setattr(
        scoring, "score_case", lambda *a, **k: (_ for _ in ()).throw(AssertionError("graded"))
    )
    c = Rec()
    episode = {"id": "e1", "run_id": "run-1"}
    pass_row = {"id": "p1", "evaluator_versions": EVS}
    sealed = {"sealed_sha256": "s" * 64, "bundle_ref": "b"}
    out = scoring._score_refused(
        c, "ws", episode, pass_row, {}, sealed, {"refusals": 2, "turns": [27, 35]}
    )
    assert out["score"] == 0 and out["passed"] is False
    assert out["failed"] == ["rationale", "rules_applied"]
    assert out["provider_refused"]["refusals"] == 2
    receipts = [p for s, p in c.sql if s.startswith("INSERT INTO scoring.criterion_receipts")]
    assert len(receipts) == 2
    for p in receipts:
        assert p[6] == "fail" and p[7] == 0  # verdict, points
        assert scoring.REFUSED_REASON in p[10].obj  # detail
    score = [p for s, p in c.sql if s.startswith("INSERT INTO scoring.episode_scores")]
    assert score and score[0][3] == 0 and score[0][4] is False
    kept = [p for s, p in c.sql if s.startswith("INSERT INTO scoring.refused_episodes")]
    assert kept and kept[0][4] is None  # would_score: never graded


def test_refusal_rate():
    assert scoring.refusal_rate(1, 8) == {"refused": 1, "started": 8, "rate": 0.125}
    assert scoring.refusal_rate(0, 0) == {"refused": 0, "started": 0, "rate": None}


def test_report_refusals_per_model():
    d = SimpleNamespace(
        models=[{"system_id": "haiku", "version": 11, "name": "Haiku"}],
        cases=[
            {"id": "e1", "system_id": "haiku", "state": "scored"},
            {"id": "e2", "system_id": "haiku", "state": "scored"},
            {"id": "e3", "system_id": "haiku", "state": "errored"},
            {"id": "e4", "system_id": "haiku", "state": "queued"},
        ],
        refused_ids={"e2"},
    )
    assert report.refusals(d) == {"haiku@11": {"refused": 1, "started": 3, "rate": 0.3333}}


def test_statistics_count_a_refused_episode_in_scores():
    import inspect

    src = inspect.getsource(scoring.run_statistics)
    assert "refusal_rate" in src
    # the refused episode is no longer skipped: it has a score of 0 in the pass
    assert 's["provider_refused"] += 1\n            continue' not in src


def test_skill_compare_carries_both_runs_refusal_rates():
    import inspect

    from anvil.rlgym.results import skills

    assert '"refusals"' in inspect.getsource(skills.run_profile)
    assert '"refusal_rate"' in inspect.getsource(skills.compare_runs)


def test_weights_are_decimal_safe():
    c = Rec()
    evs = [{**EVS[0], "weight": Decimal("10")}]
    out = scoring._score_refused(
        c,
        "ws",
        {"id": "e1"},
        {"id": "p1", "evaluator_versions": evs},
        {},
        {"sealed_sha256": "s"},
        {"refusals": 2},
    )
    assert out["failed"] == ["rules_applied"]
