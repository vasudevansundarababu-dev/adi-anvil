from types import SimpleNamespace
from uuid import UUID

from anvil.rlgym.v3 import dry_run

HASH = "a" * 64
ACTIVATION = "00000000-0000-4000-a000-000000000001"
SUITE = "00000000-0000-4000-a000-000000000002"
REQUEST = {
    "dry_run": True,
    "project_id": "prj_pilot",
    "activation_id": ACTIVATION,
    "suite_version_id": SUITE,
    "suite_sha256": HASH,
    "release_sha256": HASH,
    "attempts": 4,
    "memory_snapshot": "none",
}


def test_req_p1_ordinary_saved_suite_dry_run_does_not_resolve_models_or_fixture(monkeypatch):
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.v3 import compiled_bundle, governed_run

    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    monkeypatch.delenv("ANVIL_FIXTURE_MODE", raising=False)
    reference = {"template": {"bundle_sha256": HASH}, "release_sha256": HASH}
    project = {"config": {"authoring_export": reference}, "test_only": False}
    activation = {
        "activation_id": UUID(ACTIVATION),
        "bundle_sha256": HASH,
        "receipt": {"state": "active"},
    }
    monkeypatch.setattr(projects, "get_project_row", lambda *_: project)
    monkeypatch.setattr(projects, "project_compilation", lambda *_: activation)
    monkeypatch.setattr(compiled_bundle, "review_tables", lambda *_: {})
    calls = []

    def observe(*args, provider_free):
        assert provider_free and args[-1] == reference
        calls.append(args[2]["suite_version_id"])
        return {"suite_scope": {"bundle_sha256": HASH}}

    monkeypatch.setattr(governed_run, "release_inputs", observe)
    ctx = SimpleNamespace(c=None, ws="pilot")
    assert dry_run.admission(ctx, REQUEST)["passed"] and calls == [SUITE]
    assert not dry_run.admission(ctx, {**REQUEST, "authoring_fixture": {}})["passed"]
    project["test_only"] = True
    assert not dry_run.admission(ctx, REQUEST)["passed"]
    assert calls == [SUITE]


def test_req_p1_a130_replay_snapshot_uses_only_the_exact_grader_read(monkeypatch):
    from anvil.rlgym import integrations
    from anvil.rlgym.v3 import ordinary_rehearsal

    observed = []

    def read(artifact, digest):
        observed.append((artifact, digest))
        return {"collections": {}}

    monkeypatch.setattr(integrations, "studio_release_case_artifact", read)
    assert ordinary_rehearsal.load_query_snapshot(HASH) == {"collections": {}}
    assert observed == [("case-truth", HASH)]


def test_req_p1_a133_scripted_actor_cannot_use_single_report_as_required_elements():
    from anvil.rlgym.v3 import observed_checks

    action = {"target": "narrative", "fields": ["report.narrative"]}
    binding = {"clauses": ["RPT-01"]}
    observed = {"report.narrative": "All elements appear in this historical prose."}
    assert (
        observed_checks.scripted_check(
            action,
            binding,
            {"kind": "field_match", "config": {"compare": "required_elements"}},
            observed,
        )
        is None
    )
    assert (
        observed_checks.scripted_check(
            action, binding, {"kind": "field_match", "config": {"compare": "exact"}}, observed
        )["value"]
        == observed["report.narrative"]
    )
