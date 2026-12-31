import pytest

from anvil.rlgym.catalog import bank_snapshot, datasets, registry
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.suites import dataset_suite


@pytest.fixture
def reset_fixture(monkeypatch):
    def operation(tool, table, columns):
        return {"tool_id": tool, "operation_id": tool, "output_schema": {"properties": {"items": {"items": {
            "properties": {key: {"x-source": f"env.{table}.{key}"} for key in columns},
        }}}}}

    spec = {
        "input": {"record_type": "case"},
        "schema": {"collections": [
            {"name": "case", "primary_key": ["case_id"], "fields": [{"name": "case_id"}, {"name": "clock_now"}]},
            {"name": "library_sops", "fields": [{"name": "text"}]},
        ]},
        "operations": [
            operation("policy.read", "library_policies", ("rule_id", "text")),
            operation("sop.read", "library_sops", ("sop_id", "text")),
            {"tool_id": "clock.wait", "operation_id": "clock.wait"},
        ],
    }
    service = {"id": "adi-bank-environment", "catalog_id": "synthetic-bank@1", "catalog_version": 5}
    case = {"case_id": "fixture", "case_kind": "synthetic"}
    bank = {"revision": 1, "release_id": "release"}
    library = {
        "rules": [{"rule_id": "P1", "kind": "policy", "versions": [
            {"version": 1, "text": "Approved policy", "requirement_check": {"private": "grader only"}},
        ]}],
        "sops": [
            {"sop_id": "S1", "text": "Approved SOP", "title": "Undeclared"},
            {"sop_id": "S2", "text": "Restricted SOP", "access_scope": "restricted"},
        ],
    }
    export = {"project_id": "authoring-project", "rule_library": {
        "source_project_id": "authoring-project", "export_id": "library-export", "revision": 3,
        "library": library, "sha256": jcs_sha256(library),
    }, "tasks": []}
    pin = {
        "id": "dataset", "sha256": "dataset-hash", "version": 2,
        "document": {"bank": bank, "cases": [case]},
        "suite": {"project": {"id": "project", "export_sha256": jcs_sha256(export)},
                  "environment": {"id": "env", "image_digest": "image", "version": 2}},
    }
    manifest = {"suite": {"id": "suite"}, "dataset": {"id": "dataset", "sha256": "dataset-hash"},
                "environment": {"version_id": "env", "registry_image_digest": "image"}}
    payload = {"records": {"case": [{"case_id": "fixture", "clock_now": "2026-06-10T12:00:00+00:00"}],
                           "library_sops": [{"text": "Bank decoy"}]}}
    monkeypatch.setattr(dataset_suite, "dataset_pin", lambda *_: pin)
    monkeypatch.setattr(bank_snapshot, "verify", lambda _: None)
    monkeypatch.setattr(datasets, "snapshot_pin", lambda _: True)
    monkeypatch.setattr(datasets, "records", lambda *_: payload)
    monkeypatch.setattr(registry, "registration_entry", lambda *_: {
        "spec": spec, "version": {"image_recipe": {"environment_service": service}},
    })

    class ExportStore:
        def execute(self, sql, params):
            assert "projects.v4_export_snapshots" in sql
            assert params == ("ws", "project", pin["suite"]["project"]["export_sha256"])
            return self

        def fetchone(self):
            return {"document": export}

    def reset():
        pin["suite"]["environment"]["spec_sha256"] = jcs_sha256(spec)
        return content.load_dataset_episode(
            ExportStore(), "ws", manifest, "fixture",
            {"steps": [{"reads": ["env.case.case_id", "env.library_sops.text"]}]},
        )

    return reset, spec, service, export, pin, payload


def test_dataset_reset_projects_pinned_library_and_bounds_clock(reset_fixture):
    reset, *_ = reset_fixture
    block, sent = reset()
    library = block["library_revision"]
    assert library["id"] == "library-export" and library["version"] == "3"
    assert library["body"] == {
        "rules": [{"rule_id": "P1", "versions": [{"text": "Approved policy", "effective": {}}]}],
        "sops": [{"sop_id": "S1", "text": "Approved SOP"}],
    }
    assert library["sha256"] == sent["library_revision"] == jcs_sha256(library["body"])
    assert block["case"]["body"]["collections"] == {"case": [{"case_id": "fixture"}]}
    assert block["read_scope"] == [
        "env.case.case_id", "env.library_policies.rule_id", "env.library_policies.text",
        "env.library_sops.sop_id", "env.library_sops.text",
    ]
    assert block["clock"] == {"now": "2026-06-10T12:00:00+00:00", "time_zone": "UTC",
                              "horizon": "2026-06-17T12:00:00+00:00"}
    assert sent["clock"] == jcs_sha256(block["clock"])


@pytest.mark.parametrize("catalog,declare_tools", [(3, True), (4, False), (5, False)])
def test_dataset_reset_legacy_or_unselected_tools_keep_prior_shape(reset_fixture, catalog, declare_tools):
    reset, spec, service, export, _, _ = reset_fixture
    service["catalog_version"] = catalog
    if not declare_tools:
        spec["operations"] = []
    export.clear()  # No library lookup for these resets.
    block, sent = reset()
    assert set(block) == set(sent) == {"environment_spec", "case", "read_scope"}


def test_dataset_reset_refuses_export_and_library_hash_mismatches(reset_fixture):
    reset, _, _, export, pin, _ = reset_fixture
    export["rule_library"]["library"]["sops"][0]["text"] = "Changed"
    with pytest.raises(GymError, match="approved Scope export failed verification"):
        reset()
    pin["suite"]["project"]["export_sha256"] = jcs_sha256(export)
    with pytest.raises(GymError, match="approved task library failed verification"):
        reset()


def test_dataset_reset_clock_wait_does_not_need_library_and_requires_pinned_start(reset_fixture):
    reset, spec, _, export, _, payload = reset_fixture
    spec["operations"] = spec["operations"][-1:]
    export.clear()
    assert "library_revision" not in reset()[0]
    del payload["records"]["case"][0]["clock_now"]
    with pytest.raises(GymError, match="no valid simulated clock start"):
        reset()
