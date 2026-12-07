"""E-022 §5 / contracts-e022 §0, §11: the RL Gym hashes content exactly as Studio and Authoring do (RFC 8785 JCS,
the shared vectors), verifies envelopes, builds the reset `content` and checks the engine's echo."""

import base64
import hashlib
import json
from pathlib import Path

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content

VECTORS = json.loads((Path(__file__).parents[1] / "fixtures/canonical/vectors.json").read_text())[
    "vectors"
]


@pytest.mark.parametrize(
    "v", [v for v in VECTORS if v["kind"] == "canonical"], ids=lambda v: v["name"]
)
def test_jcs_reproduces_every_shared_canonical_vector(v):
    value = json.loads(v["input_text"])
    if v.get("expect_error"):  # the shared rule refuses unsafe numbers instead of rounding them
        with pytest.raises(content.CanonicalError):
            content.canonical(value)
        return
    assert content.canonical(value) == v["canonical"]
    assert hashlib.sha256(v["canonical"].encode()).hexdigest() == v["sha256"]
    assert content.content_sha256(value) == v["sha256"]


@pytest.mark.parametrize(
    "v", [v for v in VECTORS if v["kind"] == "template"], ids=lambda v: v["name"]
)
def test_template_hash_excludes_the_workflow_layout(v):
    value = json.loads(v["input_text"])
    assert content.content_sha256(value, "template") == v["sha256"]


@pytest.mark.parametrize("v", [v for v in VECTORS if v["kind"] == "bytes"], ids=lambda v: v["name"])
def test_raw_byte_hashes_match(v):
    assert hashlib.sha256(base64.b64decode(v["input_base64"])).hexdigest() == v["sha256"]


def envelope(body, content_type="dataset_case", major=1, state="approved", **extra):
    return {
        "schema_version": "adi.content.v1",
        "content_type": content_type,
        "id": "uc2-cases/I01-01",
        "version": "1",
        "sha256": content.content_sha256(body, content_type),
        "owner_app": "studio",
        "body_schema": f"urn:adi-labs:content:{content_type}:v{major}",
        "approval": {"state": state},
        "pins": [],
        "body": body,
        **extra,
    }


CASE = {
    "subject": {"collection": "cases", "id_field": "case_id", "id": "INV-101"},
    "collections": {
        "cases": [{"case_id": "INV-101"}],
        "transactions": [{"transaction_id": "TX1", "amount": 12000}],
    },
}


def test_a_verified_envelope_is_returned_and_any_change_is_a_hash_mismatch():
    env = envelope(CASE)
    assert content.verify(env, "dataset_case", env["sha256"]) is env
    tampered = {
        **env,
        "body": {
            **CASE,
            "collections": {
                **CASE["collections"],
                "transactions": [{"transaction_id": "TX1", "amount": 9000}],
            },
        },
    }
    with pytest.raises(GymError) as e:
        content.verify(tampered, "dataset_case")
    assert e.value.code == "HASH_MISMATCH"
    with pytest.raises(GymError) as e:
        content.verify(env, "dataset_case", "0" * 64)  # the pin names another version
    assert e.value.code == "HASH_MISMATCH"


def test_unknown_majors_wrong_types_and_unapproved_content_are_refused():
    with pytest.raises(GymError) as e:
        content.verify(envelope(CASE, major=2), "dataset_case")
    assert e.value.code == "CONTRACT_VERSION_UNSUPPORTED"
    with pytest.raises(GymError) as e:
        content.verify({**envelope(CASE), "schema_version": "adi.content.v9"}, "dataset_case")
    assert e.value.code == "CONTRACT_VERSION_UNSUPPORTED"
    with pytest.raises(GymError):
        content.verify(envelope(CASE), "profile")
    with pytest.raises(GymError) as e:
        content.verify(envelope(CASE, state="draft"), "dataset_case")
    assert e.value.code == "CONFLICT"
    unsafe = {
        **envelope(CASE),
        "body": {"n": 2**60},
    }  # an unsafe number is refused, never rounded into a hash
    with pytest.raises(GymError) as e:
        content.verify(unsafe, "dataset_case")
    assert e.value.code == "VALIDATION_FAILED"


def test_the_reset_content_and_what_the_engine_must_echo():
    spec, case = envelope({"tools": ["route.send"]}, "environment_spec", major=2), envelope(CASE)
    profile = envelope({"entity": "next-bank-us"}, "profile")
    script = [
        {"operation_id": "route.send", "call_n": 1, "returns": {"receipt": {"status": "rejected"}}}
    ]
    clock = {"now": "2026-11-12T09:30:00", "time_zone": "America/New_York"}
    body, sent = content.reset_content(spec, case, [profile], script, clock)
    assert set(body) == {"environment_spec", "case", "profiles", "script", "clock"}
    assert body["case"] == {k: case[k] for k in ("id", "version", "sha256", "body")}
    assert sent == {
        "environment_spec": spec["sha256"],
        "case": case["sha256"],
        "profiles": [profile["sha256"]],
        "script": content.content_sha256(script),
        "clock": content.content_sha256(clock),
    }
    echo = {f"{k}_sha256": v for k, v in sent.items()}
    assert content.check_echo(sent, {"content": {**echo, "scripted_calls": 2}}) == sent


