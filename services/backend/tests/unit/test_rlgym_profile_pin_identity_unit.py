"""UC1 v4 export refusal (3 Dec 2026, exp-259008a2dd70e725). Two Authoring projects published bank profiles with the
same body. Project A's nb-us v1 was later replaced (no longer approved); project B's nb-us v1 is approved and pinned by
B's export. By hash, Authoring serves the earliest identity of the body, A's v1. The RL Gym refused B's export on A's
approval before it read B's own profile.

The rule now: approval, hash and owner are checked on the pinned identity. An envelope served by hash under another
identity is only a pointer: it can't refuse the pin, and it is never stored or used. No database; fake owner API."""

import copy

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content

BODY = {"bank": "Northbridge US", "time_zone": "America/Chicago", "risk_appetite": "moderate"}


def envelope(project, state="approved", owner="authoring", body=BODY):
    env = {
        "schema_version": content.ENVELOPE_SCHEMA,
        "content_type": "profile",
        "id": f"{project}.nb-us",
        "version": "1",
        "owner_app": owner,
        "body_schema": content.BODY_SCHEMA.format(type="profile", major=1),
        "approval": {"state": state},
        "body": body,
    }
    env["sha256"] = content.content_sha256(body, "profile")
    return env


OLD = envelope("prj_old", state="superseded")  # project A: replaced by later versions
NEW = envelope("prj_new")  # project B: the pinned one, approved


@pytest.fixture
def store(monkeypatch):
    kept = []
    monkeypatch.setattr(content, "get", lambda *a, **k: None)
    monkeypatch.setattr(content, "put", lambda c, env, **k: kept.append(copy.deepcopy(env)))
    return kept


def owner(*identities, by_hash):
    reads = []

    def read_hash(app, sha):
        reads.append(("by-hash", sha))
        return copy.deepcopy(by_hash)

    def read_identity(app, content_type, cid, version):
        reads.append(("by-identity", cid, version))
        for e in identities:
            if (e["id"], e["version"]) == (cid, str(version)):
                return copy.deepcopy(e)
        raise GymError("NOT_FOUND", f"no {cid} v{version}")

    return read_hash, read_identity, reads


def fetch(pinned, read_hash, read_identity):
    return content.fetch(
        None,
        "authoring",
        "profile",
        content.ref(pinned),
        "ws",
        fetched_by="export",
        fetcher=read_hash,
        identity_fetcher=read_identity,
    )


def test_two_projects_with_one_body_each_pin_their_own_profile(store):
    assert OLD["sha256"] == NEW["sha256"]
    read_hash, read_identity, reads = owner(OLD, NEW, by_hash=OLD)
    got = fetch(NEW, read_hash, read_identity)
    assert content.ref(got) == content.ref(NEW) and got["approval"]["state"] == "approved"
    assert reads == [("by-hash", NEW["sha256"]), ("by-identity", "prj_new.nb-us", "1")]
    assert [content.ref(e) for e in store] == [
        content.ref(NEW)
    ]  # the old project's envelope is never kept


@pytest.mark.parametrize("state", ["superseded", "draft", "retired"])
def test_the_other_identitys_state_never_refuses_the_pin(store, state):
    read_hash, read_identity, _ = owner(NEW, by_hash={**OLD, "approval": {"state": state}})
    assert content.ref(fetch(NEW, read_hash, read_identity)) == content.ref(NEW)


def test_the_other_identitys_owner_never_refuses_the_pin(store):
    read_hash, read_identity, _ = owner(NEW, by_hash=envelope("prj_old", owner="studio"))
    assert content.ref(fetch(NEW, read_hash, read_identity)) == content.ref(NEW)


@pytest.mark.parametrize(
    "problem, code",
    [
        ("not approved", "CONFLICT"),
        ("another owner", "VALIDATION_FAILED"),
        ("not served", "NOT_FOUND"),
        ("another body", "HASH_MISMATCH"),
    ],
)
def test_the_pinned_identity_is_still_fully_checked(store, problem, code):
    pinned = {
        "not approved": envelope("prj_new", state="draft"),
        "another owner": envelope("prj_new", owner="studio"),
        "another body": envelope("prj_new", body={**BODY, "risk_appetite": "low"}),
    }.get(problem)
    read_hash, read_identity, _ = owner(*([pinned] if pinned else []), by_hash=OLD)
    with pytest.raises(GymError) as e:
        fetch(NEW, read_hash, read_identity)
    assert e.value.code == code
    assert store == []  # nothing unverified is kept


@pytest.mark.parametrize(
    "problem, code", [("not approved", "CONFLICT"), ("another owner", "VALIDATION_FAILED")]
)
def test_served_by_hash_as_the_pinned_identity_it_is_checked_there(store, problem, code):
    served = (
        envelope("prj_new", state="draft")
        if problem == "not approved"
        else envelope("prj_new", owner="studio")
    )
    read_hash, read_identity, reads = owner(by_hash=served)
    with pytest.raises(GymError) as e:
        fetch(NEW, read_hash, read_identity)
    assert e.value.code == code and reads == [("by-hash", NEW["sha256"])] and store == []


def test_a_by_hash_answer_with_another_hash_is_still_refused(store):
    bad = {
        **OLD,
        "body": {**BODY, "bank": "Other"},
    }  # the owner's by-hash route served another body
    read_hash, read_identity, reads = owner(NEW, by_hash=bad)
    with pytest.raises(GymError) as e:
        fetch(NEW, read_hash, read_identity)
    assert e.value.code == "HASH_MISMATCH" and reads == [("by-hash", NEW["sha256"])] and store == []


def test_served_by_hash_as_pinned_and_approved_needs_no_second_read(store):
    read_hash, read_identity, reads = owner(by_hash=NEW)
    assert content.ref(fetch(NEW, read_hash, read_identity)) == content.ref(NEW)
    assert reads == [("by-hash", NEW["sha256"])]
