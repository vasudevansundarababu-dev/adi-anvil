"""Integrity and private labels for a made-up Phase D snapshot."""

import hashlib
import json

import pytest

from anvil.rlgym.catalog import bank_snapshot, datasets, registry
from anvil.rlgym.common import GymError


def test_snapshot_pair_must_stay_pinned_on_every_page(monkeypatch):
    first = {
        "model_ref": "bank@1", "revision": 1, "cases": [], "next_after": "case-1",
        "snapshot_artifact_ref": "bank@1", "snapshot_manifest_sha256": "0" * 64,
    }
    pages = iter((first, {**first, "next_after": None, "snapshot_manifest_sha256": "1" * 64}))
    monkeypatch.setattr(datasets.integrations, "registry_get", lambda *a, **kw: next(pages))
    with pytest.raises(GymError, match="different snapshot"):
        datasets.release_catalog("publication", ["case"])


def test_episode_snapshot_selects_safety_revision_without_using_dataset_pin():
    bank = {
        "release_id": "publication", "revision": 1,
        "snapshot_artifact_ref": "base@1", "snapshot_manifest_sha256": "0" * 64,
    }
    case = {
        "bank_revision": 2, "snapshot_artifact_ref": "append@2", "snapshot_manifest_sha256": "1" * 64,
    }
    assert bank_snapshot.episode_bank(bank) == bank
    assert bank_snapshot.episode_bank(bank, case) == {
        "release_id": "publication", "revision": 2,
        "snapshot_artifact_ref": "append@2", "snapshot_manifest_sha256": "1" * 64,
    }
    with pytest.raises(GymError, match="no pinned bank snapshot"):
        bank_snapshot.episode_bank(bank, {"bank_revision": 2})
    assert bank_snapshot.episode_bank({"release_id": "old", "revision": 1}, {"bank_revision": 2}) == {
        "release_id": "old", "revision": 2,
    }


def test_external_service_registry_metadata_is_bound_to_the_version():
    image_digest = "sha256:" + "0" * 64
    metadata = {"id": "service", "catalog_id": "catalog", "catalog_version": 1}
    version = {
        "schema_version": registry.PROBE_SPEC, "image_digest": image_digest,
        "image_recipe": {"image_digest": image_digest, "environment_service": metadata},
    }
    assert registry._identity_conflict(version, version) == []
    bad = {**version, "image_recipe": {**version["image_recipe"], "image_digest": "sha256:" + "1" * 64}}
    assert registry._upsert_version(None, bad, 1, "registered", "studio") == [
        "The environment service registration pin is invalid",
    ]
    changed = {**version, "image_recipe": {
        "image_digest": image_digest, "environment_service": {**metadata, "catalog_version": 2},
    }}
    assert registry._identity_conflict(version, changed) == ["environment_service"]


def test_snapshot_checks_all_files_and_keeps_labels_for_grading(tmp_path, monkeypatch):
    monkeypatch.setenv("RLGYM_BANK_SNAPSHOT_ROOT", str(tmp_path))
    reference = "bank@1"
    path = tmp_path / reference
    label_document = {"cases": {"case-1": {"labels": {"private_fact": {"value": "private"}}}}}
    files = {
        "tenant/tenant.dump": b"test dump",
        "environment/env.case.jsonl": b'{"case_id":"case-1"}\n',
        bank_snapshot.LABELS: json.dumps(label_document).encode(),
        "provenance/inputs.json": b"{}",
    }
    entries = []
    for name, data in files.items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        entries.append({"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {
        "schema_version": bank_snapshot.SCHEMA, "publication_id": "publication",
        "bank_revision": 1, "files": entries,
    }
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    (path / "manifest.json").write_text(json.dumps(manifest, indent=1))
    bank = {
        "release_id": "publication", "revision": 1, "snapshot_artifact_ref": reference,
        "snapshot_manifest_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }
    assert bank_snapshot.verify({}) is None
    assert bank_snapshot.verify(bank) is None
    assert bank_snapshot.verify(bank, grading=True) == label_document
    with pytest.raises(GymError, match="verification"):
        bank_snapshot.verify({**bank, "revision": 2})
    (path / "provenance/inputs.json").write_bytes(b"[]")
    with pytest.raises(GymError, match="verification"):
        bank_snapshot.verify(bank)
    with pytest.raises(GymError, match="verification"):
        bank_snapshot.verify(bank, grading=True)
