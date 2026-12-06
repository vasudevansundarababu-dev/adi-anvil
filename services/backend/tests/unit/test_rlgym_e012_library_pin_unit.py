"""E-012 step 5: a suite or run pins one policy-library revision (id, number, sha256).

Known cases:
- no pin and an environment that carries its own library: nothing changes (empty reset, no item, same suite hash);
- the environment loads its library at run time: a pin approved for runs is required, else blocked;
- a pin no longer approved, or approved with another hash: blocked, never used;
- a pin on an environment that carries its own library: blocked;
- reset sends the pin; the environment's echo must name the same revision and hash, else the episode is blocked
  (LIBRARY_REVISION_BLOCKED: not retried, never a pass); a 4xx at reset is blocked too;
- grading reads the pinned revision's scorer copy, whose id and hash must be the pin's.
"""

import inspect

import pytest
from test_rlgym_v2_openenv_unit import Sim, _bridge, _env

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, sha
from anvil.rlgym.runs import library, library_pin, openenv, worker
from anvil.rlgym.runs import service as runs
from anvil.rlgym.suites import service as suites

A = "a" * 64
B = "b" * 64
PIN = {"revision_id": "lib-605fed3e-r4", "number": 4, "sha256": A}
REVS = [
    {"revision_id": "lib-605fed3e-r4", "number": 4, "sha256": A},
    {"revision_id": "lib-605fed3e-r3", "number": 3, "sha256": B},
]


# --- the pin itself ---------------------------------------------------------------------------------------------


def test_label_names_the_number_and_the_short_hash():
    assert library_pin.label(PIN) == "Revision 4 · aaaaaaaaaaaa"
    assert library_pin.label({"revision_id": "r-x", "sha256": B}) == "r-x · bbbbbbbbbbbb"
    assert library_pin.label(None) is None


def test_an_approved_pin_with_the_same_hash_has_no_problem():
    assert library_pin.pin_problem(PIN, REVS) is None


def test_a_pin_no_longer_approved_is_refused():
    assert "not approved for runs" in library_pin.pin_problem(PIN, REVS[1:])


def test_a_pin_listed_with_another_hash_is_refused():
    other = [{**REVS[0], "sha256": B}]
    assert "another hash" in library_pin.pin_problem(PIN, other)


def test_without_a_pin_the_reset_is_empty_as_before():
    assert library_pin.reset_body(None) is None
    assert library_pin.reset_body(PIN) == {
        "library_revision": {"revision_id": PIN["revision_id"], "sha256": A}
    }


@pytest.mark.parametrize(
    "echo",
    [
        None,
        "lib-605fed3e-r4",
        {"revision_id": "lib-605fed3e-r3", "sha256": A},
        {"revision_id": "lib-605fed3e-r4", "sha256": B},
    ],
)
def test_a_missing_or_different_echo_blocks(echo):
    with pytest.raises(GymError) as e:
        library_pin.served(PIN, {"library_revision": echo})
    assert e.value.code == "LIBRARY_REVISION_BLOCKED"


def test_the_matching_echo_is_recorded():
    got = library_pin.served(PIN, {"library_revision": {**PIN, "rule_count": 202}})
    assert got == {"revision_id": PIN["revision_id"], "sha256": A, "rule_count": 202}


def test_approved_skips_malformed_rows_and_lists_newest_first(monkeypatch):
    monkeypatch.setattr(
        integrations,
        "registry_get",
        lambda path, **k: {"revisions": [REVS[1], {"revision_id": "no-hash"}, "junk", REVS[0]]},
    )
    got = library_pin.approved({"id": "kyc-judgment-openenv@6"})
    assert [r["number"] for r in got] == [4, 3]


# --- reset on Studio's simulator --------------------------------------------------------------------------------


