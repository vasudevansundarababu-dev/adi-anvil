"""D-105: the LLM judge's calibration set is written from the cases of the dataset the evals are made ready with.

A V4 environment version carries no cases (principle 7: one Synthetic Bank), so Studio's
`/registry/versions/<id>/cases` answers 404 for it and Make evals ready blocked every judge rule with "Not in the
registry". With a dataset version, the cases now come from that dataset: facts from the bank snapshot it pins, right
answers from the newest verified case proof of that same dataset (writer only; the judge never sees them).

Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres. Studio is faked in-process; mock writer, no model calls.
"""

from unittest.mock import patch
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb
from test_req_m4_llm_judge_store import ADMIN_URL, JUDGES, project, scratch  # noqa: F401

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres")

from test_req_m4_llm_judge import ENTRIES, NEED, STEP  # noqa: E402

from anvil.rlgym import integrations  # noqa: E402
from anvil.rlgym.common import GymError, system_scope  # noqa: E402
from anvil.rlgym.judge import calibration_set as sets  # noqa: E402
from anvil.rlgym.judge import readiness  # noqa: E402
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE  # noqa: E402
from anvil.rlgym.judge.providers import MockWriter  # noqa: E402
from anvil.rlgym.plugins.contract import jcs_sha256  # noqa: E402

RELEASE = "acdce0f3-b0e4-45bd-ac71-b11cf043b6e0"
REVISION = 3
V4_VERSION = str(uuid4())  # a second, newer V4 environment version: Studio holds no cases against it
CASE_IDS = [f"SYN-CASE-{n:05d}" for n in range(1, 7)]
SPLITS = ["teach", "check", "locked_test", "teach", "check", "teach"]


def records_of(case_id):
    return {"party": [{"party_id": "P-" + case_id[-3:], "age": 40}], "account": [{"product": "checking"}]}


class FakeStudio:
    """Studio's registry as the RL Gym reads it: 404 for any environment version's cases (as for V4), and the bank
    snapshot's case records under the publication route the dataset proof uses."""

    def __init__(self):
        self.paths = []

    def __call__(self, path, params=None, **_):
        self.paths.append(path)
        if path.startswith("/versions/"):
            raise GymError("NOT_FOUND", "Not in the registry")
        prefix = f"/v4/publications/{RELEASE}/cases/"
        assert path.startswith(prefix) and params == {"case_kind": "individual", "revision": REVISION}
        case_id = path[len(prefix):]
        document = {"records": records_of(case_id), "profile": {"kind": "individual"}}
        return {"revision": REVISION, "case_id": case_id, **document, "sha256": jcs_sha256(document)}


@pytest.fixture
def gym(project):  # noqa: F811
    return project


@pytest.fixture
def studio():
    fake = FakeStudio()
    with patch.object(integrations, "registry_get", fake):
        yield fake


def _answer(case_id):
    return {"ready": True, "summary": f"Open the account for {case_id}.", "missing": []}


def seed(gym, *, proven=CASE_IDS, other_dataset=False, tamper=False, revision=REVISION):
    """An environment made ready on a V4 version, a dataset version, and a Make evals ready receipt with its proof."""
    ws, pid = gym["ws"], gym["pid"]
    with system_scope(ws) as c:
        c.execute(
            """INSERT INTO catalog.environment_readiness_jobs
               (workspace_id,project_id,version_id,registry,release_id,actor_id,actor_name,state)
               VALUES (%s,%s,%s,'http://127.0.0.1:19180',%s,'admin','Fixture RL Admin','succeeded')""",
            (ws, pid, V4_VERSION, RELEASE),
        )
        version = c.execute(
            "SELECT coalesce(max(version),0)+1 AS v FROM catalog.dataset_versions WHERE workspace_id=%s AND project_id=%s",
            (ws, pid),
        ).fetchone()["v"]
        document = {
            "bank": {"release_id": RELEASE, "revision": REVISION, "model_ref": "banking-canonical@4"},
            "cases": [{"case_id": cid, "case_kind": "individual", "variation": "P-" + cid[-3:], "split": split}
                      for cid, split in zip(CASE_IDS, SPLITS)],
            "case_set_name": "Fixture set", "sampling_seed": 1, "check_share": 15, "test_share": 15,
            "stratify_by": ["application_type"],
        }
        data = c.execute(
            """INSERT INTO catalog.dataset_versions(workspace_id,project_id,version,document,sha256,saved_by,actor_name)
               VALUES (%s,%s,%s,%s,%s,'admin','Fixture RL Admin') RETURNING id""",
            (ws, pid, version, Jsonb(document), jcs_sha256(document)),
        ).fetchone()["id"]
        cases = []
        for cid in CASE_IDS:
            if cid in proven:
                cases.append({"case_id": cid, "answers": {"r": "open"}, "failures": {}, "proof_sha256": "a" * 64,
                              "right_answer": _answer(cid), "reference": {"decision": "open", "case": cid}})
            else:
                cases.append({"case_id": cid, "answers": {}, "failures": {"r": "Waits for rule approval"},
                              "right_answer": {"ready": False, "summary": "Right answer not ready", "missing": []}})
        proof = {"dataset_sha256": "f" * 64 if other_dataset else jcs_sha256(document), "bank_revision": revision,
                 "export_sha256": "e" * 64, "environment_id": V4_VERSION, "cases": cases}
        proof = {"receipt": proof, "sha256": jcs_sha256(proof)}
        job = c.execute(
            """INSERT INTO catalog.eval_readiness_jobs
               (workspace_id,project_id,actor_id,actor_name,export_id,eval_set,state,dataset_version_id)
               VALUES (%s,%s,'admin','Fixture RL Admin',%s,'{}','succeeded',%s) RETURNING id""",
            (ws, pid, "e" * 64, data),
        ).fetchone()["id"]
        receipt = {"status": "Blocked", "work": [], "dataset_readiness": None, "case_checks": proof}
        c.execute(
            "INSERT INTO catalog.eval_readiness_receipts(job_id,workspace_id,receipt,sha256) VALUES (%s,%s,%s,%s)",
            (job, ws, Jsonb(receipt), "0" * 64 if tamper else jcs_sha256(receipt)),
        )
    return str(data)


