from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.runs import service
from anvil.rlgym.v3 import governed_run


@pytest.mark.parametrize(
    "marker",
    [
        {"dry_run": {"synthetic_control": True}},
        {"coverage_approvals": {"approver": {"approver_kind": "fixture", "role": "fixture_admin"}}},
        {"release_approval": {"approver": {"approver_kind": "fixture", "role": "fixture_admin"}}},
    ],
)
def test_req_e5_a59_fixture_approved_normal_run_is_refused_without_legacy_dispatch(
    monkeypatch, marker
):
    digest = "a" * 64
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = {"config": {"bundle_sha256": digest}}
    context = SimpleNamespace(
        c=connection, ws="workspace", actor=Actor("fixture-admin", "person", "Fixture", "admin")
    )
    monkeypatch.setattr(
        governed_run,
        "project_compilation",
        lambda *_: {"receipt": {"state": "active"}, "bundle_sha256": digest},
    )
    monkeypatch.setattr(governed_run, "review_tables", lambda _: marker)
    legacy = Mock(side_effect=AssertionError("legacy launch called"))
    monkeypatch.setattr(service, "_next_id", legacy)
    request = {"project_id": "prj_fixture", "suite_version_id": "does-not-select-a-fixture"}
    check = service.admission_check(context, request)
    assert check["passed"] is False and "only through dry_run" in check["items"][0]["detail"]
    with pytest.raises(GymError, match="Normal v3 admission refused") as error:
        service.start(context, request)
    assert error.value.details["items"][0]["detail"] == check["items"][0]["detail"]
    legacy.assert_not_called()


def test_req_e5_a60_proposed_model_is_refused_even_without_fixture_marker(monkeypatch):
    digest = "a" * 64
    context = SimpleNamespace(c=Mock(), ws="fixture")
    monkeypatch.setattr(
        governed_run,
        "project_compilation",
        lambda *_: {"receipt": {"state": "active"}, "bundle_sha256": digest},
    )
    monkeypatch.setattr(
        governed_run,
        "review_tables",
        lambda _: {"v3_release_inputs": {"canonical_model": {"status": "proposed"}}},
    )
    report = governed_run.admission(context, {"config": {"bundle_sha256": digest}}, {})
    assert report["passed"] is False
    assert "proposed Studio canonical model" in report["items"][0]["detail"]
