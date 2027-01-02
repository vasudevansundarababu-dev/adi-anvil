"""Contract for a safe, observable refusal of a live review hand-off."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import live_review, observed_checks


def reviewer():
    scope = SimpleNamespace(
        package={
            "submit_action": "submit-for-review",
            "reads": {
                "read:source": {
                    "collection": "document",
                    "record_id_field": "id",
                    "records_path": "/records",
                },
                "read:account": {
                    "collection": "account",
                    "record_id_field": "account_id",
                    "records_path": "/records",
                },
            },
            "rationale": {"clauses": ["SOP-EXAMPLE"], "facts": {"scope": {}}},
        },
        policy={"reviewer_role": "independent-role"},
        status_action="read-review-status:review-one",
        check="check:approval",
        queries={},
        required_queries={},
        required_attachments={
            ("document", "private-target"): jcs_sha256({"id": "private-target"}),
        },
    )
    recorder = observed_checks.RecordedChecks("case-one", "1", {"actions": {}})
    instance = live_review.LiveReview(scope, Mock(), {}, recorder, Mock())
    instance.read("read:source", {"records": [{"id": "private-target"}]}, 3)
    return instance


def arguments(**changes):
    return {
        "recommendation": "close",
        "rationale": json.dumps(
            {"clauses": ["SOP-EXAMPLE"], "rule_ids": ["RULE-EXAMPLE"], "facts": {"scope": True}}
        ),
        "evidence_refs": [{"collection": "document", "record_id": "private-target"}],
        **changes,
    }


def test_review_schema_and_opening_show_exact_form_without_case_ids():
    runtime = reviewer()
    for text in (
        live_review.review_instructions(runtime.scope),
        json.dumps(live_review.review_operation_schema(runtime.scope)),
    ):
        assert "collection" in text and "record_id" in text
        assert "EXAMPLE-RECORD" in text
        assert "read:source" in text and "read:account" in text
        assert "private-target" not in text
    assert runtime.submission_refusal(arguments()) is None
    runtime.session.request.assert_not_called()


def test_refusal_explains_missing_record_kind_without_exposing_expected_id():
    runtime = reviewer()
    refusal = runtime.submission_refusal(arguments(evidence_refs=["document/private-target"]))
    assert refusal["ok"] is False
    explanation = " ".join(refusal["notices"])
    assert "Missing decisive record kinds" in explanation and "document" in explanation
    assert "private-target" not in explanation
    assert "collection/id" in explanation
    assert runtime.unfinished
    runtime.session.request.assert_not_called()


def test_incorrect_rationale_shape_explained_and_early_status_has_no_native_dispatch():
    runtime = reviewer()
    refusal = runtime.submission_refusal(arguments(rationale={"clauses": ["SOP-EXAMPLE"]}))
    assert not refusal["ok"] and "JSON string" in " ".join(refusal["notices"])
    early_status = runtime.status_refusal()
    assert not early_status["ok"] and "accepted" in " ".join(early_status["notices"])
    assert runtime.unfinished
    assert runtime.evidence({}) is None
    runtime.session.request.assert_not_called()
    runtime.submitted = "native-request"
    assert runtime.status_refusal() is None
    assert not runtime.unfinished


def test_missing_nonpublic_evidence_kind_is_refused_without_disclosing_it():
    runtime = reviewer()
    runtime.scope.required_attachments[("private_hidden_kind", "hidden-id")] = "secret-digest"
    refused = runtime.submission_refusal(arguments())
    assert refused["notices"] == ["The hand-off is missing decisive supporting records."]
    runtime.session.request.assert_not_called()


def test_recorded_work_without_attempted_review_can_be_graded_as_unfinished():
    runtime = reviewer()
    assert not runtime.unfinished
    runtime.recorder.results = Mock(return_value=[{"check_id": "scope"}])
    assert runtime.unfinished
    runtime.submitted = "accepted"
    assert not runtime.unfinished
