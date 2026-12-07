"""E-022 §5: the content store (migration 084) on a disposable, fully migrated PostgreSQL, never the stack's.

Run with E021_DB=1 and DATABASE_URL / MIGRATION_DATABASE_URL pointing at a disposable database whose name ends in
"_local" on a port other than the stack's 5542 (the E-017 proof database works: tests/e017/conftest.py says how to
start one), migrated to 084. Synthetic content only.
"""

import os
import uuid
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg.rows import dict_row

from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content

# No owner app is ever reached from these tests: each fakes the content, registry and package reads it needs, and an
# unfaked one fails against this closed loopback port instead of reading a running Studio or Authoring (1 Dec 2026: two
# unfaked reads by id and version reached the local Authoring and got 404s).
NO_OWNER = "http://127.0.0.1:9"


def _guard():
    if os.environ.get("E021_DB") != "1":
        pytest.skip(
            "E-021 database tests: set E021_DB=1 with a disposable database (see the docstring)"
        )
    for name in ("DATABASE_URL", "MIGRATION_DATABASE_URL"):
        u = urlsplit(os.environ.get(name, ""))
        if u.port in (None, 5542) or not (u.path or "").endswith("_local"):
            pytest.exit(
                f"{name} must point at a disposable database, never the stack's (port {u.port})", 3
            )
    for name in ("RLGYM_STUDIO_URL", "RLGYM_FORGE_URL"):
        os.environ[name] = NO_OWNER


@pytest.fixture
def two_workspaces():
    _guard()
    ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as c:
        for w in ids:
            c.execute(
                "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'E-021 test','dev')",
                (w, "it-e021-" + w[:8]),
            )
    return ids


def app(ws):
    """The RL Gym's own role (anvil_app, row-level security on), scoped to one workspace."""
    c = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
    c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
    return c


def env(body, content_type="dataset_case", major=1, cid=None):
    return {
        "schema_version": "adi.content.v1",
        "content_type": content_type,
        "id": cid or f"t/{uuid.uuid4().hex[:8]}",
        "version": "1",
        "sha256": content.content_sha256(body, content_type),
        "owner_app": "studio",
        "body_schema": f"urn:adi-labs:content:{content_type}:v{major}",
        "approval": {"state": "approved"},
        "pins": [],
        "body": body,
    }


def test_shared_content_is_stored_once_and_read_back_verified(two_workspaces):
    a, b = two_workspaces
    case = env({"subject": {"collection": "cases", "id": "INV-101"}, "nonce": uuid.uuid4().hex})
    with app(a) as c:
        assert content.put(c, case) == content.ref(case)
        content.put(c, case)  # idempotent
        c.commit()
    with app(b) as c:  # shared content is visible to every workspace
        got = content.get(c, "dataset_case", case["sha256"], b)
        assert got["body"] == case["body"]
        n = c.execute(
            "SELECT count(*) n FROM catalog.content_items WHERE sha256=%s", (case["sha256"],)
        ).fetchone()["n"]
        assert n == 1


def test_a_workspaces_own_content_is_invisible_to_another(two_workspaces):
    a, b = two_workspaces
    profile = env({"entity": "next-bank-us", "nonce": uuid.uuid4().hex}, "profile")
    profile["owner_app"] = "authoring"
    with app(a) as c:
        content.put(c, profile, workspace_id=a, fetched_by="test")
        c.commit()
        assert content.get(c, "profile", profile["sha256"], a)["id"] == profile["id"]
    with app(b) as c:
        assert content.get(c, "profile", profile["sha256"], b) is None
    with app(b) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        content.put(
            c, profile, workspace_id=a
        )  # writing into another workspace is refused by row-level security


def test_stored_content_is_final(two_workspaces):
    a, _ = two_workspaces
    case = env({"nonce": uuid.uuid4().hex})
    with app(a) as c:
        content.put(c, case)
        c.commit()
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        with pytest.raises(psycopg.errors.RaiseException):
            owner.execute(
                "UPDATE catalog.content_items SET version='2' WHERE sha256=%s", (case["sha256"],)
            )
        with pytest.raises(psycopg.errors.RaiseException):
            owner.execute("DELETE FROM catalog.content_items WHERE sha256=%s", (case["sha256"],))


def test_a_body_that_no_longer_matches_its_pin_is_refused_on_read(two_workspaces):
    """Defense in depth: even with the final-row guard, a read re-hashes. Seeded with the guard bypassed (owner,
    replica mode) to simulate a tampered row."""
    a, _ = two_workspaces
    good = env({"amount": 12000, "nonce": uuid.uuid4().hex})
    bad = {**good, "body": {**good["body"], "amount": 9000}}  # same claimed sha256, different body
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute("SET session_replication_role = replica")
        from psycopg.types.json import Jsonb

        owner.execute(
            """INSERT INTO catalog.content_items(sha256,workspace_id,content_type,content_id,version,owner_app,body_schema,
                 envelope,fetched_by) VALUES(%s,NULL,'dataset_case',%s,'1','studio',%s,%s,'test')""",
            (good["sha256"], good["id"], good["body_schema"], Jsonb(bad)),
        )
    with app(a) as c, pytest.raises(GymError) as e:
        content.get(c, "dataset_case", good["sha256"], a)
    assert e.value.code == "HASH_MISMATCH"


def test_no_owner_app_is_reachable_from_these_tests():
    """An unfaked read fails here, against a closed port: it never reaches a running Studio or Authoring."""
    _guard()
    from anvil.rlgym import integrations

    assert integrations.studio_url() == integrations.forge_url() == NO_OWNER
    for owner, code in (("studio", "REGISTRY_UNAVAILABLE"), ("authoring", "FORGE_UNAVAILABLE")):
        with pytest.raises(GymError) as e:
            integrations.content_by_identity(owner, "profile", "it-anyone", "1", timeout=2)
        assert e.value.code == code