def test_the_templates_refusals_are_sent_and_echoed_like_every_part():
    refuse = [{"operation_id": "rating.change", "reason": "Level 2 may not change a risk rating"}]
    body, sent = content.reset_content(case=envelope(CASE), refuse=refuse)
    assert body["refuse"] == refuse and sent["refuse"] == content.content_sha256(refuse)
    with pytest.raises(GymError):
        content.check_echo(sent, {"content": {"case_sha256": sent["case"]}})  # refuse not echoed


def test_nothing_to_send_keeps_the_reset_exactly_as_before():
    assert content.reset_content() == (None, {})
    assert content.check_echo({}, {}) is None


def test_a_missing_or_different_echo_blocks_the_episode():
    _, sent = content.reset_content(case=envelope(CASE))
    with pytest.raises(GymError) as e:
        content.check_echo(sent, {})
    assert e.value.code == "CONTENT_BLOCKED"
    with pytest.raises(GymError) as e:
        content.check_echo(sent, {"content": {"case_sha256": "f" * 64}})
    assert e.value.code == "CONTENT_BLOCKED" and "case" in e.value.message


def test_keys_never_go_to_the_engine():
    with pytest.raises(GymError):
        content.reset_content(case=envelope({**CASE, "expected": {"decision": "x"}}))
    with pytest.raises(GymError):
        content.reset_content(
            case=envelope(CASE), script=[{"operation_id": "route.send", "expected": "x"}]
        )


def test_the_subject_comes_from_the_case_and_kyc_cases_have_none():
    assert content.subject_line(CASE) == "Under review: cases INV-101"
    assert content.subject_line({"collections": {}}) is None and content.subject_line(None) is None


def test_content_reads_by_hash_take_the_rl_gyms_key_alone(monkeypatch):
    """contracts-e022 §0.3: each owner serves GET /api/v1/content/by-hash/{sha256}, read with the RL Gym's Bearer key and
    no other header (Studio, 30 Nov). A 404 is NOT_FOUND, a 409 HASH_MISMATCH, anything else the owner's unavailability."""
    import httpx
    import pytest

    from anvil.rlgym import integrations
    from anvil.rlgym.common import GymError

    seen, answer = [], {"status": 200}

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, headers=None):
            seen.append((url, headers))
            return httpx.Response(answer["status"], json={"id": "x"})

    monkeypatch.setattr(integrations.httpx, "Client", Client)
    monkeypatch.setenv("RLGYM_STUDIO_URL", "http://127.0.0.1:8211")
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")
    h = "c" * 64
    assert integrations.content_by_hash("studio", h) == {"id": "x"}
    url, headers = seen[-1]
    assert url == f"http://127.0.0.1:8211/api/v1/content/by-hash/{h}"
    assert set(headers) == {"Authorization"} and headers["Authorization"].startswith("Bearer ")
    integrations.content_by_hash("authoring", h)
    assert seen[-1][0] == f"http://127.0.0.1:8212/api/v1/content/by-hash/{h}" and set(
        seen[-1][1]
    ) == {"Authorization"}
    for status, code in ((404, "NOT_FOUND"), (409, "HASH_MISMATCH"), (503, "REGISTRY_UNAVAILABLE")):
        answer["status"] = status
        with pytest.raises(GymError) as e:
            integrations.content_by_hash("studio", h)
        assert e.value.code == code
    with pytest.raises(GymError):
        integrations.content_by_hash(
            "studio", "../../etc"
        )  # a hash is 64 lower-case hex, never a path


def test_content_reads_by_id_and_version_encode_both_as_path_segments(monkeypatch):
    """contracts-e022 §0.3: GET /api/v1/content/{type}/{id}/versions/{version}, the read that answers which envelope a
    pinned identity is when one body is published under several (1 Dec 2026). The id and version are encoded whole, so
    neither can become a path of its own; the answers map as by hash."""
    import httpx
    import pytest

    from anvil.rlgym import integrations
    from anvil.rlgym.common import GymError

    seen, answer = [], {"status": 200}

    class Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, headers=None):
            seen.append((url, headers))
            return httpx.Response(answer["status"], json={"id": "x"})

    monkeypatch.setattr(integrations.httpx, "Client", Client)
    monkeypatch.setenv("RLGYM_STUDIO_URL", "http://127.0.0.1:8211")
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")
    assert integrations.content_by_identity(
        "studio", "environment_spec", "aml-uc2-test-env", 3
    ) == {"id": "x"}
    url, headers = seen[-1]
    assert (
        url == "http://127.0.0.1:8211/api/v1/content/environment_spec/aml-uc2-test-env/versions/3"
    )
    assert set(headers) == {"Authorization"} and headers["Authorization"].startswith("Bearer ")
    integrations.content_by_identity("authoring", "profile", "../../a b/c", "1/2")
    assert (
        seen[-1][0]
        == "http://127.0.0.1:8212/api/v1/content/profile/..%2F..%2Fa%20b%2Fc/versions/1%2F2"
    )
    for status, code in ((404, "NOT_FOUND"), (409, "HASH_MISMATCH"), (503, "REGISTRY_UNAVAILABLE")):
        answer["status"] = status
        with pytest.raises(GymError) as e:
            integrations.content_by_identity("studio", "dataset_case", "ds.R-1", "4")
        assert e.value.code == code
    for bad in (
        ("studio", "../x", "id", "1"),
        ("studio", "profile", "", "1"),
        ("studio", "profile", "id", "v" * 41),
        ("nobody", "profile", "id", "1"),
    ):
        with pytest.raises(GymError) as e:
            integrations.content_by_identity(*bad)
        assert e.value.code == "VALIDATION_FAILED"
