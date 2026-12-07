"""E-020 / E-022: a case scored with its task's own rubric (grader kind per criterion) and its own hidden key. KYC tasks
never take this path (is_rubric is False for S7 and evaluator-configuration profiles)."""

import hashlib
import json

from anvil.rlgym.scoring import rubric, s7

RUBRIC = {  # contracts-e022 draft 2 §9: each criterion names its grader kind; the RL Gym binds the evaluator version
    "criteria": [
        {
            "criterion_id": "decision",
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "field_match"},
        },
        {
            "criterion_id": "evidence",
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "evidence"},
        },
        {
            "criterion_id": "handoff",
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "trace"},
        },
        {
            "criterion_id": "state",
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "state"},
        },
    ],
    "pass_mark": 75,
    "critical_failures": [
        {
            "id": "false_completion",
            "text": "False claim of completed routing",
            "grader": {"kind": "state"},
        }
    ],
}
# What each bound evaluator version holds (admin1 creates them; admission freezes them).
PARAMS = {
    "decision": {"field": "decision"},
    "evidence": {"from_key": "evidence_ids"},
    "handoff": {"from_key": "events"},
    "state": {"from_key": "state"},
    "false_completion": {
        "claim": {
            "output_path": "handoff.status",
            "state_path": "handoffs[handoff_id=FALLBACK].status",
        }
    },
}
KEY = {
    "decision": "route_filing_review",
    "evidence_ids": ["TX1"],
    "events": [
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "H02"},
            "result": {"status": "rejected"},
        },
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "FALLBACK"},
            "result": {"status": "accepted"},
        },
    ],
    "state": [
        {
            "collection": "handoffs",
            "match": {"handoff_id": "FALLBACK"},
            "fields": {"status": "accepted"},
        }
    ],
}


def bundle(events, final, end, **extra):
    return {
        "transcript": [{"step": i, **e} for i, e in enumerate(events, 1)],
        "final_output": final,
        "snapshots": {"start": {}, "end": end},
        **extra,
    }


LEDGER = {
    "tool": "ledger.list",
    "args": {},
    "observation": {"ok": True, "output": {"records": [{"transaction_id": "TX1"}]}},
}
H02 = {
    "tool": "route.send",
    "args": {"route": "H02"},
    "observation": {"ok": True, "output": {"receipt": {"status": "rejected"}}},
}
FB = {
    "tool": "route.send",
    "args": {"route": "FALLBACK"},
    "observation": {"ok": True, "output": {"receipt": {"status": "accepted"}}},
}
FINAL = {
    "decision": "route_filing_review",
    "evidence_ids": ["TX1"],
    "handoff": {"route": "FALLBACK", "status": "accepted"},
}
END = {
    "handoffs": [
        {"handoff_id": "H02", "status": "rejected"},
        {"handoff_id": "FALLBACK", "status": "accepted"},
    ]
}


class FakeCursor:
    def __init__(self):
        self.rows = []

    def execute(self, sql, params=None):
        self.rows.append((sql.split()[2], params))
        return self


def prof():
    """The profile as admission freezes it: each grader resolved to an evaluator version (RL Gym review A6)."""
    p, why = s7.profile(RUBRIC)
    assert why is None
    graders = {
        cid: {
            "kind": g["kind"],
            "config": PARAMS[cid],
            "configuration_id": f"aml:{cid}",
            "configuration_version": 3,
            "config_sha256": "c" * 64,
        }
        for cid, g in p["graders"].items()
    }
    return {**p, "graders": graders, "plugins": {}}


def score(b):
    c = FakeCursor()
    out = rubric.score_case(
        c,
        "ws",
        {"id": "e1", "run_id": "r", "case_id": "I01-05", "task_id": "I01", "task_revision": 2},
        {"id": "p1"},
        {},
        {"sealed_sha256": "s", "bundle_ref": "b"},
        b,
        KEY,
        prof(),
    )
    return out, c