class LibSim(Sim):
    """A simulator that loads a library revision at reset and echoes what policy.read serves."""

    def __init__(self, echo=None, refuse=False):
        super().__init__()
        self.echo, self.refuse, self.reset_bodies = echo, refuse, []

    def call(self, method, path, body=None):
        if path == "/reset":
            self.reset_bodies.append(body)
            if self.refuse:
                return {"status": 422, "body": {"code": library_pin.UNAVAILABLE}}
            out = super().call(method, path, body)
            want = (body or {}).get("library_revision")
            if want:
                out["body"]["observation"]["library_revision"] = self.echo or {
                    **want,
                    "rule_count": 202,
                }
            return out
        return super().call(method, path, body)


def _session(sim, pin=None):
    return openenv.OpenEnvSession(
        None, openenv.recipe(_env()), None, bridge=_bridge(sim), library_revision=pin
    )


def test_no_pin_sends_an_empty_reset_and_records_nothing():
    sim = LibSim()
    out = _session(sim).request({"op": "reset", "case_id": "c1"})
    assert out["ok"] and sim.reset_bodies == [None] and "library_revision" not in out


def test_the_pin_goes_in_the_reset_and_the_echo_comes_back():
    sim = LibSim()
    out = _session(sim, PIN).request({"op": "reset", "case_id": "c1"})
    assert sim.reset_bodies[0] == library_pin.reset_body(PIN)
    assert out["library_revision"] == {
        "revision_id": PIN["revision_id"],
        "sha256": A,
        "rule_count": 202,
    }


def test_an_environment_serving_another_revision_blocks_the_episode():
    sim = LibSim(echo={"revision_id": "lib-605fed3e-r3", "sha256": B})
    with pytest.raises(GymError) as e:
        _session(sim, PIN).request({"op": "reset", "case_id": "c1"})
    assert e.value.code == "LIBRARY_REVISION_BLOCKED" and "r3" in e.value.message


def test_an_image_that_ignores_the_pin_blocks_the_episode():
    class Old(
        Sim
    ):  # today's images: /reset with a body behaves as an empty one, and echoes nothing
        pass

    with pytest.raises(GymError) as e:
        _session(Old(), PIN).request({"op": "reset", "case_id": "c1"})
    assert e.value.code == "LIBRARY_REVISION_BLOCKED"


def test_an_unloadable_revision_blocks_the_episode():
    with pytest.raises(GymError) as e:
        _session(LibSim(refuse=True), PIN).request({"op": "reset", "case_id": "c1"})
    assert e.value.code == "LIBRARY_REVISION_BLOCKED"
    assert library_pin.UNAVAILABLE in e.value.message


def test_the_library_travels_inline_only_when_it_is_the_pinned_revision():
    """Studio 9a0b179: the image makes no network call, so the reset carries the library admission froze (its hash
    is the pin's). A judgment part of another revision is never sent."""
    lib = {"rules": []}
    pin = library_pin.with_library(PIN, {"library": lib, "library_sha256": A})
    assert library_pin.reset_body(pin)["library_revision"]["library"] == lib
    other = library_pin.with_library(PIN, {"library": lib, "library_sha256": B})
    assert "library" not in library_pin.reset_body(other)["library_revision"]
    assert library_pin.with_library(None, {"library": lib}) is None
    assert "library" not in library_pin.manifest_part(
        pin
    )  # the manifest and receipts carry id and hash only


@pytest.mark.parametrize(
    "status,reason",
    [
        (404, "library_revision_unavailable"),
        (409, "library_revision_unavailable"),
        (409, "library_revision_incompatible"),
    ],
)
def test_studio_refusals_block_with_their_reason(status, reason):
    class Refusing(Sim):
        def call(self, method, path, body=None):
            if path == "/reset" and body:
                return {
                    "status": status,
                    "body": {"code": "CONFLICT", "details": {"reason": reason}},
                }
            return super().call(method, path, body)

    with pytest.raises(GymError) as e:
        _session(Refusing(), PIN).request({"op": "reset", "case_id": "c1"})
    assert e.value.code == "LIBRARY_REVISION_BLOCKED" and reason in e.value.message
    assert e.value.details == {"reason": reason, "status": status}


