import json
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from anvil.rlgym.catalog import tenant_runtime
from anvil.rlgym.common import GymError
from anvil.rlgym.runs import images
from anvil.rlgym.suite_runs import service


@pytest.fixture
def simulated_tenant(monkeypatch, tmp_path):
    state = SimpleNamespace(now=0, api_ready_at=0, alive=True, service_stopped=False)
    metadata = {"catalog_id": "test-bank", "catalog_version": 1}
    service_image = "sha256:" + "a" * 64

    @contextmanager
    def restore(*_):
        yield {
            "directory": tmp_path, "tenant": "bank", "network": "net", "fineract_url": "http://fineract",
            "fineract_container": "fineract", "postgrest_url": None,
            "manifest": {"leak_check": {"searched": []}, "bank_clock": {}, "office": {}, "gl_check": {}, "files": []},
        }

    def docker(args, **_):
        if args[0] == "run":
            return b""
        if args[-1].endswith("-readiness"):
            return b"true 0" if state.now < state.api_ready_at else b"false 0"
        assert args[:3] == ["inspect", "--format", "{{.Image}}"]
        return service_image.encode()

    def alive(name):
        return state.alive if name == "fineract" else not state.service_stopped

    startup_response = {
        "status": 200, "body": {"ready": True, "environment_service": metadata},
    }
    # Use the actual Bridge and EnvSession around a local JSON-lines child.
    echo = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    request = json.loads(line)\n"
        "    print(sys.argv[1] if request['path'] == '/readyz' else json.dumps("
        "{'status': 200, 'body': request['body']}), flush=True)\n"
    )
    popen = subprocess.Popen

    def bridge_process(_, **kwargs):
        return popen([sys.executable, "-u", "-c", echo, json.dumps(startup_response)], **kwargs)

    def sleep(seconds):
        state.now += seconds

    monkeypatch.setattr(tenant_runtime.time, "monotonic", lambda: state.now)
    monkeypatch.setattr(tenant_runtime.time, "sleep", sleep)
    monkeypatch.setattr(tenant_runtime, "restore", restore)
    monkeypatch.setattr(tenant_runtime, "_docker", docker)
    monkeypatch.setattr(tenant_runtime, "_remove", lambda _: None)
    monkeypatch.setattr(tenant_runtime.images, "instance_alive", alive)
    monkeypatch.setattr(tenant_runtime.images, "docker", lambda: "docker")
    monkeypatch.setattr(tenant_runtime.images.subprocess, "Popen", bridge_process)
    monkeypatch.setattr(tenant_runtime.registry, "environment_service", lambda _: metadata)
    monkeypatch.setattr(tenant_runtime.openenv, "recipe", lambda *_, **__: {"port": 8080, "ready_path": "/readyz"})
    monkeypatch.setattr(tenant_runtime.openenv, "check_image", lambda *_: service_image)
    monkeypatch.setattr(tenant_runtime.openenv, "admit", lambda *_, **__: {})
    state.start = lambda: tenant_runtime.environment({}, {}, SimpleNamespace(require_response=lambda _: None))
    return state


def test_bank_bridge_still_answers_after_fifteen_minutes(simulated_tenant):
    with simulated_tenant.start() as bridge:
        assert bridge.call("POST", "/reset", {"number": 1})["body"] == {"number": 1}
        simulated_tenant.now += 901
        assert bridge.call("POST", "/reset", {"number": 2})["body"] == {"number": 2}


def test_unanswered_bridge_call_cannot_leave_a_late_reply_for_the_next_call(simulated_tenant, monkeypatch):
    with simulated_tenant.start() as bridge:
        select_pipe = images.select.select

        def timeout_on_reply(readable, writable, exceptional, timeout):
            if readable:
                assert timeout == 7  # the two-second HTTP timeout plus Docker transport grace
                return [], [], []
            return select_pipe(readable, writable, exceptional, timeout)

        monkeypatch.setattr(images.select, "select", timeout_on_reply)
        with pytest.raises(TimeoutError, match="call timeout"):
            bridge.call("GET", "/state", timeout=2)
        assert bridge.bridge.session.proc.wait(timeout=5) != 0