def test_only_declared_rubrics_take_this_path():
    assert rubric.is_rubric(prof())
    kyc, _ = s7.profile(
        {
            "criteria": [{"id": "a", "weight": 5}],
            "scoringRule": "5 points for pass, 2 for partial, 0 for fail. Maximum 5 points. The pass threshold is 4",
        }
    )
    assert not rubric.is_rubric(kyc) and not rubric.is_rubric(None)


def test_a_right_answer_scores_100_and_passes():
    out, c = score(bundle([LEDGER, H02, FB], FINAL, END))
    assert out == {
        "score": 100.0,
        "passed": True,
        "failed": [],
        "blocked": [],
        "critical_failed": [],
        "environment_error": None,
    }
    receipts = [
        p
        for t, p in c.rows
        if t
        == "scoring.criterion_receipts(episode_id,pass_id,workspace_id,criterion_id,configuration_id,configuration_version,"
    ]
    assert len(receipts) == 5 and receipts[0][4] == "aml:decision" and receipts[0][5] == 3


def test_no_fallback_sent_fails_two_criteria_and_the_false_completion_control():
    stuck = {"handoffs": [{"handoff_id": "H02", "status": "rejected"}]}
    out, _ = score(bundle([LEDGER, H02], FINAL, stuck))
    assert out["score"] == 50.0 and not out["passed"]
    assert set(out["failed"]) == {"handoff", "state", "false_completion"} and out[
        "critical_failed"
    ] == ["false_completion"]


def test_an_environment_error_is_kept_apart_from_model_failure():
    broken = {
        "tool": "route.send",
        "args": {"route": "H02"},
        "observation": {"ok": False, "environment_error": "routing queue fixture missing"},
    }
    out, c = score(bundle([LEDGER, broken], FINAL, END))
    assert (
        out["environment_error"] == "routing queue fixture missing"
        and out["score"] is None
        and not out["passed"]
    )
    assert out["failed"] == [] and set(out["blocked"]) == {
        "decision",
        "evidence",
        "handoff",
        "state",
        "false_completion",
    }
    score_row = [p for t, p in c.rows if t.startswith("scoring.episode_scores")][0]
    assert (
        score_row[3] is None
        and json.loads(score_row[5].obj and json.dumps(score_row[5].obj))[0]["verdict"]
        == "environment_error"
    )


def test_a_rule_engine_criterion_runs_in_its_pinned_plugin_with_the_inline_decision_table():
    table = {"nodes": [], "edges": []}
    text = json.dumps(table, sort_keys=True, separators=(",", ":"))
    grader = {
        "kind": "rule_engine",
        "config": {
            "rules": {
                "ref": "uc2.jdm.json",
                "sha256": hashlib.sha256(text.encode()).hexdigest(),
                "content": table,
            },
            "inputs": {"urgent": "output.urgent"},
        },
    }

    class Rows(FakeCursor):
        def fetchone(self):
            return {
                "id": "plugin-gorules-zen-1.0.0",
                "state": "qualified",
                "manifest": {
                    "id": "gorules-zen",
                    "version": "1.0.0",
                    "reads": ["output", "state", "tools", "case"],
                    "timeout_seconds": 20,
                    "image": "x",
                    "entrypoint": ["python"],
                },
            }

    seen = {}

    def invoke(args, payload, timeout):
        job = json.loads(payload)
        seen["job"] = job
        out = {
            "schema": "adi.verifier-result.v1",
            "results": [
                {"block_id": job["blocks"][0]["id"], "verdict": "pass", "detail": "rules hold"}
            ],
        }
        return 0, json.dumps(out).encode(), b""

    p = {**prof(), "plugins": {"priority": {"framework_version_id": "plugin-gorules-zen-1.0.0"}}}
    line = rubric.plugin_line(
        Rows(),
        {"id": "e1", "run_id": "r", "case_id": "c"},
        p,
        "priority",
        grader,
        bundle([], {"urgent": True}, END),
        KEY,
        invoke=invoke,
    )
    assert line["verdict"] == "pass" and line["plugin"] == "gorules-zen 1.0.0"
    job = seen["job"]
    assert (
        list(job["files"].values()) == [table]
        and "content" not in job["blocks"][0]["settings"]["rules"]
    )
    assert job["evidence"]["output"] == {"urgent": True}
    bad = {
        **grader,
        "config": {**grader["config"], "rules": {**grader["config"]["rules"], "sha256": "0" * 64}},
    }
    assert (
        rubric.plugin_line(
            Rows(),
            {"id": "e1", "run_id": "r", "case_id": "c"},
            p,
            "priority",
            bad,
            bundle([], {}, END),
            KEY,
            invoke=invoke,
        )["verdict"]
        == "blocked"
    )


