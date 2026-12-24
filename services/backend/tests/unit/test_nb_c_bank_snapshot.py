"""Integrity and private labels for a made-up Phase D snapshot."""

import base64
import hashlib
import json
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from pypdf import PdfWriter
from reportlab.pdfgen.canvas import Canvas

from anvil.rlgym.catalog import bank_snapshot, datasets, registry, tenant_scan
from anvil.rlgym.catalog.tenant_runtime import CheckedBridge
from anvil.rlgym.common import GymError
from anvil.rlgym.suite_runs.episode import Session
from anvil.rlgym.suite_runs.mock_agent import EpisodeError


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


@pytest.fixture
def recorded_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("RLGYM_BANK_SNAPSHOT_ROOT", str(tmp_path))
    reference = "bank@1"
    path = tmp_path / reference
    label_document = {
        "schema_version": "adi.bank-dataset.labels.v1",
        "about": "A private description",
        "cases": {"case-1": {"labels": {"truth_private_fact": {
            "value": True, "planted_by": "A private planting", "recipe": "A private recipe",
        }, "truth_decisive_evidence_gap": {
            "value": True, "recipe": "laundering and not withheld_decisive_record",
        }, "truth_single_identifier": {
            "value": 1, "recipe": "explanation_planted",
        }, "truth_plain_word": {
            "value": False, "recipe": "typology",
        }}}},
    }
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

    def pin(leak_check):
        if leak_check is not None:
            manifest["leak_check"] = leak_check
        canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        (path / "manifest.json").write_text(json.dumps(manifest, indent=1))
        return {
            "release_id": "publication", "revision": 1, "snapshot_artifact_ref": reference,
            "snapshot_manifest_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
        }

    return path, label_document, pin


@pytest.mark.parametrize("environment_scan", ["environment rows", "environment/env.case"])
def test_snapshot_checks_all_files_and_keeps_labels_for_grading(recorded_snapshot, environment_scan):
    path, label_document, pin = recorded_snapshot
    bank = pin({"result": "pass", "hits": 0, "searched": ["tenant dump", environment_scan]})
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


@pytest.mark.parametrize("leak_check", [
    None,
    {"result": "pass", "hits": 0, "searched": ["environment/env.case"]},
    {"result": "pass", "hits": 0, "searched": ["tenant dump", "environment/env.other"]},
    {"result": "FAIL", "hits": 0, "searched": ["tenant dump", "environment rows"]},
    {"result": "pass", "hits": 1, "searched": ["tenant dump", "environment rows"]},
    {"result": "pass", "hits": False, "searched": ["tenant dump", "environment rows"]},
])
def test_snapshot_refuses_without_a_passing_tenant_and_environment_scan(recorded_snapshot, leak_check):
    _, _, pin = recorded_snapshot
    with pytest.raises(GymError, match="verification"):
        bank_snapshot.verify(pin(leak_check))


def test_stage_restore_only_copies_verified_runtime_files(recorded_snapshot, tmp_path):
    snapshot, _, pin = recorded_snapshot
    bank = pin({"result": "pass", "hits": 0, "searched": ["tenant dump", "environment rows"]})
    staging = tmp_path / "runtime"
    staging.mkdir()
    bank_snapshot.stage_restore(bank, staging)
    assert sorted(path.relative_to(staging).as_posix() for path in staging.rglob("*") if path.is_file()) == [
        "environment/env.case.jsonl", "tenant/tenant.dump",
    ]
    (staging / "tenant/tenant.dump").write_bytes(b"modified copy")
    assert (snapshot / "tenant/tenant.dump").read_bytes() == b"test dump"


@pytest.mark.parametrize("marker", [
    "TRUTH_PRIVATE_FACT", "truth_map_alias", "A private description", "A private planting",
    "A private recipe", "adi.bank-dataset.labels.v1", "truth_direct_map_alias",
    "laundering and not withheld_decisive_record", "withheld_decisive_record", "explanation_planted",
])
def test_restored_tenant_scan_refuses_keys_and_text(recorded_snapshot, marker):
    _, _, pin = recorded_snapshot
    bank = pin({"result": "pass", "hits": 0, "searched": ["tenant dump", "environment rows"]})
    fact_map = {"facts": {"truth_fact": {"maps": [
        {"status": "dataset_label", "compute": {"key": "truth_map_alias"}},
    ]}, "truth_direct_fact": {"from": "dataset_label", "compute": {"key": "truth_direct_map_alias"}}}}
    with pytest.raises(GymError, match="private truth-label scan") as failure:
        tenant_scan.require_clean(bank, fact_map, lambda dump: dump.write(marker.encode()))
    assert marker not in failure.value.message


def test_restored_tenant_scan_allows_ordinary_typed_values(recorded_snapshot):
    _, _, pin = recorded_snapshot
    bank = pin({"result": "pass", "hits": 0, "searched": ["tenant dump", "environment rows"]})
    tenant_scan.require_clean(bank, {}, lambda dump: dump.write(
        b"INSERT INTO flags VALUES (true, false, 1, 'laundering typology withheld_decisive_recording');"
    ))


