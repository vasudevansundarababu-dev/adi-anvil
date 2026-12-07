"""Phase 4 (E-007 phase 2, RL Gym side, shadow) and E-001 §6b catalog v2.

- E-07 export receipt: each task the run used traces to the package it was imported from (package sha) and that
  export's import receipt, whose hash re-computes. A missing record is an explicit gap (never back-filled).
- SME-01 coverage: SME review decisions bound to the run's current score pass. A review of an earlier pass doesn't
  cover the current one.
- The family table carries catalog v2's status and the generator's proposed outcome, labelled proposed (never truth),
  and only for an RL Engineer or Admin."""

from types import SimpleNamespace

from anvil.rlgym.common import sha
from anvil.rlgym.verification import service as v

TASKS = [{"task_id": "t1", "revision": 1, "task_import_id": "ti-1", "package_sha256": "p" * 64}]
RECEIPT = {"project_id": "prj", "export_id": "ex-1", "new": 1, "blocked": []}
IMPORTS = {"ti-1": {"id": "ti-1", "export_id": "ex-1", "package_sha256": "p" * 64}}
EXPORTS = {
    "ex-1": {
        "export_id": "ex-1",
        "receipt": {**RECEIPT, "receipt_sha256": sha(RECEIPT)},
        "receipt_sha256": sha(RECEIPT),
        "blocked": False,
    }
}


def test_export_receipt_chain_passes_when_everything_recomputes():
    r = v.export_receipt_row(TASKS, IMPORTS, EXPORTS)
    assert r["id"] == "E-07" and r["outcome"] == "PASS"


def test_a_changed_package_or_receipt_fails():
    bad = {"ti-1": {**IMPORTS["ti-1"], "package_sha256": "q" * 64}}
    assert v.export_receipt_row(TASKS, bad, EXPORTS)["outcome"] == "FAIL"
    tampered = {
        "ex-1": {
            **EXPORTS["ex-1"],
            "receipt": {**RECEIPT, "new": 9, "receipt_sha256": sha(RECEIPT)},
        }
    }
    assert v.export_receipt_row(TASKS, IMPORTS, tampered)["outcome"] == "FAIL"


def test_a_missing_record_is_an_explicit_gap():
    r = v.export_receipt_row(TASKS, {}, EXPORTS)
    assert r["outcome"] == "INSUFFICIENT_EVIDENCE" and "no import record" in r["detail"]


def item(decided=True, verdict="accept", score_pass=2):
    return {
        "episode_id": "e1",
        "decision": "agent_failure" if decided else None,
        "review_verdict": verdict if decided else None,
        "score_pass": score_pass,
    }


def test_sme_coverage():
    assert v.sme_coverage_row([], 2)["outcome"] == "NOT_APPLICABLE"
    assert v.sme_coverage_row([item()], 2)["outcome"] == "PASS"
    assert v.sme_coverage_row([item(decided=False)], 2)["outcome"] == "INSUFFICIENT_EVIDENCE"
    assert v.sme_coverage_row([item(verdict="dispute_grader")], 2)["outcome"] == "FAIL"
    old = v.sme_coverage_row([item(score_pass=1)], 2)
    assert old["outcome"] == "INSUFFICIENT_EVIDENCE" and "earlier score pass" in old["detail"]
    legacy = v.sme_coverage_row([item(score_pass=None)], 2)
    assert legacy["outcome"] == "INSUFFICIENT_EVIDENCE" and "no score pass" in legacy["detail"]


def test_family_table_carries_catalog_v2_fields_for_viewers_only(monkeypatch):
    from anvil.rlgym import integrations
    from anvil.rlgym.suites import cases
    from anvil.rlgym.suites import service as suites

    cat = {
        "revision": 0,
        "families": [{"family_id": "f1", "name": "Docs"}],
        "variants": [
            {
                "family_id": "f1",
                "tag": "rc1",
                "name": "Mobile licence",
                "status": "waiting_for_sme",
                "proposed_outcome": {"recommendation": "request_information"},
                "revision": 0,
            }
        ],
    }
    monkeypatch.setattr(integrations, "registry_get", lambda *a, **k: cat)
    monkeypatch.setattr(cases, "_sv_env", lambda c, ws, sv: ({}, {"id": "kyc@3"}))
    monkeypatch.setattr(cases, "_env_key", lambda c, env: "kyc")
    monkeypatch.setattr(suites, "edge_counts", lambda env: {})
    # A KYC suite: its tasks take catalog cases (E-020 / E-022: only a suite of tasks with their own cases skips it).
    monkeypatch.setattr(cases, "_suite_tasks", lambda c, sv: [])
    eng = cases.edge_catalog(None, "ws", "sv", actor=SimpleNamespace(profile="rl_engineer"))
    var = eng["families"][0]["variants"][0]
    assert var["status"] == "waiting_for_sme" and var["variant_revision"] == 0
    assert var["proposed_outcome"] == {"recommendation": "request_information"}
    assert (
        var["proposed_outcome_note"] == "proposed by the generator; not truth until an SME decides"
    )
    sme = cases.edge_catalog(None, "ws", "sv", actor=SimpleNamespace(profile="sme"))
    assert "proposed_outcome" not in sme["families"][0]["variants"][0]
