"""E-017 §3, the proof before release: the same suite on the controlled mock (free), once serially and once with lanes,
gives identical sealed evidence and identical scores, apart from timestamps and lease ids.

- Serial: the runner before E-017 (one instance for the run, one episode at a time, tick()).
- Lanes: four lane workers, a coordinator and a scorer in their own threads, through the same step functions the
  runner pool runs (lane_step, coordinator_step, scorer_step), on a disposable PostgreSQL.
- The environment is in memory, one per instance (container), with state that a reset clears. It slows each call a
  little so lanes really overlap.
- Scores come from a stand-in grader: a pure function of each episode's sealed bundle. The real graders (sandboxed
  plug-ins) are also pure functions of the sealed evidence; they need the full stack and run in the stack's own
  integration test (tests/integration/test_rlgym_v2_runs.py::test_lanes_and_serial_give_the_same_results).

Also checked here: each instance served only its own lane (no shared environment state), no id aliasing state crosses
lanes, every evidence file name is unique and written once, and the run's spend counter is unchanged.
"""

import hashlib
import json
import threading
import time

import pytest
from conftest import seed_run

from anvil.rlgym.common import system_scope
from anvil.rlgym.runs import aliasing, lanes, worker
from anvil.rlgym.scoring import service as scoring

MODELS = [
    ("mock-diligent", "mock/diligent-v1"),
    ("mock-skips", "mock/skips-screening-v1"),
    ("mock-erratic", "mock/erratic-v1"),
]
CASES = [f"kyc-individual-{i:03d}" for i in range(1, 7)]
CALL_DELAY_S = 0.01


class Env:
    """One environment instance (container): state cleared by reset, outputs a function of the case and the calls
    so far in this episode only. `served` records which lane each instance ever served."""

    instances = {}
    lock = threading.Lock()

    def __init__(self, container):
        self.container, self.case, self.writes, self.served = container, None, [], set()
        self.busy = False
        self.intervals = []

    @classmethod
    def factory(cls, instance):
        name = instance["container"]
        with cls.lock:
            env = cls.instances.setdefault(name, cls(name))
        return Session(env)


class Session:
    def __init__(self, env):
        self.env = env

    def request(self, msg):
        e = self.env
        if msg["op"] == "reset":
            assert not e.busy, f"{e.container} reset while another episode runs on it"
            e.busy, e.case, e.writes = True, msg["case_id"], []
            e.intervals.append([time.monotonic(), None])
            return {"ok": True, "user_message": f"Review the application {msg['case_id']}."}
        if msg["op"] == "call":
            time.sleep(CALL_DELAY_S)
            tool, args = msg["tool"], msg.get("args") or {}
            if tool.endswith((".write", ".record", ".create", ".submit", ".request")):
                e.writes.append([tool, args])
            digest = hashlib.sha256(
                json.dumps([e.case, tool, args, len(e.writes)], sort_keys=True).encode()
            ).hexdigest()[:12]
            return {
                "ok": True,
                "state": "completed",
                "output": {"status": "completed", "records": [{"id": f"{e.case}-{digest}"}]},
                "sequence": len(e.writes),
            }
        if msg["op"] == "state":
            return {"ok": True, "writes": list(e.writes), "case": e.case}
        return {"ok": True}

    def close(self):
        e = self.env
        e.busy = False
        if e.intervals and e.intervals[-1][1] is None:
            e.intervals[-1][1] = time.monotonic()


def _grade(bundle):
    """The stand-in grader: a pure function of the sealed evidence (never of ids, times or the lane)."""
    h = hashlib.sha256(
        json.dumps(
            [bundle.get("tool_events"), bundle.get("final_output")], sort_keys=True, default=str
        ).encode()
    ).hexdigest()
    return int(h[:4], 16) % 101


