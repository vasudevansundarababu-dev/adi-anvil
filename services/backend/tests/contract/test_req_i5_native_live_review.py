from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import live_review, observed_checks

CASE = "native-case"
REF = "request-submitted"
IDENTITY = {"episode_id": "native-episode", "reset_generation": 3}
POLICY = {"id": "review-1", "reviewer_role": "independent-role", "governs_action": "close"}
DOMAIN = {
    "actions": {
        "review:review-1": {"effect_class": "HUMAN_REVIEW"},
        "check:approval": {
            "effect_class": "CHECK",
            "target_type": "check",
            "target": "approval",
            "fields": [],
        },
        "route:close": {"effect_class": "CASE_ACTION"},
    }
}


def native_status(by="independent-role"):
    return {
        "review_id": REF,
        "case_id": CASE,
        "status": "approved",
        "reviewer_role": POLICY["reviewer_role"],
        "governs_action": "close",
        "decided_at": "2026-12-09T00:10:00Z",
        "history": [
            {"status": "pending_review", "by": "agent", "at": "2026-12-09T00:00:00Z"},
            {"status": "approved", "by": by, "at": "2026-12-09T00:10:00Z"},
        ],
    }


def context(status=None, *, identity=IDENTITY):
    scope = live_review.QualifiedReview(
        POLICY,
        {
            "reads": {
                "read": {
                    "collection": "document",
                    "records_path": "/records",
                    "record_id_field": "id",
                }
            }
        },
        {},
        "f" * 64,
        "check:approval",
        "read-review-status:review-1",
        {},
        {},
        10,
        {},
        "close",
    )
    recorder = observed_checks.RecordedChecks(CASE, "1", DOMAIN)
    recorder.reserve_native_review(scope.check)
    recorder.accepted_plan({"steps": [{"action": action} for action in DOMAIN["actions"]]})

    def request(command):
        if command["op"] == "snapshot":
            return {"collections": {"case_review": [status or native_status()]}}
        if command["tool"] == "case.attach_observed":
            return {
                "ok": True,
                "studio_trace_identity": identity,
                "sequence": 5,
                "output": {
                    "record": {"status": "verified", "observed_sequence": 4, **command["args"]}
                },
            }
        assert command["tool"] == "clock.wait"
        return {"ok": True, "studio_trace_identity": identity, "sequence": 7}

    session = SimpleNamespace(request=Mock(side_effect=request))
    return live_review.LiveReview(scope, session, IDENTITY, recorder, Mock())


def test_review_uses_only_cited_observed_records_and_independent_pre_route_approval():
    runtime = context()
    assert not runtime.prepare_submission(["external"])
    runtime.session.request.assert_not_called()
    record = {"id": "doc-7"}
    runtime.read("read", {"records": [record]}, 4)
    assert runtime.prepare_submission(["doc-7"])
    runtime.submitted_review({"review_id": REF})
    assert runtime.approved
    assert not runtime.recorder.submit(
        {
            "check_id": "approval",
            "value": "approved",
            "facts_used": [],
            "clauses": ["SOP"],
            "confidence": 1,
        }
    )["ok"]
    assert runtime.recorder.results() == []
    runtime.observed_status({"review": {"status": "approved"}})
    events, _ = runtime.recorder.metric_chronology()
    assert [event["effect"] for event in events] == ["HUMAN_REVIEW", "CHECK"]
    assert events[-1]["review_row_id"] == REF
    evidence = runtime.evidence({"case_review": [native_status()]})
    assert evidence["attachments_at_submission"] == {
        REF: {("document", "doc-7"): jcs_sha256(record)}
    }
    tampered = deepcopy(native_status())
    tampered["history"][-1]["by"] = "agent"
    with pytest.raises(GymError, match="Sealed review history differs"):
        runtime.evidence({"case_review": [tampered]})


def test_self_approval_or_foreign_reset_cannot_supply_authority():
    runtime = context(native_status("agent"))
    runtime.submitted_review({"review_id": REF})
    assert not runtime.approved
    runtime.observed_status({"review": {"status": "approved"}})
    assert runtime.recorder.metric_chronology()[0] == []
    foreign = context(identity={"episode_id": "other", "reset_generation": 3})
    with pytest.raises(GymError, match="exact native reset identity"):
        foreign.submitted_review({"review_id": REF})


def test_status_read_must_precede_governed_route():
    runtime = context()
    runtime.submitted_review({"review_id": REF})
    runtime.recorder.record_call(
        {
            "case_id": CASE,
            "attempt_id": "1",
            "effect": "CASE_ACTION",
            "native_action_id": "route:close",
        }
    )
    runtime.observed_status({"review": {"status": "approved"}})
    assert [e["effect"] for e in runtime.recorder.metric_chronology()[0]] == [
        "HUMAN_REVIEW",
        "CASE_ACTION",
    ]


def test_only_identical_previously_observed_records_refresh_sequence():
    runtime = context()
    binding = {"result_fields": {"document.id": {"collection": "document", "primary_key": "id"}}}
    observed = {"id": "doc-7"}
    runtime.read("read", {"records": [observed]}, 2)
    runtime.read(
        "read-other", {"records": [{"id": "unknown"}, {**observed, "changed": True}]}, 3, binding
    )
    assert set(runtime.observed) == {("document", "doc-7")}
    assert runtime.observed[("document", "doc-7")][1] == 2
    runtime.read("read-other", {"records": [observed]}, 4, binding)
    assert runtime.prepare_submission(["doc-7"])