def test_studios_echo_shape_is_accepted():
    """Studio echoes {revision_id, sha256, rule_count} at the top and in the observation; RL Gym reads the
    observation's."""
    sim = LibSim(echo={"revision_id": PIN["revision_id"], "sha256": A, "rule_count": 211})
    out = _session(sim, {**PIN, "library": {"rules": []}}).request({"op": "reset", "case_id": "c1"})
    assert out["library_revision"]["rule_count"] == 211
    assert sim.reset_bodies[0]["library_revision"]["library"] == {"rules": []}


def test_a_blocked_episode_is_never_retried_and_the_bundle_records_the_revision():
    src = inspect.getsource(worker.run_episode)
    assert '"LIBRARY_REVISION_BLOCKED"' in src  # in the no-retry codes: errored, never scored
    ex = inspect.getsource(worker.execute)
    assert (
        '"library_revision": {**library_pin.manifest_part(pinned_lib), "served": lib_served}' in ex
    )


# --- grading reads the pinned revision -----------------------------------------------------------------------------

V2 = {
    "schema_version": "adi.utility.registry-case.v2",
    "case_id": "kj-1",
    "application_type": "adult_joint",
    "facts": {},
    "parties": [],
}
LIB = {
    "library_id": "kyc-judgment.library",
    "rules": [
        {
            "rule_id": "R",
            "subject": "case",
            "versions": [
                {
                    "version": 1,
                    "text": "t",
                    "text_sha256": library.text_sha("t"),
                    "effective": {"mode": "from_date", "from": "2026-01-01"},
                    "effect": "obligation",
                    "condition": None,
                }
            ],
        }
    ],
}


def _registry(served_id, served_lib=LIB, seen=None):
    def get(path, params=None, **k):
        if seen is not None:
            seen.append((path, params))
        if path.endswith("/scenarios"):
            return {"scenarios": {}}
        if path.endswith("/policy-library"):
            return {"revision_id": served_id, "sha256": sha(served_lib), "library": served_lib}
        return {}

    return get


def test_grading_reads_the_pinned_revisions_scorer_copy(monkeypatch):
    seen = []
    monkeypatch.setattr(integrations, "registry_get", _registry(PIN["revision_id"], seen=seen))
    pin = {**PIN, "sha256": sha(LIB)}
    out = runs.env_judgment_part({"id": "kj@6"}, [V2], pin)
    assert out["library_sha256"] == sha(LIB)
    assert ("/versions/kj@6/policy-library", {"revision": PIN["revision_id"]}) in seen


def test_a_scorer_copy_of_another_revision_is_refused(monkeypatch):
    monkeypatch.setattr(integrations, "registry_get", _registry("lib-605fed3e-r3"))
    with pytest.raises(GymError) as e:
        runs.env_judgment_part({"id": "kj@6"}, [V2], {**PIN, "sha256": sha(LIB)})
    assert e.value.code == "HASH_MISMATCH"


def test_a_scorer_copy_whose_hash_is_not_the_pin_is_refused(monkeypatch):
    monkeypatch.setattr(integrations, "registry_get", _registry(PIN["revision_id"]))
    with pytest.raises(GymError) as e:
        runs.env_judgment_part({"id": "kj@6"}, [V2], PIN)  # PIN's hash is "a"*64, not the library's
    assert e.value.code == "HASH_MISMATCH"


# --- the suite: the checklist, the hash, admission -------------------------------------------------------------


class NoRows:
    """A connection whose every query returns nothing (only the pin is monkeypatched)."""

    def execute(self, sql, *a, **k):
        self.sql = sql
        return self

    def fetchone(self):
        return {"n": 1} if "count(*)" in self.sql else None

    def fetchall(self):
        return []


SV = {"id": "sv-1", "project_id": "p", "state": "draft"}


def _state(monkeypatch, pin, accepts, revisions=REVS, env=True):
    monkeypatch.setattr(suites, "library_pin", lambda c, sv_id: pin)
    monkeypatch.setattr(suites, "_bound_env", lambda *a: {"id": "kj@6"} if env else None)
    monkeypatch.setattr(library_pin, "accepts", lambda v: accepts)

    def approved(v):
        if isinstance(revisions, Exception):
            raise revisions
        return revisions

    monkeypatch.setattr(library_pin, "approved", approved)
    return suites.library_state(NoRows(), "ws", SV, with_revisions=True)


