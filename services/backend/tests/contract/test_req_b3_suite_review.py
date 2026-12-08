from types import SimpleNamespace
from uuid import uuid4

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suites import service
from anvil.rlgym.v3.compiled_bundle import bundle_sha256


@pytest.fixture
def activation():
    envelope = {"template": {"key": "fixture", "version": 2, "sha256": "a" * 64}}
    digest = bundle_sha256(envelope)
    protocol = {"studio_evidence_sha256": digest, "environment_version": "fixture@1"}
    protocol_digest = jcs_sha256(protocol)
    envelope["metric_protocol_ref"] = {"sha256": protocol_digest}
    return {
        "bundle_sha256": digest,
        "protocol_sha256": protocol_digest,
        "envelope": envelope,
        "protocol": protocol,
        "receipt": {"state": "active"},
    }


class SuiteRows:
    def __init__(self, activation, *, state="draft"):
        self.activation = activation
        self.state = state
        self.updates = []

    def execute(self, sql, params):
        if "SELECT * FROM suites.suite_versions" in sql:
            result = {
                "state": self.state,
                "planned_on_env_version": "fixture@1",
                "project_id": "project",
            }
        elif "JOIN catalog.compiled_bundles" in sql:
            result = self.activation
        elif "SELECT governed_scope FROM suites.data_plans" in sql:
            result = {"governed_scope": None}
        elif "UPDATE suites.data_plans" in sql:
            self.updates.append(params[0].obj)
            result = {"suite_version_id": params[-1]}
        else:
            raise AssertionError(sql)
        return SimpleNamespace(fetchone=lambda: result)


def test_req_i5_req_b3_suite_protocol_comes_from_verified_studio_activation(activation):
    rows = SuiteRows(activation)
    result = service.load_studio_metric_protocol(rows, "ws", uuid4(), activation["bundle_sha256"])
    assert rows.updates == [activation["protocol"]]
    assert result == {
        "bundle_sha256": activation["bundle_sha256"],
        "protocol_sha256": activation["protocol_sha256"],
    }


def test_req_i5_req_b3_changed_protocol_and_saved_suite_do_not_write(activation):
    saved = SuiteRows(activation, state="saved")
    with pytest.raises(GymError, match="saved suite version is final"):
        service.load_studio_metric_protocol(saved, "ws", uuid4(), activation["bundle_sha256"])

    rows = SuiteRows(activation)
    activation["protocol"]["environment_version"] = "substituted@2"
    with pytest.raises(GymError, match="verified Studio activation"):
        service.load_studio_metric_protocol(rows, "ws", uuid4(), activation["bundle_sha256"])
    assert saved.updates == rows.updates == []


def test_req_p1_explicit_v3_scope_binds_an_unbound_pilot_draft(activation):
    rows = SuiteRows(activation)
    pending = {"state": "draft", "planned_on_env_version": "pending", "project_id": "project"}
    with pytest.raises(GymError, match="different environment"):
        service._verified_protocol_activation(rows, "ws", pending)
    assert (
        service._verified_protocol_activation(rows, "ws", pending, allow_unbound=True) == activation
    )

    mismatched = {**pending, "planned_on_env_version": "other@1"}
    with pytest.raises(GymError, match="different environment"):
        service._verified_protocol_activation(rows, "ws", mismatched, allow_unbound=True)


def test_req_i7_req_b3_reference_denies_non_admin_before_loading_truth(monkeypatch):
    from anvil.rlgym.projects import service as projects

    monkeypatch.setattr(
        projects, "get_project_row", lambda *_: {"config": {"bundle_sha256": "a" * 64}}
    )
    monkeypatch.setattr(
        projects, "project_compilation", lambda *_: pytest.fail("loaded protected truth")
    )
    actor = SimpleNamespace(kind="person", profile="viewer")
    with pytest.raises(GymError, match="Only workspace Admins"):
        service.compiled_reference(SuiteRows(None), "ws", actor, uuid4())


def test_req_b3_suite_counts_use_pinned_coverage_rows(monkeypatch):
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.v3 import compiled_bundle

    protocol = {"cases": [{"case_id": "selected"}]}
    activation = {"envelope": {"metric_protocol_ref": {"sha256": jcs_sha256(protocol)}}}
    monkeypatch.setattr(projects, "get_project_row", lambda *_: {})
    monkeypatch.setattr(projects, "project_compilation", lambda *_: activation)
    monkeypatch.setattr(
        compiled_bundle,
        "review_tables",
        lambda *_: {
            "coverage": [
                {
                    "row_id": "selected-row",
                    "withheld_tools": ["lookup"],
                    "injection": False,
                    "held_out": True,
                },
                {"row_id": "other-row", "withheld_tools": [], "injection": True, "held_out": True},
            ],
            "dry_run": {
                "ordinary_cases": [
                    {"case_id": "selected", "row_id": "selected-row"},
                    {"case_id": "other", "row_id": "other-row"},
                ]
            },
        },
    )
    counts = service._compiled_cohort_counts(
        None, "workspace", "project", {"enterprise_metrics": protocol}
    )
    assert counts == {"ordered_cases": 1, "withheld": 1, "injection": 0, "held_out": 1}
    assert (
        service._compiled_cohort_counts(
            None, "workspace", "project", {"enterprise_metrics": {"cases": [{"case_id": "other"}]}}
        )
        is None
    )


def test_req_b3_variant_counts_follow_selected_case_ids_and_preserve_zero():
    from anvil.rlgym.v3.compiled_bundle import variant_counts

    original = {"case_id": "origin-case", "seed_id": "shared"}
    renamed = {"case_id": "renamed-case", "seed_id": "shared"}
    tables = {
        "variant_cohorts": {
            "original": [original],
            "renamed": [renamed],
            "withheld": [renamed],
            "injection": [],
        }
    }
    assert variant_counts({}, ["renamed-case"]) is None
    assert variant_counts(tables, ["renamed-case", "renamed-case"]) == {
        "original": 0,
        "renamed": 1,
        "withheld": 1,
        "injection": 0,
    }
    with pytest.raises(GymError, match="do not cover"):
        variant_counts(tables, ["not-compiled"])
    with pytest.raises(GymError, match="flags disagree"):
        variant_counts(
            {
                "variant_cohorts": {
                    **tables["variant_cohorts"],
                    "withheld": [{**renamed, "seed_id": "other"}],
                }
            },
            ["renamed-case"],
        )
