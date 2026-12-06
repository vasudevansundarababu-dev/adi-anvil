"""E-022 §0 (UC2–UC4 rehearsal, 1 Dec 2026): one body published under several identities, on a disposable, fully
migrated PostgreSQL (088), never the stack's. Studio released aml-uc2-test-env@3 with @2's unchanged spec, and its
content API serves one envelope by hash (the first stored) and each identity by id and version (contracts-e022 §0.3).
The store kept one envelope per hash, so the RL Gym refused @3 ("pinned as v3 is v2 by its hash"). Now another identity
of a stored body is read from the owner by id and version, must carry the pinned hash, and is kept beside the first;
a pin is always loaded, and sent at reset, as pinned. Run as test_e021_content_store.py says (E021_DB=1). Synthetic
content only."""

import copy
import os
import uuid

import psycopg
import pytest
from test_e021_content_store import _guard, app, env, two_workspaces  # noqa: F401 (fixture)

from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content


def spec(version, body):
    e = env(body, "environment_spec", major=2, cid="it-e022-env")
    return {**e, "version": str(version)}


def nobody(*a, **k):
    raise AssertionError("the owner was read, but the pinned identity is stored")


def owner_api(*envelopes):
    """Studio's content API: by hash, the first envelope stored with that body; by id and version, exactly that one."""
    reads = []

    def by_hash(owner, sha):
        reads.append(("by-hash", sha))
        return copy.deepcopy(next(e for e in envelopes if e["sha256"] == sha))

    def by_identity(owner, content_type, cid, version):
        reads.append(("by-identity", content_type, cid, version))
        for e in envelopes:
            if (e["content_type"], e["id"], str(e["version"])) == (content_type, cid, str(version)):
                return copy.deepcopy(e)
        raise GymError("NOT_FOUND", f"Studio has no {content_type} {cid} v{version}")

    return by_hash, by_identity, reads


def counts(sha):
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"]) as c:
        return tuple(
            c.execute(f"SELECT count(*) FROM catalog.{t} WHERE sha256=%s", (sha,)).fetchone()[0]
            for t in ("content_items", "content_identities")
        )


def test_a_body_released_again_under_a_new_version_is_fetched_and_kept_as_pinned(two_workspaces):  # noqa: F811
    a, _ = two_workspaces
    body = {"deployment": {"engine_id": "e", "engine_version": "1"}, "nonce": uuid.uuid4().hex}
    v2, v3 = spec(2, body), spec(3, body)
    assert v2["sha256"] == v3["sha256"]
    by_hash, by_identity, reads = owner_api(v2, v3)
    with app(a) as c:
        assert content.ref(
            content.fetch(
                c,
                "studio",
                "environment_spec",
                content.ref(v2),
                None,
                fetcher=by_hash,
                identity_fetcher=by_identity,
            )
        ) == content.ref(v2)
        got = content.fetch(
            c,
            "studio",
            "environment_spec",
            content.ref(v3),
            None,
            fetcher=by_hash,
            identity_fetcher=by_identity,
        )
        c.commit()
    # By hash the owner served v2, so v3 was read by its id and version, and it carries the pinned hash.
    assert content.ref(got) == content.ref(v3) and got["body"] == body
    assert reads == [
        ("by-hash", v2["sha256"]),
        ("by-hash", v2["sha256"]),
        ("by-identity", "environment_spec", "it-e022-env", "3"),
    ]
    assert counts(v2["sha256"]) == (
        1,
        1,
    )  # the first identity stays where it was; v3 is kept beside it
    with app(a) as c:
        # Stored now: read back as pinned, without asking the owner again.
        assert content.ref(
            content.fetch(
                c,
                "studio",
                "environment_spec",
                content.ref(v3),
                None,
                fetcher=nobody,
                identity_fetcher=nobody,
            )
        ) == content.ref(v3)
        assert (
            content.get(c, "environment_spec", v2["sha256"], a, "it-e022-env", "2")["version"]
            == "2"
        )
        assert (
            content.get(c, "environment_spec", v2["sha256"], a, "it-e022-env", 3)["version"] == "3"
        )
        assert content.get(c, "environment_spec", v2["sha256"], a, "it-e022-env", "4") is None
        assert (
            content.get(c, "environment_spec", v2["sha256"], a)["version"] == "2"
        )  # by hash alone: the first
        content.put(c, v3)  # idempotent
        c.commit()
    assert counts(v2["sha256"]) == (1, 1)


def test_the_owners_envelope_for_the_pinned_identity_must_carry_the_pinned_hash(two_workspaces):  # noqa: F811
    a, _ = two_workspaces
    body = {"nonce": uuid.uuid4().hex}
    v1 = spec(1, body)
    other = spec(2, {"nonce": uuid.uuid4().hex})  # the owner's v2 is another body
    by_hash, by_identity, _ = owner_api(v1, other)
    pinned = {**content.ref(other), "sha256": v1["sha256"]}  # pinned as v2 with v1's hash
    with app(a) as c, pytest.raises(GymError) as e:
        content.fetch(
            c,
            "studio",
            "environment_spec",
            pinned,
            None,
            fetcher=by_hash,
            identity_fetcher=by_identity,
        )
    assert e.value.code == "HASH_MISMATCH"
    assert (
        "by hash the owner serves it-e022-env v1, and its it-e022-env v2 has another hash"
        in e.value.message
    )
    assert counts(v1["sha256"]) == (0, 0)  # nothing unverified is kept


