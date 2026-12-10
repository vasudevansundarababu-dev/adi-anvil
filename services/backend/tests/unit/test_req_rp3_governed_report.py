from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import governed


def test_req_rp3_req_rp4_req_v6_sealed_result_path_plan_and_sme_decision_remain_separate():
    import json

    fixture = (
        Path(__file__).parents[4]
        / "contracts/studio-v3/fixtures/v3/aml-uc1/verdict.pass.expected.json"
    )
    verdict = json.loads(fixture.read_bytes())
    rows = [
        {"episode_id": "second", "document": verdict, "record_sha256": jcs_sha256(verdict)},
        {"episode_id": "first", "document": verdict, "record_sha256": "0" * 64},
    ]
    database = Mock()
    database.execute.return_value.fetchall.return_value = rows
    data = SimpleNamespace(
        c=database,
        ws="workspace",
        run={"id": "run"},
        manifest={"data_plan": {"case_ids": ["a", "b"]}},
        episodes=[
            {"id": "second", "kind": "case", "case_id": "b", "system_id": "fixture", "attempt": 1},
            {"id": "first", "kind": "case", "case_id": "a", "system_id": "fixture", "attempt": 1},
        ],
        sme_items={},
        bundle=lambda episode: None,
    )
    before = governed.project(data)
    data.sme_items["second"] = {
        "decision": "grader_wrong",
        "rationale": "Sample review",
        "criterion_id": None,
        "decided_at": None,
    }
    after = governed.project(data)
    assert [row["episode_id"] for row in after["rows"]] == ["first", "second"]
    assert before["verdict_counts"] == after["verdict_counts"]
    assert before["plan_matrix"] == after["plan_matrix"]
    assert after["rows"][0]["checks"]["status"] == "unavailable"
    assert before["rows"][1]["checks"] == after["rows"][1]["checks"] == verdict["checks"]
    assert after["rows"][1]["sme_judgment"]["decision"] == "grader_wrong"
    assert database.execute.call_count == 2  # Both projections only read the sealed report rows.


def test_req_rp6_compare_identifies_mismatched_and_missing_version_pins():
    first = {
        "effective_binding": {
            "template": {"key": "t", "version": 2},
            "project": {"values_revision": 3, "values_sha256": "a" * 64},
            "held_out_set_sha256": "b" * 64,
        },
    }
    second = {
        "effective_binding": {
            "template": {"key": "t", "version": 4},
            "project": {"values_revision": 3},
            "held_out_set_sha256": "c" * 64,
        },
    }
    expected = [(("t", 2), ("t", 4)), ((3, "a" * 64), (3, None)), (("b" * 64,), ("c" * 64,))]
    assert [tuple(pins) for _, _, pins in governed.comparable_pins(first, second)] == expected
    assert not governed.comparable_pins({}, {})


def test_req_rp2_a125_report_uses_mapping_pinned_to_verified_verdict():
    import json

    from anvil.rlgym.v3 import failure_codes

    path = Path(__file__).parents[4] / "contracts/studio-v3/fixtures/v3/aml-uc1"
    verdict = json.loads((path / "verdict.rfwr.expected.json").read_bytes())
    digest = jcs_sha256(verdict)
    primary = {"code": "POLICY_VIOLATION", "source": "path:rules", "check_id": "sample"}
    evidence = {
        "mapping": failure_codes.reference(),
        "primary": primary,
        "checks": [primary],
        "verdict_sha256": digest,
    }
    database = Mock()
    database.execute.return_value.fetchall.return_value = [
        {"episode_id": "case", "document": verdict, "record_sha256": digest}
    ]
    data = SimpleNamespace(
        c=database,
        ws="workspace",
        run={"id": "run"},
        manifest={},
        episodes=[
            {"id": "case", "kind": "case", "case_id": "a", "system_id": "fixture", "attempt": 1}
        ],
        sme_items={},
        bundle=lambda episode: {"governed_failure": evidence},
    )
    actual = governed.project(data)
    assert actual["failure_code_mapping"] == failure_codes.reference()
    assert actual["rows"][0]["failure_primary"] == primary
    evidence["verdict_sha256"] = "0" * 64
    actual = governed.project(data)
    assert "failure_code_mapping" not in actual
    assert "failure_primary" not in actual["rows"][0]


