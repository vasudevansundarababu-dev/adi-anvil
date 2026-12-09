from types import SimpleNamespace

import pytest

from anvil.rlgym.projects import service


BUNDLE = "b" * 64
PROTOCOL = "c" * 64


def test_compiled_project_refresh_does_not_revoke_from_missing_legacy_activation(monkeypatch):
    project = {"state": "revoked", "config": {"bundle_sha256": BUNDLE}}
    calls = []

    def execute(query, params):
        calls.append((query, params))
        return SimpleNamespace(fetchone=lambda: project if query.startswith("SELECT") else None)

    expected = ("ready", None)
    monkeypatch.setattr(service, "compiled_project_state", lambda *_: expected, raising=False)
    assert (
        service.refresh_state(SimpleNamespace(execute=execute), "workspace", "project") == "ready"
    )
    assert len(calls) == 2
    assert calls[-1][1] == (*expected, "workspace", "project")


@pytest.mark.parametrize(
    "activation_state,project_state,suite,state,reason",
    [
        ("active", "revoked", True, "ready", None),
        ("active", "running", True, "running", None),
        ("active", "revoked", False, "blocked", "No saved suite"),
        ("active", "archived", True, "archived", "Archived"),
        ("revoked", "ready", True, "revoked", "revoked"),
        ("deprecated", "ready", True, "blocked", "deprecated"),
        (None, "ready", True, "blocked", "No exact compiled activation"),
    ],
)
def test_compiled_project_state_requires_active_binding_and_qualified_saved_suite(
    monkeypatch, activation_state, project_state, suite, state, reason
):
    project = {
        "config": {
            "bundle_sha256": BUNDLE,
            "authoring_export": {
                "release_sha256": "d" * 64,
                "manifest_sha256": "e" * 64,
                "template": {"bundle_sha256": BUNDLE},
            },
        },
        "project_id": "project",
        "state": project_state,
        "state_reason": "Archived" if project_state == "archived" else "Old status",
        "spec_sha256": "f" * 64,
        "test_only": False,
    }
    activation = (
        None
        if activation_state is None
        else {
            "bundle_sha256": BUNDLE,
            "envelope": {"metric_protocol_ref": {"sha256": PROTOCOL}},
            "receipt": {"state": activation_state, "template_sha256": "f" * 64},
        }
    )
    monkeypatch.setattr(service, "project_compilation", lambda *_: activation)

    def execute(query, params):
        assert "suites.suite_versions" in query
        assert "catalog.qualification_receipts" in query
        assert params == ("workspace", "project", BUNDLE, PROTOCOL, "d" * 64, "e" * 64)
        return SimpleNamespace(fetchone=lambda: {"?column?": 1} if suite else None)

    result, message = service.compiled_project_state(
        SimpleNamespace(execute=execute), "workspace", project
    )
    assert result == state
    if reason is None:
        assert message is None
    else:
        assert reason in message