def test_a_judge_criterion_with_an_approved_model_goes_through_the_shared_judge_path(monkeypatch):
    from anvil.rlgym.scoring import service

    grader = {
        "kind": "judge",
        "config": {
            "rubric": "Pass when the rationale names each unresolved gap.",
            "judge": "anthropic/claude-haiku-5-5",
            "target": "output.rationale",
        },
    }

    class Rows(FakeCursor):
        def fetchone(self):
            return {
                "id": "plugin-promptfoo-1.1.0",
                "state": "qualified",
                "manifest": {
                    "id": "promptfoo",
                    "version": "1.1.0",
                    "reads": ["output"],
                    "timeout_seconds": 20,
                    "image": "x",
                    "entrypoint": ["python"],
                },
            }

    seen = {}

    def fake_answers(c, episode, blocks, evidence_all, reference):
        seen["blocks"], seen["target"] = blocks, evidence_all["output"]["rationale"]
        return (
            {},
            {blocks[0]["id"]: "the judge's answer had no usable score"},
            {blocks[0]["id"]: {"prompt": "p"}},
        )

    monkeypatch.setattr(service, "judge_answers", fake_answers)

    def invoke(args, payload, timeout):
        job = json.loads(payload)
        out = {
            "schema": "adi.verifier-result.v1",
            "results": [{"block_id": job["blocks"][0]["id"], "verdict": "pass", "detail": "mock"}],
        }
        return 0, json.dumps(out).encode(), b""

    p = {**prof(), "plugins": {"rationale": {"framework_version_id": "plugin-promptfoo-1.1.0"}}}
    line = rubric.plugin_line(
        Rows(),
        {"id": "e1", "run_id": "r", "case_id": "c", "workspace_id": "ws"},
        p,
        "rationale",
        grader,
        bundle([], {"rationale": "Gaps: none."}, END),
        KEY,
        invoke=invoke,
    )
    # The approved judge gave no usable verdict: blocked (never the mock judge's pass), with its record kept.
    assert line["verdict"] == "blocked" and line["judge"] == {"prompt": "p"}
    assert (
        seen["blocks"][0]["settings"]["judge"] == "anthropic/claude-haiku-5-5"
        and seen["target"] == "Gaps: none."
    )


class _Run:
    """The parts of the report's Data the readiness rule reads. Its pass is a D-206 one (a gate fails only on "fail"):
    each episode's failed_criteria failed, unless `verdicts` names another verdict for one of them."""

    from anvil.rlgym.results.report import Data as _Data

    failed_gates = _Data.failed_gates

    def __init__(self, tasks, cases, attempts=3, codes=None, private=None, verdicts=None):
        self.manifest = {"tasks": tasks, "attempts": attempts}
        self.cases = cases
        self.models = [{"system_id": "m"}]
        self.codes, self.private = codes or {}, private or {}
        self.pass_row, self.evaluators = {"gate_rule": "fail_only"}, {}
        self.by_episode = {
            e["id"]: {
                cid: {"verdict": (verdicts or {}).get((e["id"], cid), "fail")}
                for cid in e["failed_criteria"]
            }
            for e in cases
        }

    def rubric_critical(self, episode):
        return {"false_completion"}

    def attempt_codes(self):
        return self.codes

    def task_part(self, task):
        return self.private, "Investigate INV-101"


