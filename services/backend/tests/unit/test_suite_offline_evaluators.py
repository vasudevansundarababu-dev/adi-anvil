import json
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from zen_grading_fixture import CATALOG, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.plugins import offline_session
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.runs import images
from anvil.rlgym.v3 import eval_plan
from anvil.rlgym.zen_grading import compiler, grader, library, service
from anvil.rlgym.zen_grading.rule_service import ROUTE, RuleService, router

ZEN = {"id": "gorules-zen", "version": "1.0.0", "image": "sha256:" + "a" * 64}


@pytest.fixture
def docker_cli(tmp_path, monkeypatch):
    """Record Docker starts and run the actual shipped entrypoints as local processes."""
    starts = tmp_path / "starts"
    docker = tmp_path / "docker"
    docker.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "if args[0] == 'rm':\n"
        "    sys.exit(0)\n"
        f"with open({str(starts)!r}, 'a') as log:\n"
        "    log.write(json.dumps(args) + '\\n')\n"
        "entrypoint, image, *parameters = args[args.index('--entrypoint') + 1:]\n"
        "program = sys.executable if entrypoint == 'python' else entrypoint\n"
        "os.execv(program, [program, *parameters])\n"
    )
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=os.pathsep)
    monkeypatch.setattr(images, "docker", lambda: str(docker))
    monkeypatch.setattr(rule_studio_zen, "verifier_images", lambda _: {"gorules-zen": ZEN})
    return lambda: [json.loads(line) for line in starts.read_text().splitlines()]


def test_suite_uses_one_sandbox_per_pin_and_reaps_it(docker_cli):
    manifest = {
        **ZEN,
        "entrypoint": [
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
        ],
    }
    with offline_session.session():
        session = offline_session._current.get()
        for number in range(4):
            payload = str(number).encode()
            assert offline_session.run(manifest, payload, 1) == (0, payload, b"")
        [container] = session.containers.values()
        assert container.process.poll() is None
        [command] = docker_cli()
        assert ZEN["image"] in command
        assert {"--pull=never", "--rm", "--read-only", "no-new-privileges", "10001:10001"} <= set(
            command
        )
        assert command[command.index("--network") + 1] == "none"
    assert container.process.poll() == 0


def test_timed_out_job_is_discarded_before_the_next_call(docker_cli):
    slow = {
        **ZEN,
        "entrypoint": [sys.executable, "-c", "import time; time.sleep(10); print('late')"],
    }
    quick = {**ZEN, "entrypoint": [sys.executable, "-c", "print('fresh')"]}
    with offline_session.session():
        with pytest.raises(subprocess.TimeoutExpired):
            offline_session.run(slow, b"", 0.15, timeout_grace=0)
        assert offline_session.run(quick, b"", 2, timeout_grace=0) == (0, b"fresh\n", b"")
        assert len(docker_cli()) == 2


def test_val_episode_checks_reuse_their_own_pinned_sandbox(docker_cli, tmp_path, monkeypatch):
    # The local stand-in for the Docker image's fixed VAL entrypoint.
    val = tmp_path / "validate-plan"
    val.write_text("#!/bin/sh\ncat >/dev/null\nprintf true\n")
    val.chmod(0o755)
    monkeypatch.setattr(eval_plan, "VAL_ENTRYPOINT", str(val))
    with offline_session.session():
        for _ in range(3):
            assert eval_plan.val_validate("sha256:" + "b" * 64, {"plan": ""}) is True
    [command] = docker_cli()
    assert "sha256:" + "b" * 64 in command


def test_episode_rule_tool_expressions_and_grading_share_zen(docker_cli):
    pytest.importorskip("zen")
    item = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    rules = {rule.key: rule for rule in item.rules}
    key = "R-ID-NUMBER@1"
    node = compiler.table(rules[key], item.many)[0]
    jdm = compiler.jdm([node])
    calls_per_case = 100

    def episode(scope):
        started = time.perf_counter()
        with scope:
            run = service.zen_runner()
            callback = RuleService("case", {key: jcs_sha256(jdm)}, {key: node})
            facts = {"process": "onboarding", "id_number": "123"}
            request = {
                "episode_id": "case",
                "tool": "rule.run",
                "request": {
                    "step": "check",
                    "rule": key,
                    "party": {"id": "p1", "role": "applicant"},
                    "inputs": facts,
                },
            }
            app = FastAPI()
            app.include_router(router(callback))
            client = TestClient(app)
            for _ in range(25):
                reply = client.post(ROUTE, json=request)
                assert reply.raise_for_status().json()["result"] == "pass"
            for _ in range(25):
                result = run.expressions(
                    [{"expressions": {"age": "age + 1"}, "context": {"age": 20}}]
                )
                assert result == [{"values": {"age": 21}, "errors": {}}]
            for _ in range(48):
                run(jdm, [facts])
            expected = grader.expected(
                PLAN, rules, item.catalog, [{"case_id": "case", "facts": facts}], run
            )
            grade = grader.grade_case(PLAN, rules, expected["case"], {})
            trace = callback.traces()["E-case-1"]
            assert trace["table_sha256"] == jcs_sha256(jdm)
            assert trace["matched_row"] == 1
            assert trace["zen_trace"]["traceData"]["index"] == 0
        return jcs(grade).encode(), time.perf_counter() - started

    before, cold = episode(nullcontext())
    assert len(docker_cli()) == calls_per_case
    after, reused = episode(offline_session.session())
    assert len(docker_cli()) == calls_per_case + 1
    assert before == after
    print(
        f"100-call fixture, cold {cold:.3f} s, reused {reused:.3f} s, grading digest {jcs_sha256(json.loads(after))}"
    )