def test_req_rp2_a130_invalid_check_count_requires_sealed_matching_verdict():
    import json

    path = Path(__file__).parents[4] / "contracts/studio-v3/fixtures/v3/aml-uc1"
    verdict = json.loads((path / "verdict.rfwr.expected.json").read_bytes())
    verdict["checks"] = []
    verdict["case"]["status"] = "INVALID"
    digest = jcs_sha256(verdict)
    evidence = {
        "checks": [{"check_id": "overlap", "reason": "missing_replay_receipt"}],
        "verdict_sha256": digest,
    }
    database = Mock()
    database.execute.return_value.fetchall.return_value = [
        {"episode_id": "case", "document": verdict, "record_sha256": digest}
    ]
    data = SimpleNamespace(
        c=database,
        ws="workspace",
        run={"id": "run"},
        manifest={},
        episodes=[
            {"id": "case", "kind": "case", "case_id": "a", "system_id": "fixture", "attempt": 1}
        ],
        sme_items={},
        bundle=lambda episode: {"governed_invalid_checks": evidence},
    )
    actual = governed.project(data)
    assert actual["record_set_replay"] == {
        "invalid_checks": 1,
        "reasons": {"missing_replay_receipt": 1},
    }
    assert actual["verdict_counts"] == {}
    evidence["verdict_sha256"] = "0" * 64
    assert "record_set_replay" not in governed.project(data)


def test_req_rp2_a131_pending_review_is_separate_from_failed_episode_counts():
    import json

    path = Path(__file__).parents[4] / "contracts/studio-v3/fixtures/v3/aml-uc1"
    verdict = json.loads((path / "verdict.rfwr.expected.json").read_bytes())
    verdict["checks"] = []
    verdict["case"]["status"] = "EXCLUDED"
    digest = jcs_sha256(verdict)
    evidence = {
        "checks": [{"check_id": "approval", "reason": "review_history_missing"}],
        "verdict_sha256": digest,
    }
    database = Mock()
    database.execute.return_value.fetchall.return_value = [
        {"episode_id": "case", "document": verdict, "record_sha256": digest}
    ]
    data = SimpleNamespace(
        c=database,
        ws="workspace",
        run={"id": "run"},
        manifest={},
        episodes=[
            {"id": "case", "kind": "case", "case_id": "a", "system_id": "fixture", "attempt": 1}
        ],
        sme_items={},
        bundle=lambda episode: {"governed_pending_checks": evidence},
    )
    actual = governed.project(data)
    assert actual["review_evidence"] == {
        "pending_checks": 1,
        "reasons": {"review_history_missing": 1},
    }
    assert not actual["verdict_counts"]
    assert "record_set_replay" not in actual


def test_req_rp2_a133_report_reads_only_narrative_verdicts_bound_to_scored_case():
    import json

    path = Path(__file__).parents[4] / "contracts/studio-v3/fixtures/v3/aml-uc1"
    verdict = json.loads((path / "verdict.rfwr.expected.json").read_bytes())
    digest = jcs_sha256(verdict)
    row = {
        "check_id": "narrative",
        "verdict": "pass",
        "narrative_quality": "not graded in pilot (no qualified judge)",
        "elements": [
            {"element_id": "date_range", "clause_id": "RPT-01", "value": "pass", "presence": "pass"}
        ],
    }
    evidence = {"checks": [row], "verdict_sha256": digest}
    database = Mock()
    database.execute.return_value.fetchall.return_value = [
        {"episode_id": "case", "document": verdict, "record_sha256": digest}
    ]
    data = SimpleNamespace(
        c=database,
        ws="workspace",
        run={"id": "run"},
        manifest={},
        episodes=[
            {"id": "case", "kind": "case", "case_id": "a", "system_id": "fixture", "attempt": 1}
        ],
        sme_items={},
        bundle=lambda episode: {"governed_narrative_checks": evidence},
    )
    assert governed.project(data)["rows"][0]["narrative_checks"] == [row]
    evidence["verdict_sha256"] = "0" * 64
    assert "narrative_checks" not in governed.project(data)["rows"][0]


def test_req_rp2_a133_ordinary_report_counts_unavailable_narrative_sources():
    from anvil.rlgym.results import enterprise_view

    manifest = {
        "provider_mode": "not_invoked",
        "ordinary_narrative_pending": {
            "missing_actor_narrative_sources": 3,
            "unrecognized": "not intended for the audience",
        },
    }
    assert enterprise_view.execution_notes(manifest) == [
        "Provider-free dry run. No model provider was invoked.",
        "Narrative checks pending (3). Required actor-visible source fields were unavailable.",
    ]
    assert enterprise_view.execution_notes({**manifest, "ordinary_narrative_pending": {}}) == [
        "Provider-free dry run. No model provider was invoked."
    ]