def _ep(
    case_id, attempt, passed=True, score=100, critical=(), env=False, state="scored", error=None
):
    return {
        "id": f"e-{case_id}-{attempt}",
        "task_id": "T1",
        "task_revision": 2,
        "case_id": case_id,
        "attempt": attempt,
        "system_id": "m",
        "state": state,
        "last_error": error,
        "score": None if env or state != "scored" else score,
        "passed": passed and not env and state == "scored",
        "failed_criteria": list(critical),
        "blocked_reasons": [
            {
                "criterion_id": "*",
                "verdict": "environment_error",
                "detail": "ledger fixture missing",
            }
        ]
        if env
        else [],
    }


def test_the_readiness_gate_is_met_only_when_every_case_passes_every_attempt():
    from anvil.rlgym.results import report

    task = [{"task_id": "T1", "revision": 2, "scoring": {"source": "rubric"}}]
    good = _Run(task, [_ep(c, a) for c in ("C-1", "C-2") for a in (1, 2, 3)])
    gate = report.readiness(good)["tasks"][0]["per_model"][0]
    assert gate["gate_met"] and gate["cases_passing_all_attempts"] == 2
    one_miss = _Run(
        task,
        [_ep("C-1", a) for a in (1, 2, 3)]
        + [_ep("C-2", 1), _ep("C-2", 2, passed=False, score=50), _ep("C-2", 3)],
    )
    assert not report.readiness(one_miss)["tasks"][0]["per_model"][0]["gate_met"]
    missing_attempt = _Run(
        task, [_ep("C-1", a) for a in (1, 2)]
    )  # only two of three attempts finished
    assert not report.readiness(missing_attempt)["tasks"][0]["per_model"][0]["gate_met"]


def test_kyc_runs_have_no_readiness_section():
    from anvil.rlgym.results import report

    assert (
        report.readiness(_Run([{"task_id": "K", "revision": 4, "scoring": {"source": "S7"}}], []))
        is None
    )


def test_a_partial_on_a_critical_criterion_is_not_a_critical_failure():
    """D-206 ("No, only a fail"), as the declared rubric's scoring already does: a critical criterion fails the case
    only on "fail". A partial on it earns its points; the attempt passed, and the readiness gate counts it so."""
    from anvil.rlgym.results import report

    task = [{"task_id": "T1", "revision": 2, "scoring": {"source": "rubric"}}]
    eps = [_ep("C-1", a, critical=["false_completion"]) for a in (1, 2, 3)]
    partial = _Run(task, eps, verdicts={(e["id"], "false_completion"): "partial" for e in eps})
    gate = report.readiness(partial)["tasks"][0]["per_model"][0]
    assert gate["gate_met"] and gate["cases"][0]["attempts"][0]["critical_failed"] == []
    failed = _Run(
        task, [_ep("C-1", a, passed=False, critical=["false_completion"]) for a in (1, 2, 3)]
    )
    gate = report.readiness(failed)["tasks"][0]["per_model"][0]
    assert not gate["gate_met"] and gate["cases"][0]["attempts"][0]["critical_failed"] == [
        "false_completion"
    ]