def test_document_response_scans_attachment_bytes_and_metadata(recorded_snapshot):
    _, _, pin = recorded_snapshot
    bank = pin({"result": "pass", "hits": 0, "searched": ["tenant dump", "environment rows"]})
    guard = tenant_scan.LabelGuard(bank, {})
    marked = base64.b64encode(b"PDF body with withheld_decisive_record").decode()
    safe = base64.b64encode(b"PDF body with ordinary evidence").decode()
    guard.require_response({"attachment": {"encoding": "base64", "data": safe}})
    with pytest.raises(GymError, match="private truth-label scan"):
        guard.require_response({"attachment": {"encoding": "base64", "data": marked}})
    with pytest.raises(GymError, match="private truth-label scan"):
        guard.require_response({"attachment": {"encoding": "base64", "data": safe, "truth_private_fact": True}})


@pytest.mark.parametrize("kind", ["private", "bom", "leading", "zip", "clean", "blank", "stub", "broken", "binary"])
def test_pdf_scan_covers_restored_documents_and_tool_responses(recorded_snapshot, tmp_path, kind):
    _, _, pin = recorded_snapshot
    bank = pin({"result": "pass", "hits": 0, "searched": ["tenant dump", "environment rows"]})
    guard = tenant_scan.LabelGuard(bank, {})
    data = b"%PDF-1.4\n%%EOF\n" if kind == "stub" else b"%PDF-1.4\nstream\n"
    if kind in {"private", "bom", "leading", "zip", "clean"}:
        plain = BytesIO()
        canvas = Canvas(plain, pageCompression=0)
        text = "Ordinary evidence" if kind == "clean" else "truth_private_fact"
        canvas.drawString(50, 50, text)
        canvas.save()
        writer = PdfWriter(clone_from=plain)
        writer.pages[0].compress_content_streams()
        output = BytesIO()
        writer.write(output)
        data = output.getvalue()
        assert text.encode() not in data
    if kind == "bom":
        data = b"\xef\xbb\xbf" + data
    if kind == "leading":
        data = b"leading document bytes\n" + data
    if kind == "zip":
        archive = BytesIO()
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zf:
            zf.writestr("document.pdf", data)
        data = archive.getvalue()
    if kind == "binary":
        data = b"\x00\x01\xff"
    if kind == "blank":
        output = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.write(output)
        data = output.getvalue()
    directory = tmp_path / "staged"
    path = directory / "tenant/content/documents/example.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    attachment = {"name": path.name, "encoding": "base64", "data": base64.b64encode(data).decode()}
    response = {"status": 200, "body": {"observation": {"state": "completed", "output": {"attachment": attachment}}}}
    bridge = CheckedBridge(SimpleNamespace(call=lambda *args: response), guard)
    session = Session(bridge, {}, 1, {}, label_guard=guard)

    def scan_tenant():
        return guard.require_tenant(lambda dump: dump.write(b"clean SQL"), directory)

    refusal_patterns = {
        "private": "private truth-label scan",
        "bom": "private truth-label scan",
        "leading": "private truth-label scan",
        "broken": "example.pdf.*contains a stream",
        "zip": "archive.*example.pdf",
        "binary": "binary.*example.pdf",
    }
    if kind in refusal_patterns:
        message = refusal_patterns[kind]
        with pytest.raises(GymError, match=message):
            scan_tenant()
        with pytest.raises(EpisodeError, match=message):
            session.act("document.read", {})
    else:
        assert scan_tenant() == (["tenant/content/documents/example.pdf"] if kind == "stub" else [])
        assert guard.require_response(response) == (["example.pdf"] if kind == "stub" else [])
        assert session.act("document.read", {})["output"]["attachment"] == attachment
        if kind == "stub":
            del attachment["name"]
            assert guard.require_response(response) == ["tenant/content/documents/example.pdf"]


@pytest.mark.parametrize("subject_party_id", ["withheld_decisive_record", "explanation_planted", "ordinary-party"])
def test_tool_refuses_label_only_recipe_text_before_returning_a_case(recorded_snapshot, subject_party_id):
    _, _, pin = recorded_snapshot
    bank = pin({"result": "pass", "hits": 0, "searched": ["tenant dump", "environment rows"]})
    # Same case-row field used by the reproduced Studio response.
    output = {"records": {"case": [{"subject_party_id": subject_party_id, "active": True,
                                    "description": "laundering typology"}]}}
    bridge = SimpleNamespace(call=lambda *args: {
        "status": 200, "body": {"observation": {"state": "completed", "output": output}},
    })
    session = Session(bridge, {}, 1, {}, label_guard=tenant_scan.LabelGuard(bank, {}))
    if subject_party_id == "ordinary-party":
        assert session.act("case.read", {})["output"] == output
    else:
        with pytest.raises(EpisodeError, match="private truth-label scan") as caught:
            session.act("case.read", {})
        assert subject_party_id not in str(caught.value)
