from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog import dataset_requests, datasets, eval_readiness, request_versions
from anvil.rlgym.common import Actor, Ctx, GymError


def test_confirmation_rejects_other_people(monkeypatch):
    monkeypatch.setattr(datasets, "project_scope", lambda *_: ("release", ["kind"]))
    c = Mock()
    c.execute.return_value.fetchone.return_value = {"evidence": {
        "export_sha256": "export", "studio_design": {"variants": []},
        "requested_by_id": "other",
    }}
    ctx = Ctx(c, {"id": "workspace"}, Actor("requester", "person", "Person", "rl_engineer"))
    with pytest.raises(GymError) as caught:
        dataset_requests.enqueue(ctx, "project", "request")
    assert caught.value.code == "FORBIDDEN"
    assert c.execute.call_count == 1


def test_engineer_cannot_save_a_dataset_or_initiate_general_readiness():
    ctx = Ctx(Mock(), {"id": "workspace"}, Actor("requester", "person", "Person", "rl_engineer"))
    for action, args in ((datasets.save, ({},)), (eval_readiness.enqueue, ("other-dataset",))):
        with pytest.raises(GymError) as caught:
            action(ctx, "project", *args)
        assert caught.value.code == "FORBIDDEN"
    ctx.c.execute.assert_not_called()


def test_duplicate_in_progress_replays_the_same_append_until_studio_completes(monkeypatch):
    c = Mock()
    c.execute.return_value.fetchone.return_value = {"evidence": {}}
    job = {"request_id": "request", "workspace_id": "workspace"}
    append = {"path": "/append", "body": {"person": {"id": "original-requester"}}}
    receipt = {"cases": [{"case_id": "case", "proof_sha256": "proof"}]}
    job["progress"] = {"append": append, **receipt}
    studio = Mock(side_effect=[
        GymError("REGISTRY_UNAVAILABLE", "timed out"),
        GymError("VALIDATION_FAILED", "still running", {"studio_code": "IDEMPOTENCY_IN_PROGRESS"}),
        {"case_ids": ["case"]},
    ])
    monkeypatch.setattr(dataset_requests.integrations, "registry_post", studio)
    record = Mock()
    monkeypatch.setattr(dataset_requests, "_record", record)
    for _ in range(2):
        dataset_requests._advance(c, job)
        _, job["progress"] = record.call_args.args
        assert job["progress"]["retry_after"]
    dataset_requests._advance(c, job)
    assert record.call_args.args[2] == {**receipt, "added": {"case_ids": ["case"]}, "_library_answers": {}}
    assert studio.call_args_list == [studio.call_args] * 3


def test_append_preserves_the_saved_customer_split():
    original = {"sampling_seed": 10, "check_share": 15, "test_share": 15,
                "cases": [{"case_id": "existing", "case_kind": "kind",
                           "variation": "customer", "split": "locked_test"}]}
    bank = {"case_kinds": ["kind"], "cases": [
        {"case_id": "added", "case_kind": "kind", "subject_party_id": "customer"},
    ]}
    updated = request_versions._with_added_cases(original, bank, {"count": 1}, {"case_ids": ["added"]})
    assert {case["case_id"]: case["split"] for case in updated["cases"]} == {
        "existing": "locked_test", "added": "locked_test",
    }