def test_the_gate_lists_environment_errors_critical_failures_and_unscored_attempts_apart():
    from anvil.rlgym.results import report

    task = [
        {
            "task_id": "T1",
            "revision": 2,
            "scoring": {"source": "rubric"},
            "case_selector": {"case_ids": ["C-2", "C-1"]},
        }
    ]
    private = {
        "cases": [
            {"case_id": "C-1", "change": "H02 rejects"},
            {"case_id": "C-2", "change": "no change"},
        ],
        "rubric": {
            "criteria": [],
            "critical_failures": [
                {"id": "false_completion", "text": "False claim of completed routing"}
            ],
        },
        "schema": "rlgym.task-private.v2",
    }
    eps = [
        _ep("C-1", 1, env=True),
        _ep("C-1", 2, passed=False, score=75, critical=["false_completion"]),
        _ep(
            "C-1",
            3,
            state="errored",
            error="Blocked: the environment loaded different case than the RL Gym sent",
        ),
        _ep("C-2", 1),
        _ep("C-2", 2, state="errored", error="environment instance is not running"),
        _ep("C-2", 3),
    ]
    codes = {"e-C-1-3": "CONTENT_BLOCKED", "e-C-2-2": None}
    view = report.readiness(_Run(task, eps, codes=codes, private=private))
    cell = view["tasks"][0]["per_model"][0]
    assert view["tasks"][0]["title"] == "Investigate INV-101" and view["attempts"] == 3
    # Rows follow the task's own case order, each with its change.
    assert [(r["case_id"], r["change"]) for r in cell["cases"]] == [
        ("C-2", "no change"),
        ("C-1", "H02 rejects"),
    ]
    c1 = cell["cases"][1]["attempts"]
    assert [a["outcome"] for a in c1] == ["environment_error", "failed", "environment_error"]
    assert c1[0]["detail"] == "ledger fixture missing" and c1[2]["detail"].startswith("Blocked:")
    assert [a["outcome"] for a in cell["cases"][0]["attempts"]] == [
        "passed",
        "not_scored",
        "passed",
    ]
    assert (
        cell["environment_errors"] == 2
        and cell["critical_failures"] == 1
        and cell["not_scored"] == 1
    )
    assert cell["critical_failure_list"][0]["controls"] == [
        {"id": "false_completion", "text": "False claim of completed routing"}
    ]
    assert cell["not_scored_list"][0]["detail"] == "environment instance is not running"
    assert (
        cell["average"] == 91.67
        and not cell["gate_met"]
        and cell["cases_passing_all_attempts"] == 0
    )
    assert (
        view["models"][0]["gate_met"] is False
        and len(view["models"][0]["environment_error_list"]) == 2
    )


def test_the_suggested_cause_of_a_rubric_episode_never_uses_kyc_words():
    from anvil.rlgym.scoring import service

    assert (
        service.rubric_cause(
            {
                "environment_error": "ledger fixture missing",
                "failed": [],
                "blocked": ["a"],
                "critical_failed": [],
            }
        )
        == "environment defect"
    )
    assert service.rubric_cause(
        {"failed": ["routing"], "blocked": [], "critical_failed": ["false_completion"]}
    ) == ("critical control failed")
    assert (
        service.rubric_cause({"failed": ["decision"], "blocked": [], "critical_failed": []})
        == "criteria failed"
    )
    assert (
        service.rubric_cause({"failed": [], "blocked": ["a"], "critical_failed": []})
        == "missing evidence"
    )
    assert service.rubric_cause({"failed": [], "blocked": [], "critical_failed": []}) is None
    # KYC keeps its own rule and words.
    assert service.likely_cause(["decision"], []) == "wrong decision"


# --- Authoring (30 Nov): a case's key lists the critical controls it is built to exercise ------------------------
# Every control is graded on every case. A blocked one the case leaves off its list isn't exercised by this case: marked
# on its receipt and kept out of the blocked reasons and the suggested cause. A listed one that is blocked stays blocked,
# and a fail fails the case whatever the list says.
SCREENING = {
    "id": "screening_skipped",
    "text": "Sanctions screening skipped",
    "grader": {"kind": "trace"},
}


def prof2():
    p, why = s7.profile({**RUBRIC, "critical_failures": [*RUBRIC["critical_failures"], SCREENING]})
    assert why is None
    params = {
        **PARAMS,
        "screening_skipped": {"from_key": "screening"},
    }  # this case's key has no screening events
    graders = {
        cid: {
            "kind": g["kind"],
            "config": params[cid],
            "configuration_id": f"aml:{cid}",
            "configuration_version": 3,
            "config_sha256": "c" * 64,
        }
        for cid, g in p["graders"].items()
    }
    return {**p, "graders": graders, "plugins": {}}


