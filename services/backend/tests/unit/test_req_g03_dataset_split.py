from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog import datasets, registry, retirement
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.suites import dataset_safety, dataset_suite


def sample():
    return [
        {
            "case_id": f"case-{n}",
            "case_kind": "review" if n < 12 else "follow-up",
            "subject_party_id": f"customer-{n % 12}",
            "other_party_ids": ["shared-other-party"],
        }
        for n in range(24)
    ]


def test_req_g03_a_customer_never_crosses_parts():
    rows = sample()
    cases = datasets.customer_split(rows, 123, 15, 20)
    assert cases == datasets.customer_split(list(reversed(rows)), 123, 15, 20)
    assert {row["split"] for row in cases} == {"teach", "check", "locked_test"}
    assert {row["case_id"] for row in cases} == {row["case_id"] for row in rows}
    for subject in {row["subject_party_id"] for row in rows}:
        assert len({row["split"] for row in cases if row["variation"] == subject}) == 1


def test_req_g03_save_refuses_case_without_customer(monkeypatch):
    rows = sample()
    rows[11]["subject_party_id"] = None
    monkeypatch.setattr(datasets, "bank_catalog", lambda *_: {"revision": 0, "cases": rows})
    ctx = SimpleNamespace(actor=SimpleNamespace(profile="admin"))
    with pytest.raises(GymError, match="Case case-11 has no subject customer"):
        datasets.save(
            ctx,
            "project",
            {
                "case_ids": [row["case_id"] for row in rows],
                "case_set_name": "Training sample",
            },
        )


@pytest.mark.parametrize(("part", "gap"), [
    ("dataset", "Make a complete set of answers for the current fact map."),
    ("eval set", "The current Authoring export has not produced an approved eval plan."),
])
def test_create_suite_reports_the_unready_parts_gap(monkeypatch, part, gap):
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = {"name": "Fixture"}
    ctx = SimpleNamespace(c=connection, ws="workspace")
    monkeypatch.setattr(dataset_suite, "require_writable_project", lambda *_: None)
    monkeypatch.setattr(dataset_safety, "draft", lambda *_: {"enabled": False, "revision": 0})
    monkeypatch.setattr(datasets, "project_scope", lambda *_: ("release", None))
    monkeypatch.setattr(retirement, "require_release", lambda *_: None)
    monkeypatch.setattr(dataset_suite, "_parts", lambda *_: {part: {"ready": False, "work": [{"gap": gap}]}})

    with pytest.raises(GymError) as refused:
        dataset_suite.create(ctx, "project", "dataset")

    assert refused.value.code == "CONFLICT"
    assert refused.value.message == f"The {part} part needs to be Ready. {gap}"


def test_req_g01_reset_reads_the_suite_bank_snapshot(monkeypatch):
    environment = {
        "input": {"record_type": "review"},
        "schema": {
            "collections": [
                {
                    "name": "review",
                    "primary_key": ["id"],
                    "fields": [{"name": "id"}],
                }
            ]
        },
    }
    env = {
        "id": "environment-v2",
        "version": 2,
        "spec_sha256": jcs_sha256(environment),
        "image_digest": "sha256:" + "a" * 64,
    }
    dataset = {
        "id": "dataset-4",
        "sha256": "b" * 64,
        "version": 4,
        "suite": {"environment": env},
        "document": {
            "bank": {"release_id": "fixture-release", "revision": 3},
            "cases": [{"case_id": "case-11", "case_kind": "review"}],
        },
    }
    monkeypatch.setattr(dataset_suite, "dataset_pin", lambda *_: dataset)
    monkeypatch.setattr(registry, "registration_entry", lambda *_: {"spec": environment})
    calls = []

    def read(*args):
        calls.append(args)
        return {"records": {"review": [{"id": "case-11"}]}, "profile": None}

    monkeypatch.setattr(datasets, "records", read)
    manifest = {
        "suite": {"id": "suite-4"},
        "dataset": {"id": dataset["id"], "sha256": dataset["sha256"]},
        "environment": {"version_id": env["id"], "registry_image_digest": env["image_digest"]},
    }
    block, sent = content.load_episode(object(), "workspace", manifest, {"case_id": "case-11"})
    assert calls == [("fixture-release", "review", "case-11", 3)]
    assert block["case"]["body"]["subject"]["id"] == "case-11"
    assert sent["case"] == block["case"]["sha256"]
    with pytest.raises(GymError, match="outside the suite"):
        content.load_episode(object(), "workspace", manifest, {"case_id": "outside"})