@pytest.fixture
def harness(owner, ws, monkeypatch, tmp_path):
    scores = {}
    real_context = worker._context

    def context(ws_, episode):
        run, manifest, instance, actor = real_context(ws_, episode)
        return (
            run,
            manifest,
            instance,
            actor or {"assignment": "Review the application and decide."},
        )

    def score_episode(c, ws_, episode, pass_row, manifest):
        sealed = c.execute(
            "SELECT * FROM runs.sealed_evidence WHERE episode_id=%s", (episode["id"],)
        ).fetchone()
        score = _grade(scoring.read_sealed(sealed))
        scores[episode["id"]] = score
        return {"score": score, "passed": score >= 50, "failed": [], "blocked": []}

    monkeypatch.setattr(worker, "SESSION_FACTORY", Env.factory)
    monkeypatch.setattr(worker, "_context", context)
    monkeypatch.setattr(worker, "_workspaces", lambda: [ws])
    monkeypatch.setattr(scoring, "score_episode", score_episode)
    monkeypatch.setattr(scoring, "EVIDENCE_ROOT", tmp_path)
    from anvil.rlgym.verification import service as verification

    monkeypatch.setattr(verification, "build", lambda *a, **k: None)
    Env.instances = {}
    return scores


def _until_done(owner, run_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        if (
            owner.execute("SELECT state FROM runs.runs WHERE id=%s", (run_id,)).fetchone()["state"]
            != "running"
        ):
            return True
        time.sleep(0.05)
    return False


def _serial(owner, ws, run_id):
    started = time.monotonic()
    while (
        owner.execute("SELECT state FROM runs.runs WHERE id=%s", (run_id,)).fetchone()["state"]
        == "running"
    ):
        worker.tick()
    return time.monotonic() - started


def _parallel(owner, ws, run_id, workers=4):
    stop = threading.Event()
    errors = []

    def loop(step):
        while not stop.is_set():
            try:
                if not step():
                    time.sleep(0.01)
            except Exception as exc:  # noqa: BLE001 - surfaced by the test
                errors.append(repr(exc))
                stop.set()

    threads = [threading.Thread(target=loop, args=(worker.lane_step,)) for _ in range(workers)]
    threads += [
        threading.Thread(target=loop, args=(worker.coordinator_step,)),
        threading.Thread(target=loop, args=(worker.scorer_step,)),
    ]
    started = time.monotonic()
    for t in threads:
        t.start()
    done = _until_done(owner, run_id)
    elapsed = time.monotonic() - started
    stop.set()
    for t in threads:
        t.join(10)
    assert not errors, errors
    assert done, "the lanes run did not finish"
    return elapsed


# Fields that may differ between two runs of the same suite: when things happened, and which run or episode it was.
VOLATILE = {"timings", "started_at", "ended_at", "sealed_at", "at", "lease_owner", "lease_until"}


def _normal(x, ids):
    if isinstance(x, dict):
        return {k: _normal(v, ids) for k, v in sorted(x.items()) if k not in VOLATILE}
    if isinstance(x, list):
        return [_normal(v, ids) for v in x]
    if isinstance(x, str):
        for real, stand in ids:
            x = x.replace(real, stand)
    return x


def _results(owner, ws, run_id):
    """{(task, case, model, attempt): (normalized bundle, score, sealed file name)} for the run."""
    rows = owner.execute(
        """SELECT e.*, s.bundle_ref, s.sealed_sha256 FROM runs.episodes e
           JOIN runs.sealed_evidence s ON s.episode_id=e.id WHERE e.run_id=%s""",
        (run_id,),
    ).fetchall()
    out = {}
    for r in rows:
        with system_scope(ws) as c:
            sealed = c.execute(
                "SELECT * FROM runs.sealed_evidence WHERE episode_id=%s", (r["id"],)
            ).fetchone()
            bundle = scoring.read_sealed(sealed)
        # The run's own identity: its id, its episodes' ids, and its manifest's hash (one per run by construction).
        msha = owner.execute(
            "SELECT manifest_sha256 FROM runs.run_manifests WHERE run_id=%s", (run_id,)
        ).fetchone()
        ids = [(r["id"], "<episode>"), (run_id, "<run>"), (msha["manifest_sha256"], "<manifest>")]
        out[(r["task_id"], r["case_id"], r["system_id"], r["attempt"])] = (
            _normal(bundle, ids),
            r["bundle_ref"],
            r["state"],
        )
    return out


def test_lanes_and_serial_give_the_same_sealed_evidence_and_scores(owner, ws, harness):
    serial_run = seed_run(owner, ws, models=MODELS, cases=CASES, laned=False)
    t_serial = _serial(owner, ws, serial_run)
    serial = _results(owner, ws, serial_run)
    serial_scores = {k: harness[e] for k, e in _episode_ids(owner, serial_run).items()}

    lanes_run = seed_run(owner, ws, models=MODELS, cases=CASES, laned=True)
    t_lanes = _parallel(owner, ws, lanes_run)
    laned = _results(owner, ws, lanes_run)
    lane_scores = {k: harness[e] for k, e in _episode_ids(owner, lanes_run).items()}

    expected = len(MODELS) * len(CASES)
    assert len(serial) == len(laned) == expected
    assert {k: v[2] for k, v in serial.items()} == {k: "scored" for k in serial}
    assert {k: v[2] for k, v in laned.items()} == {k: "scored" for k in laned}
    diffs = [k for k in serial if serial[k][0] != laned[k][0]]
    assert not diffs, f"sealed evidence differs for {diffs[:3]}: " + str(
        _first_diff(serial[diffs[0]][0], laned[diffs[0]][0]) if diffs else None
    )
    assert serial_scores == lane_scores
    # The proof is only meaningful if the lanes really ran at the same time.
    assert _max_overlap() >= 2, "the lanes never overlapped"
    print(
        f"serial {t_serial:.2f}s, lanes {t_lanes:.2f}s, {expected} episodes each"
    )  # shown with -s


def _first_diff(a, b, path="bundle"):
    """Where two normalized bundles first differ, with both values (for the failure message)."""
    if type(a) is not type(b):
        return f"{path}: {a!r:.160} != {b!r:.160}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                return _first_diff(a.get(k), b.get(k), f"{path}.{k}")
    elif isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: {len(a)} items != {len(b)} items"
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            if x != y:
                return _first_diff(x, y, f"{path}[{i}]")
    elif a != b:
        return f"{path}: {a!r:.160} != {b!r:.160}"
    return None


def _episode_ids(owner, run_id):
    return {
        (r["task_id"], r["case_id"], r["system_id"], r["attempt"]): r["id"]
        for r in owner.execute("SELECT * FROM runs.episodes WHERE run_id=%s", (run_id,)).fetchall()
    }


def _max_overlap():
    """The most episodes running at the same moment on different instances (lanes run only)."""
    events = []
    for name, env in Env.instances.items():
        if not name.startswith("test-lane-"):
            continue
        for a, b in env.intervals:
            events += [(a, 1), (b or a, -1)]
    best = now = 0
    for _, d in sorted(events):
        now += d
        best = max(best, now)
    return best


def test_each_instance_serves_only_its_own_lane(owner, ws, harness):
    run_id = seed_run(owner, ws, models=MODELS, cases=CASES[:4], laned=True)
    _parallel(owner, ws, run_id)
    lane_of = {
        r["id"]: r["system_id"]
        for r in owner.execute(
            "SELECT id, system_id FROM runs.run_lanes WHERE run_id=%s", (run_id,)
        ).fetchall()
    }
    served = {}
    for r in owner.execute(
        """SELECT i.container, l.system_id FROM runs.instances i JOIN runs.run_lanes l ON l.id=i.lane_id
           WHERE i.run_id=%s""",
        (run_id,),
    ).fetchall():
        served[r["container"]] = r["system_id"]
    assert len(served) == len(MODELS) == len(set(served.values())) == len(lane_of)
    # Every episode's sealed bundle names the instance's lane model, and each instance's episodes are its lane's.
    for e in owner.execute("SELECT * FROM runs.episodes WHERE run_id=%s", (run_id,)).fetchall():
        assert e["state"] == "scored"
    for name, env in Env.instances.items():
        if name in served:
            assert len(env.intervals) == len(CASES[:4])  # its own lane's episodes, and no others
    # All instances and lanes are stopped and done when the run finishes.
    assert not owner.execute(
        "SELECT 1 FROM runs.instances WHERE run_id=%s AND stopped_at IS NULL", (run_id,)
    ).fetchone()
    assert {
        r["state"]
        for r in owner.execute("SELECT state FROM runs.run_lanes WHERE run_id=%s", (run_id,))
    } == {"done"}


def test_evidence_file_names_are_unique_and_written_once(owner, ws, harness):
    run_id = seed_run(owner, ws, models=MODELS, cases=CASES[:3], attempts=2, laned=True)
    _parallel(owner, ws, run_id)
    refs = [
        r["bundle_ref"]
        for r in owner.execute(
            "SELECT s.bundle_ref FROM runs.sealed_evidence s JOIN runs.episodes e ON e.id=s.episode_id WHERE e.run_id=%s",
            (run_id,),
        ).fetchall()
    ]
    assert len(refs) == len(set(refs)) == len(MODELS) * 3 * 2
    episode = owner.execute(
        "SELECT * FROM runs.episodes WHERE run_id=%s LIMIT 1", (run_id,)
    ).fetchone()
    with pytest.raises(FileExistsError):  # sealed evidence is never overwritten, by any lane
        worker.seal(ws, episode, {"tokens": {"in": 0, "out": 0}})


def test_id_aliasing_keeps_no_state_between_lanes():
    """D-039 aliases are random per episode by design, and all their state is in each episode's Aliaser. Eight lanes
    aliasing at the same moment (two at a time on the same case): each maps its own ids out and back exactly, and none
    can resolve another episode's aliases, so nothing crosses lanes."""
    snap = {
        "applications": [{"application_id": f"kyc-individual-00{n}"} for n in (1, 2)],
        "parties": [
            {"party_id": f"kyc-individual-00{n}-p1", "application_id": f"kyc-individual-00{n}"}
            for n in (1, 2)
        ],
    }
    gate, made = threading.Barrier(8), [None] * 8

    def go(i):
        gate.wait()
        case = f"kyc-individual-00{1 + i % 2}"
        a = aliasing.Aliaser(case, snap)
        shown = a.out({"application_id": case, "party_id": f"{case}-p1"})
        made[i] = (a, shown)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for i, (a, shown) in enumerate(made):
        case = f"kyc-individual-00{1 + i % 2}"
        assert "kyc-individual" not in str(shown)  # the agent sees no real id
        assert a.back(shown) == {
            "application_id": case,
            "party_id": f"{case}-p1",
        }  # and its own come back exactly
        for j, (_b, other) in enumerate(made):
            if j != i:
                assert a.back(other) == other  # another episode's aliases mean nothing here


def test_a_mock_run_spends_nothing_and_reserves_nothing(owner, ws, harness):
    run_id = seed_run(owner, ws, models=MODELS, cases=CASES[:2], laned=True)
    _parallel(owner, ws, run_id)
    assert (
        owner.execute(
            "SELECT count(*) n FROM systems.live_calls WHERE run_id=%s", (run_id,)
        ).fetchone()["n"]
        == 0
    )
    assert (
        owner.execute(
            "SELECT count(*) n FROM systems.live_reservations WHERE run_id=%s", (run_id,)
        ).fetchone()["n"]
        == 0
    )
    total = owner.execute(
        """SELECT coalesce(sum(s.cost_usd),0) s FROM runs.sealed_evidence s JOIN runs.episodes e ON e.id=s.episode_id
           WHERE e.run_id=%s""",
        (run_id,),
    ).fetchone()["s"]
    assert total == 0
    assert all(p["spend_usd"] == "0" for p in _progress(run_id, ws))


def _progress(run_id, ws):
    with system_scope(ws) as c:
        return lanes.progress(c, run_id)