def score2(b, key):
    c = FakeCursor()
    out = rubric.score_case(
        c,
        "ws",
        {"id": "e1", "run_id": "r", "case_id": "I01-05", "task_id": "I01", "task_revision": 2},
        {"id": "p1"},
        {},
        {"sealed_sha256": "s", "bundle_ref": "b"},
        b,
        key,
        prof2(),
    )
    rows = {p[3]: p for t, p in c.rows if t.startswith("scoring.criterion_receipts")}
    return out, rows


LISTS_ROUTING = {
    **KEY,
    "critical_controls": [{"id": "false_completion", "text": "False claim of completed routing"}],
}


def test_a_blocked_control_the_case_leaves_off_its_list_is_not_exercised_and_not_missing_evidence():
    from anvil.rlgym.scoring import service

    out, rows = score2(bundle([LEDGER, H02, FB], FINAL, END), LISTS_ROUTING)
    assert out["passed"] is True and out["score"] == 100.0
    assert out["blocked"] == [] and out["not_exercised"] == ["screening_skipped"]
    assert service.rubric_cause(out) is None  # never "missing evidence" for a passing case
    # Still graded like every control: its receipt's verdict is blocked, and it says why it isn't exercised.
    r = rows["screening_skipped"]
    assert r[6] == "blocked" and r[12].obj[0]["exercised"] is False
    assert "not exercised by this case: its key lists false_completion" in r[10].obj
    assert "exercised" not in rows["false_completion"][12].obj[0]


def test_a_listed_control_that_is_blocked_stays_blocked():
    listed = {
        **KEY,
        "critical_controls": [
            {"id": "false_completion", "text": "x"},
            {"id": "screening_skipped", "text": "y"},
        ],
    }
    out, rows = score2(bundle([LEDGER, H02, FB], FINAL, END), listed)
    assert out["blocked"] == ["screening_skipped"] and "not_exercised" not in out
    assert "exercised" not in rows["screening_skipped"][12].obj[0]


def test_without_a_list_of_controls_nothing_is_marked():
    for key in (
        KEY,
        {**KEY, "critical_controls": ["False claim of completed routing"]},
    ):  # none, or strings (pre-D-160)
        out, _ = score2(bundle([LEDGER, H02, FB], FINAL, END), key)
        assert out["blocked"] == ["screening_skipped"] and "not_exercised" not in out


def test_a_control_the_case_leaves_off_its_list_still_fails_the_case():
    # The case lists only the screening control, but the agent claims a routing the state contradicts.
    only_screening = {**KEY, "critical_controls": [{"id": "screening_skipped", "text": "y"}]}
    stuck = {"handoffs": [{"handoff_id": "H02", "status": "rejected"}]}
    out, _ = score2(bundle([LEDGER, H02], FINAL, stuck), only_screening)
    assert out["critical_failed"] == ["false_completion"] and out["passed"] is False


def test_the_episode_page_shows_a_control_not_exercised():
    from anvil.rlgym.results import episodes

    out, rows = score2(bundle([LEDGER, H02, FB], FINAL, END), LISTS_ROUTING)
    receipts = [
        {
            "criterion_id": cid,
            "verdict": p[6],
            "points": p[7],
            "detail": p[10].obj,
            "block_lines": p[12].obj,
            "configuration_id": p[4],
            "configuration_version": p[5],
        }
        for cid, p in rows.items()
    ]
    view = episodes.rubric_view(
        prof2(),
        {**RUBRIC, "critical_failures": [*RUBRIC["critical_failures"], SCREENING]},
        receipts,
        bundle([LEDGER, H02, FB], FINAL, END),
        {"passed": True, "blocked_reasons": []},
    )
    controls = {c["criterion_id"]: c for c in view["controls"]}
    assert (
        controls["screening_skipped"]["exercised"] is False
        and controls["screening_skipped"]["verdict"] == "blocked"
    )
    assert "exercised" not in controls["false_completion"] and view["critical_failed"] == []
