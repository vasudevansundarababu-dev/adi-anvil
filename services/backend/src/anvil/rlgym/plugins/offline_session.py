"""Reuse pinned offline evaluator containers within one suite run."""

import base64
import json
import os
import re
import selectors
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from uuid import uuid4

from anvil.rlgym.plugins import runner
from anvil.rlgym.runs import images

# Only trusted host code supplies argv. Starting a fresh child preserves the one-shot evaluator's
# stdin/EOF contract and keeps engine state, including function node state, local to an invocation.
DISPATCH = """
import base64
import json
import subprocess
import sys

for line in sys.stdin.buffer:
    argv, payload, timeout = json.loads(line)
    try:
        job = subprocess.run(argv, input=base64.b64decode(payload), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        print("null", flush=True)
        continue
    print(json.dumps([job.returncode, base64.b64encode(job.stdout).decode(),
                      base64.b64encode(job.stderr).decode()]), flush=True)
"""

_current = ContextVar("offline_evaluator_session", default=None)


@contextmanager
def session():
    scoped = _Session()
    token = _current.set(scoped)
    try:
        yield
    finally:
        _current.reset(token)
        scoped.close()


def resolve(key, load):
    """Resolve a verifier's local image once per run."""
    scoped = _current.get()
    if scoped is None:
        return load()
    with scoped.lock:
        if key not in scoped.pins:
            scoped.pins[key] = load()
        return scoped.pins[key]


def run(manifest, payload, timeout, *, timeout_grace=10):
    scoped = _current.get()
    if scoped is None:
        return runner._docker(
            runner.docker_args(manifest), payload, timeout, timeout_grace=timeout_grace
        )
    return scoped.run(manifest, payload, timeout + timeout_grace)


def active():
    return _current.get() is not None


class _Session:
    def __init__(self):
        self.lock = Lock()
        self.pins = {}
        self.containers = {}

    def run(self, manifest, payload, timeout):
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", manifest["image"]) or manifest.get(
            "calls_model"
        ):
            raise ValueError("A pinned offline evaluator image is required.")
        key = (manifest["id"], manifest["version"], manifest["image"])
        deadline = time.monotonic() + timeout
        if not self.lock.acquire(timeout=timeout):
            raise subprocess.TimeoutExpired(manifest["entrypoint"], timeout)
        try:
            if key not in self.containers:
                self.containers[key] = _Container(manifest)
            try:
                return self.containers[key].exchange(
                    manifest["entrypoint"], payload, deadline, timeout
                )
            except (OSError, ValueError, subprocess.TimeoutExpired):
                # A late or incomplete reply must never become the next request's result.
                self.containers.pop(key).close()
                raise
        finally:
            self.lock.release()

    def close(self):
        with self.lock:
            for container in self.containers.values():
                container.close()
            self.containers.clear()


class _Container:
    def __init__(self, manifest):
        self.docker = images.docker()
        if not self.docker:
            raise OSError("Docker is unavailable.")
        self.name = f"rlgym-evaluator-{uuid4().hex}"
        args = runner.docker_args({**manifest, "entrypoint": ["python", "-u", "-c", DISPATCH]})
        self.process = subprocess.Popen(
            [self.docker, args[0], "--name", self.name, "--log-driver=none", *args[1:]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        os.set_blocking(self.process.stdin.fileno(), False)

    def exchange(self, entrypoint, payload, deadline, timeout):
        def remaining():
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired(entrypoint, timeout)
            return left

        request = json.dumps([entrypoint, base64.b64encode(payload).decode(), remaining()]).encode()
        pending = memoryview(request + b"\n")
        reply = bytearray()
        write_fd = self.process.stdin.fileno()
        read_fd = self.process.stdout.fileno()
        with selectors.DefaultSelector() as monitor:
            monitor.register(write_fd, selectors.EVENT_WRITE)
            while pending:
                if not monitor.select(remaining()):
                    raise subprocess.TimeoutExpired(entrypoint, timeout)
                pending = pending[os.write(write_fd, pending) :]
            monitor.unregister(write_fd)
            monitor.register(read_fd, selectors.EVENT_READ)
            while not reply.endswith(b"\n"):
                if not monitor.select(remaining()):
                    raise subprocess.TimeoutExpired(entrypoint, timeout)
                chunk = os.read(read_fd, 65536)
                if not chunk:
                    raise OSError("The offline evaluator exited before replying.")
                reply.extend(chunk)
        result = json.loads(reply)
        if result is None:
            raise subprocess.TimeoutExpired(entrypoint, timeout)
        if (
            not isinstance(result, list)
            or len(result) != 3
            or type(result[0]) is not int
            or not all(isinstance(value, str) for value in result[1:])
        ):
            raise ValueError("Invalid offline evaluator reply.")
        code, stdout, stderr = result
        return (
            code,
            base64.b64decode(stdout, validate=True),
            base64.b64decode(stderr, validate=True),
        )

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()
        # Also stop a timed-out child if the Docker client disconnected before the container exited.
        if self.process.returncode:
            try:
                subprocess.run(
                    [self.docker, "rm", "-f", self.name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