ACC = {"project_id": "605fed3e", "format": "adi.utility.policy-library.v1.1"}


def test_only_the_c1_format_studio_sends_is_accepted(monkeypatch):
    assert library_pin.format_problem(ACC) is None
    out = _state(monkeypatch, PIN, {**ACC, "format": "adi.policy-library.v1.1"})
    assert "grades only adi.utility.policy-library.v1.1" in out["problem"]


def test_studios_revision_list_shape_is_read(monkeypatch):
    """Studio 9a0b179 / 31861b5: {version_id, accepts_library, revisions: [... approved_by_role]}."""
    row = {**REVS[0], "revision_id": "plx-c4447c1b5b313d1a-r4", "approved_by_role": "admin"}
    monkeypatch.setattr(
        integrations,
        "registry_get",
        lambda path, **k: {"version_id": "kj@5", "accepts_library": ACC, "revisions": [row]},
    )
    (got,) = library_pin.approved({"id": "kj@5"})
    assert got["revision_id"] == "plx-c4447c1b5b313d1a-r4" and got["approved_by_role"] == "admin"


def test_an_environment_with_its_own_library_and_no_pin_needs_nothing(monkeypatch):
    out = _state(monkeypatch, None, None)
    assert out["problem"] is None and out["revisions"] is None


def test_a_run_time_library_without_a_pin_is_a_problem(monkeypatch):
    out = _state(monkeypatch, None, ACC)
    assert "pin a library revision" in out["problem"]
    assert [r["label"] for r in out["revisions"]] == [
        "Revision 4 · aaaaaaaaaaaa",
        "Revision 3 · bbbbbbbbbbbb",
    ]


def test_no_revision_approved_yet_says_so(monkeypatch):
    assert "no revision approved" in _state(monkeypatch, None, ACC, revisions=[])["problem"]


def test_an_approved_pin_is_usable(monkeypatch):
    out = _state(monkeypatch, PIN, ACC)
    assert out["problem"] is None and out["pinned"]["label"] == "Revision 4 · aaaaaaaaaaaa"


def test_a_pin_on_an_environment_with_its_own_library_is_a_problem(monkeypatch):
    assert "carries its own library" in _state(monkeypatch, PIN, None)["problem"]


def test_an_unreadable_revision_list_is_a_problem_not_a_pass(monkeypatch):
    down = GymError("REGISTRY_UNAVAILABLE", "Studio's registry is not answering; try again")
    assert "can't be read" in _state(monkeypatch, PIN, ACC, revisions=down)["problem"]


def test_the_checklist_adds_an_item_only_when_a_library_is_loaded_or_pinned(monkeypatch):
    _state(monkeypatch, None, None)
    assert not [
        i for i in suites.checklist(NoRows(), "ws", SV)["items"] if i["key"] == "library_revision"
    ]
    _state(monkeypatch, None, ACC)
    item = next(
        i for i in suites.checklist(NoRows(), "ws", SV)["items"] if i["key"] == "library_revision"
    )
    assert item["ok"] is False


def test_the_suite_hash_is_unchanged_without_a_pin(monkeypatch):
    monkeypatch.setattr(suites, "library_pin", lambda c, sv_id: None)
    assert "library_revision" not in suites._content(NoRows(), "sv-1")
    monkeypatch.setattr(suites, "library_pin", lambda c, sv_id: PIN)
    assert suites._content(NoRows(), "sv-1")["library_revision"] == [PIN["revision_id"], A]


def test_admission_blocks_and_freezes_through_the_suite_state():
    src = inspect.getsource(runs.admission_check)
    assert '"library_revision",' in src and "Blocked: no usable library revision is pinned" in src
    assert 'env_judgment_part(env["version"], selected, lib_pin)' in src
    assert (
        "not lib_blocked" in src
    )  # never graded on the image's own library when the pin is unusable