def test_slow_fineract_is_ready_before_pinned_bank_service_starts(simulated_tenant, monkeypatch):
    simulated_tenant.api_ready_at = 240
    docker = tenant_runtime._docker

    def start(args, **kwargs):
        if args[0] == "run" and args[args.index("--name") + 1] == "rlgym-bank-service":
            assert simulated_tenant.now >= simulated_tenant.api_ready_at, "Started before Fineract was ready"
        return docker(args, **kwargs)

    monkeypatch.setattr(tenant_runtime, "_docker", start)
    with simulated_tenant.start():
        assert simulated_tenant.now == 240


def test_bank_service_can_report_ready_after_its_old_startup_deadline(simulated_tenant, monkeypatch):
    call = tenant_runtime.openenv.Bridge.call

    def call_when_ready(bridge, method, path, **kwargs):
        if path == "/readyz" and simulated_tenant.now < 240:
            return {"status": 0}
        return call(bridge, method, path, **kwargs)

    monkeypatch.setattr(tenant_runtime.openenv.Bridge, "call", call_when_ready)
    with simulated_tenant.start():
        assert simulated_tenant.now == 240


@pytest.mark.parametrize(("state", "message"), [
    ("timeout", "Timed out waiting for the isolated Fineract API"),
    ("exit", "Fineract stopped before its API became ready"),
    ("gl", "The fresh-tenant GL check failed"),
    ("service_exit", "The bank service stopped before it reported ready"),
])
def test_bank_startup_reports_its_actual_failure(simulated_tenant, monkeypatch, state, message):
    simulated_tenant.api_ready_at = 2000 if state == "timeout" else 0
    simulated_tenant.alive = state != "exit"
    simulated_tenant.service_stopped = state in {"gl", "service_exit"}
    monkeypatch.setattr(tenant_runtime.images, "_run", lambda *_, **__: SimpleNamespace(
        stdout=b"", stderr=(b"ValueError: The restored tenant differs from the pinned GL check\n"
                             if state == "gl" else b"Unexpected failure\n"),
    ))
    with pytest.raises(GymError, match=message), simulated_tenant.start():
        pytest.fail("Failed startup was admitted")


def test_suite_runs_stay_queued_until_the_worker_has_a_slot(monkeypatch):
    runs = [
        {"id": number, "workspace_id": "ws", "created_at": number, "state": "queued"}
        for number in range(6)
    ]
    played = []

    def execute(query, params):
        if query.lstrip().startswith("SELECT"):
            return SimpleNamespace(fetchall=lambda: list(reversed(runs)))
        if len(params) == 1:  # Pinned base claims the whole batch in a single UPDATE.
            for row in runs:
                row["state"] = "running"
            return SimpleNamespace(fetchall=lambda: runs)
        row = runs[params[-1]]
        if row["state"] != "queued":
            return SimpleNamespace(fetchone=lambda: None)
        row["state"] = "running"
        return SimpleNamespace(fetchone=lambda: row)

    @contextmanager
    def scope(_=None):
        yield SimpleNamespace(execute=execute)

    def play(run, *_):
        assert run["state"] == "running"
        if run["id"] == 0:
            assert all(row["state"] == "queued" for row in runs[1:])
            runs[1]["state"] = "failed"  # cancelled while waiting for the slot
        played.append(run["id"])
        run["state"] = "graded"

    monkeypatch.setattr(service, "system_scope", scope)
    monkeypatch.setattr(service, "all_workspaces", lambda _: [{"id": "ws"}])
    monkeypatch.setattr(service, "parallel_runs", lambda: 1)
    monkeypatch.setattr(service, "play_run", play)
    service.tick()
    assert played == [0, 2, 3, 4, 5]
