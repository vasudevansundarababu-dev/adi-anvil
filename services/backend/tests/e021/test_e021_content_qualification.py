"""Studio's stage 6 (G6): a content-at-reset version qualified end to end on a disposable, fully migrated PostgreSQL,
never the stack's. The record's qualification content is fetched from Studio by hash into the shared store (the real
fetch, verify and store), the content checks run on the shared engine (the unit tests' in-memory double stands in for
the container; nothing is started), and the receipt is written. Run as test_e021_content_store.py says (E021_DB=1).
Synthetic content only."""

import os
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row
from test_e021_content_store import _guard

from anvil.rlgym import integrations
from anvil.rlgym.catalog import registry
from anvil.rlgym.runs import content, images, openenv

# The same engine double and synthetic content as the unit tests (one statement of the engine contract).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import test_rlgym_e022_content_qualification_unit as shared  # noqa: E402


def _owner():
    return psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True, row_factory=dict_row)


@pytest.fixture
def version(monkeypatch):
    """A released content-at-reset version in the registry mirror (a fresh contract id, so nothing clashes)."""
    _guard()
    # Unique content per run: the store is append-only, so a fixed envelope would already be there the second time.
    nonce = uuid.uuid4().hex
    spec = shared.envelope({**shared.SPEC["body"], "nonce": nonce}, "environment_spec", "test-env", major=2)
    case = shared.envelope({**shared.CASE["body"], "nonce": nonce}, "dataset_case", "test-cases.R-17")
    profile = shared.envelope({**shared.PROFILE["body"], "nonce": nonce}, "profile", "studio.test-bank", pins=())
    store = {e["sha256"]: e for e in (spec, case, profile)}

    def pin(e):
        return {k: e[k] for k in ("id", "version", "sha256")}

    accepts = {"environment_spec": pin(spec), "qualification": {"case": pin(case), "profile": pin(profile)}}
    key = "it-e022-engine-" + uuid.uuid4().hex[:8]
    vid = f"{key}@1"
    reg = "http://127.0.0.1:65530"
    v = {"id": vid, "contract_id": key, "version": 1, "spec_sha256": "d" * 64, "image_digest": shared.DIGEST,
         "seed_ref": "test-cases@1", "seed_sha256": "c" * 64, "seed_family": "test", "runtime_profile": "openenv",
         "tools": 2, "operations": shared.OPERATIONS, "image_recipe": shared._recipe()}
    with _owner() as c:
        assert registry._upsert_version(c, v, 1, "registered", reg) == []
    # The live record is read for accepts_content and its declared schema (the mirror keeps neither).
    record = {"id": vid, "accepts_content": accepts}
    monkeypatch.setattr(integrations, "registry_get", lambda path, **kw: record)
    monkeypatch.setattr(registry, "registry_get", lambda path, **kw: record)
    # Studio's content API by hash, serving the synthetic envelopes.
    served = []
    monkeypatch.setattr(integrations, "content_by_hash",
                        lambda owner, sha: served.append((owner, sha)) or store[sha])
    # The engine: its image is present with the registered id, and the container is the in-memory double.
    engine = shared.SharedEngine()
    the_bridge = shared.bridge(engine)
    monkeypatch.setattr(openenv, "local_image_id", lambda ref: shared.DIGEST)
    monkeypatch.setattr(openenv, "start_container", lambda label, image_id: "qual-test")
    monkeypatch.setattr(openenv, "Bridge", lambda container, port, deadline, session=None: the_bridge)
    monkeypatch.setattr(images, "stop_instance", lambda container: None)
    return vid, engine, served, (spec, case, profile)


def test_a_content_at_reset_version_is_qualified_with_the_content_its_record_names(version):
    vid, engine, served, (spec, case, profile) = version
    out = registry.qualify(vid)
    assert out["result"] == "qualified" and out["failure_class"] is None and out["mode"] == openenv.MODE
    assert [c["name"] for c in out["checks"]] == ["identity", "health", "content_reset", "subject_read", "write_state",
                                                  "reset", "state_cleared", "pending_cleared"]
    assert out["checks"][0]["evidence"]["content"] == {"environment_spec": content.ref(spec), "case": content.ref(case),
                                                       "profile": content.ref(profile)}
    # The spec, case and profile were fetched from Studio by hash, each once, and kept in the shared store.
    assert sorted(served) == sorted(("studio", e["sha256"]) for e in (spec, case, profile))
    with _owner() as c:
        stored = c.execute(
            """SELECT content_type, workspace_id, fetched_by FROM catalog.content_items WHERE sha256 = ANY(%s)""",
            ([spec["sha256"], case["sha256"], profile["sha256"]],),
        ).fetchall()
        receipt = c.execute(
            "SELECT * FROM catalog.qualification_receipts WHERE receipt_id=%s", (out["receipt_id"],)
        ).fetchone()
    assert {r["content_type"] for r in stored} == {"environment_spec", "dataset_case", "profile"}
    assert all(r["workspace_id"] is None for r in stored)
    assert receipt["result"] == "qualified" and receipt["subject_id"] == vid and receipt["mode"] == openenv.MODE
    # Two content resets, each with the spec, the case and the profile; never an empty one.
    assert [set(r["content"]) for r in engine.resets] == [{"environment_spec", "case", "profiles"}] * 2
    # A second qualification reads the stored envelopes (re-verified) and fetches nothing again.
    served.clear()
    assert registry.qualify(vid)["result"] == "qualified" and served == []
