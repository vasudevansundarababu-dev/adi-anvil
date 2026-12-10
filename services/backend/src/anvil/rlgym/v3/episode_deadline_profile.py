"""Reviewed A286 launcher for the exact qualified UC1 shared-engine image.

This file is mounted read-only and executed by the qualified image's Python. It
uses the image's native loader and server, and leaves the signed spec and other
runtime limits untouched.
"""

import hashlib
import os
from pathlib import Path

WORKSPACE_ID = "3981732d-51f5-5fd2-a151-ec2b6687a27d"
SUITE_ID = "0e14507e-1206-415c-b3d8-68466d18eaf3"
ENVIRONMENT_VERSION_SHA256 = "35c278c1013bea5089952db3264a4b372364bfdfb38dd0eef327f36afdecd716"
IMAGE_DIGEST = "sha256:d83fea34188d65f380c7621c587165ba7844a57b9ceae4104953208e7341030a"
SPEC_SHA256 = "b8344eb10b37651de93ed9c8d0146999677b3b0faedb2526b320e98f1d8587ab"
FIELD = "episode_deadline_profile"
MOUNT = "/run/adi-episode-deadline/launch.py"
SCHEMA = "rlgym.uc1-episode-deadline-profile.v1"
NATIVE_LIMITS = {"tool_calls": 50, "transitions": 50, "wall_seconds": 120}
ENTRY_DIGEST = "ADI_GYM_EPISODE_DEADLINE_LAUNCHER_SHA256"
WALL_SECONDS = "ADI_GYM_EPISODE_DEADLINE_WALL_SECONDS"


def _path():
    return Path(__file__).resolve()


def _launcher_sha256():
    return hashlib.sha256(_path().read_bytes()).hexdigest()


def _duration(seconds):
    return type(seconds) is int and 60 <= seconds <= 7200 and seconds % 60 == 0


def _body(seconds, launcher_sha):
    return {
        "schema_version": SCHEMA,
        "environment_spec_sha256": SPEC_SHA256,
        "environment_image_digest": IMAGE_DIGEST,
        "wall_seconds": seconds,
        "tool_calls": NATIVE_LIMITS["tool_calls"],
        "transitions": NATIVE_LIMITS["transitions"],
        "launcher_sha256": launcher_sha,
    }


def build(workspace_id, suite_id, env, seconds):
    from anvil.rlgym.common import require

    require(
        str(workspace_id) == WORKSPACE_ID
        and str(suite_id) == SUITE_ID
        and hashlib.sha256(env["id"].encode("utf-8")).hexdigest() == ENVIRONMENT_VERSION_SHA256
        and env["image_digest"] == IMAGE_DIGEST
        and env["spec_sha256"] == SPEC_SHA256
        and _duration(seconds),
        "CONTENT_BLOCKED",
        "The episode deadline profile needs the exact qualified UC1 suite and run timeout",
    )
    return _body(seconds, _launcher_sha256())


def launch_options(profile, image_id):
    from anvil.rlgym.common import require

    seconds = profile.get("wall_seconds") if isinstance(profile, dict) else None
    digest = _launcher_sha256()
    require(
        image_id == IMAGE_DIGEST
        and _duration(seconds)
        and profile == _body(seconds, digest)
        and os.environ.get("ANVIL_FIXTURE_MODE") != "true"
        and "," not in str(_path()),
        "CONTENT_BLOCKED",
        "The Studio episode deadline launcher requires its exact reviewed bytes and image",
    )
    return (
        [
            "--mount",
            f"type=bind,src={_path()},dst={MOUNT},readonly",
            "-e",
            f"{ENTRY_DIGEST}={digest}",
            "-e",
            f"{WALL_SECONDS}={seconds}",
            "--entrypoint",
            "python",
        ],
        [MOUNT],
    )


def verify_echo(profile, echoed):
    from anvil.rlgym.common import require

    require(
        echoed == profile,
        "HASH_MISMATCH",
        "The Studio runtime did not acknowledge the exact episode deadline profile",
    )


def _install(runtime, profile, error):
    if not runtime.shared:
        raise RuntimeError("A286 requires the qualified shared-engine runtime")
    native_reset = runtime.reset
    native_readiness = runtime.readiness

    def reset(library_revision=None, content=None):
        part = content.get("environment_spec") if isinstance(content, dict) else None
        if not isinstance(part, dict) or part.get("sha256") != SPEC_SHA256:
            raise error(
                "HASH_MISMATCH",
                "The deadline profile requires the exact qualified UC1 environment spec.",
                details={"part": "environment_spec"},
            )
        # The native parser still verifies the actual bytes, deployment, case and
        # protected mounts. The launcher never touches the signed declaration.
        return native_reset(library_revision, content)

    def readiness():
        return {**native_readiness(), FIELD: dict(profile)}

    def enforce_limits():
        spec = runtime.spec
        if spec.spec_sha256 != SPEC_SHA256 or spec.runtime.get("episode_limits") != NATIVE_LIMITS:
            raise error(
                "HASH_MISMATCH",
                "The loaded episode does not have the exact qualified UC1 limits.",
                details={"part": "environment_spec"},
            )
        if runtime._state.sequence >= NATIVE_LIMITS["tool_calls"]:
            raise error(
                "CONFLICT",
                "The episode reached its tool-call limit.",
                details={"limit": "tool_calls"},
            )
        if runtime._state.transitions >= NATIVE_LIMITS["transitions"]:
            raise error(
                "CONFLICT",
                "The episode reached its transition limit.",
                details={"limit": "transitions"},
            )
        if runtime._clock() - runtime._started >= profile["wall_seconds"]:
            raise error(
                "CONFLICT",
                "The episode reached its time limit.",
                details={"limit": "wall_seconds"},
            )

    # Instance-local replacement of the qualified image's three pre-dispatch
    # checks. Only the effective wall budget differs from its signed spec.
    runtime.reset = reset
    runtime.readiness = readiness
    runtime._enforce_limits = enforce_limits


def _serve():
    from adi_simulator import __main__ as simulator
    from adi_simulator.errors import SimulatorError

    value = os.environ.get(WALL_SECONDS, "")
    seconds = int(value) if value.isascii() and value.isdecimal() else None
    digest = _launcher_sha256()
    if (
        not _duration(seconds)
        or os.environ.get(ENTRY_DIGEST) != digest
        or not (os.statvfs(_path()).f_flag & os.ST_RDONLY)
    ):
        raise RuntimeError("The reviewed episode deadline launcher mount could not be verified")
    profile = _body(seconds, digest)
    native_loader = simulator._runtime

    def load():
        runtime = native_loader()
        _install(runtime, profile, SimulatorError)
        return runtime

    simulator._runtime = load
    return simulator.cmd_serve(None)


if __name__ == "__main__":
    raise SystemExit(_serve())
