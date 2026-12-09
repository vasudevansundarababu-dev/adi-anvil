import json
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins import runner
from anvil.rlgym.v3 import dry_run, ordinary_grader, ordinary_rehearsal


def test_req_rp1_a196_resolves_only_selected_provider_free_registry_manifest(monkeypatch):
    calls = []

    def inspect(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout="sha256:" + "a" * 64 + "\n")

    monkeypatch.setattr(dry_run.subprocess, "run", inspect)
    assert dry_run.verifier_images(set()) == {} and not calls
    selected = dry_run.verifier_images({"gorules-zen"})
    assert set(selected) == {"gorules-zen"}
    assert selected["gorules-zen"]["image"] == "sha256:" + "a" * 64
    assert selected["gorules-zen"]["calls_model"] is False
    assert calls == [
        [
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            "rlgym-local/verifier-gorules-zen:1.0.0",
        ]
    ]
    args = runner.docker_args(selected["gorules-zen"])
    assert "--pull=never" in args
    assert args[args.index("--network") + 1] == "none"


def test_req_rp1_a196_refuses_model_using_or_unknown_manifest_before_docker(monkeypatch, tmp_path):
    plugin = tmp_path / "services" / "plugins" / "gorules-zen"
    plugin.mkdir(parents=True)
    (plugin / "manifest.json").write_text(
        json.dumps(
            {
                "id": "gorules-zen",
                "version": "1.0.0",
                "calls_model": True,
            }
        )
    )
    monkeypatch.setattr(dry_run, "ROOT", tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("an unapproved manifest must not inspect Docker")

    monkeypatch.setattr(dry_run.subprocess, "run", refuse)
    for selected in ({"gorules-zen"}, {"unknown-verifier"}):
        with pytest.raises(GymError, match="registered provider-free verifier"):
            dry_run.verifier_images(selected)


def test_req_rp1_a196_resolves_only_applicable_frozen_plugin_kind(monkeypatch):
    used = {}

    def local(ids):
        used.update(ids=ids)
        return {"gorules-zen": {"calls_model": False}}

    monkeypatch.setattr(dry_run, "verifier_images", local)
    envelope = {
        "evaluator_configs": [
            {"check_id": "policy", "kind": "rule_engine"},
            {"check_id": "other", "kind": "pattern_match"},
        ]
    }
    truth = {
        "expected": [
            {"check_id": "policy", "applies": True},
            {"check_id": "other", "applies": False},
        ]
    }
    assert ordinary_rehearsal.required_verifier_images(envelope, [truth]) == {
        "gorules-zen": {"calls_model": False},
    }
    assert used["ids"] == {"gorules-zen"}
    envelope["evaluator_configs"][0]["kind"] = "judge"
    with pytest.raises(GymError, match="model-backed"):
        ordinary_rehearsal.required_verifier_images(envelope, [truth])


def test_req_rp1_a196_ordinary_actuator_passes_exact_pinned_manifest_to_grader(monkeypatch):
    image = {"id": "gorules-zen", "image": "sha256:" + "a" * 64, "calls_model": False}
    manifests = {"gorules-zen": image}
    proof = {
        "_compiled": {"envelope": {"pddl_domain": "domain"}},
        "_compile_inputs": {"case": {"document": {}, "sha256": "proof"}},
        "_verifier_manifests": manifests,
    }
    actual = {}
    monkeypatch.setattr(ordinary_grader, "grade", lambda **kwargs: actual.update(kwargs))
    recorder = SimpleNamespace(execution=lambda *_: "observed execution")
    ordinary_rehearsal.grade_recorded(proof, "case", {}, {}, {}, recorder, {})
    assert actual["manifests"] is manifests


def test_req_rp1_a196_missing_local_image_fails_without_pull_or_build(monkeypatch):
    import subprocess

    commands = []

    def unavailable(args, **kwargs):
        commands.append(args)
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(dry_run.subprocess, "run", unavailable)
    with pytest.raises(GymError, match="not cached locally"):
        dry_run.verifier_images({"gorules-zen"})
    assert len(commands) == 1 and commands[0][:3] == ["docker", "image", "inspect"]