def bank_cases(gym, dataset_version_id=None):
    with system_scope(gym["ws"]) as c:
        return readiness.bank_cases(c, gym["ws"], gym["pid"], dataset_version_id)


def test_req_d105_environment_route_404s_for_a_v4_version(gym, studio):
    """The failure K1 hit: with no dataset, the environment's registry is read, and a V4 version has no cases."""
    seed(gym)
    with pytest.raises(GymError) as raised:
        bank_cases(gym)
    assert raised.value.message == "Not in the registry"
    assert studio.paths == [f"/versions/{V4_VERSION}/cases"]


def test_req_d105_dataset_cases_come_from_the_bank_with_proven_answers(gym, studio):
    data = seed(gym)
    cases = bank_cases(gym, data)
    # Locked test cases stay out; every other case is proven, in the dataset's order.
    assert [c["case_id"] for c in cases] == [cid for cid, s in zip(CASE_IDS, SPLITS) if s != "locked_test"]
    assert cases[0]["facts"] == records_of(CASE_IDS[0])
    assert cases[0]["right_answer"] == {"decision": "open", "case": CASE_IDS[0]}
    assert not any(p.startswith("/versions/") for p in studio.paths)


def test_req_d105_only_proven_cases_and_only_this_datasets_proof(gym, studio):
    data = seed(gym, proven=CASE_IDS[:2])
    assert [c["case_id"] for c in bank_cases(gym, data)] == CASE_IDS[:2]
    for kwargs in ({"other_dataset": True}, {"tamper": True}, {"revision": REVISION + 1}, {"proven": []}):
        data = seed(gym, **kwargs)
        with pytest.raises(GymError) as raised:
            bank_cases(gym, data)
        assert raised.value.code == "CONFLICT" and "No proven dataset case" in raised.value.message, kwargs


def test_req_d105_a_dataset_of_another_project_is_not_read(gym, studio):
    with pytest.raises(GymError) as raised:
        bank_cases(gym, str(uuid4()))
    assert raised.value.code == "NOT_FOUND"


def test_req_d105_make_ready_writes_the_sets_from_the_dataset(gym, studio):
    """End to end through prepare(): the judge item is no longer blocked by the registry, and both sets are written
    from the dataset's proven cases. The writer gets the right answer; nothing else does."""
    data = seed(gym)
    seen = []

    class Writer(MockWriter):
        def write(self, case, cover, omit):
            seen.append(case)
            return super().write(case, cover, omit)

    job = {"workspace_id": gym["ws"], "project_id": gym["pid"], "export_id": "e" * 64,
           "actor_name": "Fixture RL Admin", "dataset_version_id": data}
    work = [{"evaluator_id": 13, "step": STEP["name"], "field": "result_kind", "status": "Blocked", "gap": "x"}]
    compiled = {"template": {"steps": [STEP], "setup_needs": [NEED]}}
    with patch.object(readiness, "configured_judges", return_value=JUDGES):
        readiness.prepare(job, work, compiled, ENTRIES,
                          make_writers=lambda *_: {ANTHROPIC: Writer(GOOGLE), GOOGLE: Writer(ANTHROPIC)})
    item = work[0]
    assert item["gap"] != "Not in the registry" and item["status"] != "Blocked", item
    proven = {cid for cid, s in zip(CASE_IDS, SPLITS) if s != "locked_test"}
    assert seen and {case["case_id"] for case in seen} <= proven
    assert all(case["right_answer"]["decision"] == "open" for case in seen)
    with system_scope(gym["ws"]) as c:
        for family in (ANTHROPIC, GOOGLE):
            row = sets.latest_set(c, gym["ws"], item["judge_version_id"], family)
            assert row, family
            assert {i["source"]["case_id"] for i in row["document"]["items"]} <= proven
            assert "right_answer" not in str(row["document"]["items"])