@pytest.mark.parametrize("case", ["not served", "not approved", "another owner"])
def test_an_identity_the_owner_doesnt_serve_approved_and_as_its_own_is_refused(
    two_workspaces,  # noqa: F811
    case,
):
    a, _ = two_workspaces
    body = {"nonce": uuid.uuid4().hex}
    v1, v2 = spec(1, body), spec(2, body)
    if case == "not approved":
        v2["approval"] = {"state": "draft"}
    if case == "another owner":
        v2["owner_app"] = "authoring"
    by_hash, by_identity, _ = owner_api(v1, *([] if case == "not served" else [v2]))
    with app(a) as c, pytest.raises(GymError) as e:
        content.fetch(
            c,
            "studio",
            "environment_spec",
            content.ref(v2),
            None,
            fetcher=by_hash,
            identity_fetcher=by_identity,
        )
    assert (
        e.value.code
        == {
            "not served": "NOT_FOUND",
            "not approved": "CONFLICT",
            "another owner": "VALIDATION_FAILED",
        }[case]
    )
    assert counts(v1["sha256"]) == (0, 0)


def test_two_datasets_with_the_same_case_each_keep_their_own_identity(two_workspaces):  # noqa: F811
    """Studio: "two datasets with the same content". A case_ref pins <alias>.<case id> at the dataset version."""
    a, _ = two_workspaces
    body = {
        "subject": {"collection": "case", "id_field": "case_id", "id": "R-1"},
        "nonce": uuid.uuid4().hex,
    }
    first = {**env(body, cid="it-ds-a.R-1"), "version": "1"}
    second = {**env(body, cid="it-ds-b.R-1"), "version": "4"}
    by_hash, by_identity, _ = owner_api(first, second)
    with app(a) as c:
        for e in (first, second):
            ref = {
                "dataset_alias": e["id"].split(".")[0],
                "dataset_version": e["version"],
                "case_id": "R-1",
                "sha256": e["sha256"],
            }
            assert content.ref(
                content.fetch(
                    c,
                    "studio",
                    "dataset_case",
                    ref,
                    None,
                    fetcher=by_hash,
                    identity_fetcher=by_identity,
                )
            ) == content.ref(e)
        c.commit()
    assert counts(first["sha256"]) == (1, 1)


def test_a_pinned_identity_is_loaded_and_sent_at_reset_as_pinned(two_workspaces):  # noqa: F811
    a, _ = two_workspaces
    body = {"deployment": {"engine_id": "e", "engine_version": "1"}, "nonce": uuid.uuid4().hex}
    v1, v2 = spec(1, body), spec(2, body)
    by_hash, by_identity, _ = owner_api(v1, v2)
    with app(a) as c:
        for e in (v1, v2):
            content.fetch(
                c,
                "studio",
                "environment_spec",
                content.ref(e),
                None,
                fetcher=by_hash,
                identity_fetcher=by_identity,
            )
        c.commit()
    episode = {"task_id": "t", "task_revision": 1, "case_id": "R-1"}
    with app(a) as c:
        for e in (v1, v2):
            sent, echo = content.load_episode(
                c, a, {"content": {"environment_spec": content.ref(e)}}, episode
            )
            assert {k: sent["environment_spec"][k] for k in ("id", "version")} == {
                "id": e["id"],
                "version": e["version"],
            }
            assert echo == {"environment_spec": e["sha256"]}


def test_another_identity_is_kept_in_its_workspace_and_is_final(two_workspaces):  # noqa: F811
    a, b = two_workspaces
    body = {"entity": "BANK-T", "nonce": uuid.uuid4().hex}
    p1 = {**env(body, "profile", cid="it-bank"), "owner_app": "authoring", "version": "1"}
    p2 = {**p1, "version": "2"}
    with app(a) as c:
        content.put(c, p1, workspace_id=a, fetched_by="test")
        content.put(c, p2, workspace_id=a, fetched_by="test")
        c.commit()
        assert content.get(c, "profile", p1["sha256"], a, "it-bank", "2")["version"] == "2"
    with app(b) as c:
        assert content.get(c, "profile", p1["sha256"], b, "it-bank", "2") is None
    with app(b) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
        c.execute(
            """INSERT INTO catalog.content_identities(sha256,workspace_id,content_type,content_id,version,owner_app,
                 body_schema,envelope,fetched_by) VALUES(%s,%s,'profile','it-bank','3','authoring',%s,'{}','test')""",
            (p1["sha256"], a, p1["body_schema"]),
        )
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        for sql in (
            "UPDATE catalog.content_identities SET version='9' WHERE sha256=%s",
            "DELETE FROM catalog.content_identities WHERE sha256=%s",
        ):
            with pytest.raises(psycopg.errors.RaiseException):
                owner.execute(sql, (p1["sha256"],))
