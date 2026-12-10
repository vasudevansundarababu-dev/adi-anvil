from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.v3 import episode_deadline_profile as deadline


class SimulatorRefusal(Exception):
    def __init__(self, code, message, **kwargs):
        self.code = code
        self.details = kwargs["details"]
        super().__init__(message)


@pytest.fixture
def native():
    elapsed = [0]
    state = SimpleNamespace(sequence=0, transitions=0)
    spec = SimpleNamespace(
        spec_sha256=deadline.SPEC_SHA256,
        runtime={"episode_limits": {"wall_seconds": 120, "tool_calls": 50, "transitions": 50}},
    )
    calls = []
    runtime = SimpleNamespace(
        shared=True,
        spec=spec,
        _state=state,
        _started=0,
        _clock=lambda: elapsed[0],
        readiness=lambda: {"ready": True, "spec_sha256": deadline.SPEC_SHA256},
        reset=lambda library, content: calls.append((library, content)),
    )
    return runtime, elapsed, calls


def test_profile_uses_exact_run_timeout_frozen_image_and_launcher_bytes(monkeypatch):
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "false")
    profile = deadline.build(
        deadline.WORKSPACE_ID,
        deadline.SUITE_ID,
        {
            "id": "ordinary-a206-aml-uc1-review-timing@1",
            "image_digest": deadline.IMAGE_DIGEST,
            "spec_sha256": deadline.SPEC_SHA256,
        },
        600,
    )
    assert profile["wall_seconds"] == 600
    assert deadline.launch_options(profile, deadline.IMAGE_DIGEST)[1][0].endswith("/launch.py")
    with pytest.raises(GymError):
        deadline.launch_options(profile, "sha256:" + "a" * 64)
    with pytest.raises(GymError):
        deadline.launch_options({**profile, "launcher_sha256": "0" * 64}, deadline.IMAGE_DIGEST)
    with pytest.raises(GymError):
        deadline.verify_echo(profile, {**profile, "wall_seconds": 120})
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "true")
    with pytest.raises(GymError):
        deadline.launch_options(profile, deadline.IMAGE_DIGEST)


def test_runtime_longer_wall_keeps_native_tool_and_transition_limits(native):
    runtime, elapsed, calls = native
    profile = deadline._body(600, "a" * 64)
    deadline._install(runtime, profile, SimulatorRefusal)
    assert runtime.readiness()["episode_deadline_profile"] == profile
    runtime.reset(None, {"environment_spec": {"sha256": deadline.SPEC_SHA256}})
    assert len(calls) == 1
    with pytest.raises(SimulatorRefusal, match="exact qualified"):
        runtime.reset(None, {"environment_spec": {"sha256": "0" * 64}})
    assert len(calls) == 1
    elapsed[0] = 120
    runtime._enforce_limits()
    assert runtime.spec.runtime["episode_limits"]["wall_seconds"] == 120
    for field, outcome in (("sequence", "tool_calls"), ("transitions", "transitions")):
        setattr(runtime._state, field, 50)
        with pytest.raises(SimulatorRefusal) as raised:
            runtime._enforce_limits()
        assert raised.value.details == {"limit": outcome}
        setattr(runtime._state, field, 0)
    elapsed[0] = 599.99
    runtime._enforce_limits()
    elapsed[0] = 600
    with pytest.raises(SimulatorRefusal) as raised:
        runtime._enforce_limits()
    assert raised.value.details == {"limit": "wall_seconds"}
