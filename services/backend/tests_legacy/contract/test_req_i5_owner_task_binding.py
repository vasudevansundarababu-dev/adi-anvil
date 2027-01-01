from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import export_v3, owner_task_binding


def example():
    project = uuid4()
    submission = uuid4()
    task = uuid4()
    approved = uuid4()
    bundle = "a" * 64
    coverage_rows_sha = "b" * 64
    dataset = {"alias": "ordinary", "version": 1, "sha256": "c" * 64}
    authored = {
        "title": "Review",
        "scenario": "Follow the reviewed source.",
        "type_sections": [],
        "procedure_rows": [],
        "human_reviews": [],
        "coverage": ["row"],
    }
    authored_sha = jcs_sha256(
        {"bundle_sha256": bundle, "coverage_rows_sha256": coverage_rows_sha, "authored": authored}
    )
    coverage_sha = jcs_sha256(
        {
            "schema_id": "adi.forge.benchmark-coverage.v3",
            "project_id": str(project),
            "task_id": str(task),
            "bundle_sha256": bundle,
            "submission_version": 1,
            "coverage_rows_sha256": coverage_rows_sha,
            "coverage_rows": ["row"],
            "dataset": dataset,
        }
    )
    signoffs = [
        {
            "signoff_id": str(uuid4()),
            "scope": scope,
            "bundle_sha256": bundle,
            "signer_role": "SME",
            "signed_at": "2026-12-09T18:01:30.000Z",
        }
        for scope in ("procedure", "coverage_attestation")
    ]
    signs = {row["scope"]: jcs_sha256(row) for row in signoffs}
    subjects = {
        "procedure": {
            key: authored[key] for key in ("type_sections", "procedure_rows", "human_reviews")
        },
        "coverage_attestation": {
            "coverage": authored["coverage"],
            "coverage_rows_sha256": coverage_rows_sha,
        },
    }
    export = {
        "schema_version": "adi.forge.project-export.v3",
        "project_id": str(project),
        "workspace": "owner-workspace",
        "template": {"key": "ordinary", "version": "3", "bundle_sha256": bundle},
        "values": {"revision": 1, "sha256": "1" * 64},
        "policy_library": {"revision": 1, "sha256": "2" * 64},
        "sme_signoffs": [
            {"signoff_id": row["signoff_id"], "scope": row["scope"], "sha256": signs[row["scope"]]}
            for row in signoffs
        ],
        "tasks": [
            {
                "task_id": str(task),
                "revision": 1,
                "revision_chain": [{"revision": 1, "sha256": authored_sha}],
                "approved_record_id": str(approved),
                "coverage_approval_id": str(approved),
                "coverage_approval_sha256": coverage_sha,
                "coverage_rows": ["row"],
                "dataset": dataset,
                "authored": authored,
            }
        ],
    }
    historical_row = {
        "case_id": "case-1",
        "task_id": str(uuid4()),
        "revision": 1,
        "checks": ["E01"],
    }
    protocol = {"studio_evidence_sha256": bundle, "cases": [historical_row]}
    manifest = {
        "release_sha256": "f" * 64,
        "bundle_sha256": bundle,
        "dataset": dataset,
        "cases": [{"case_id": "case-1", "coverage_row_id": "row"}],
    }
    successor = dict(protocol, cases=[dict(historical_row, task_id=str(task))])
    verification = {
        "schema_version": "adi.forge.human-task-export-verification.v1",
        "export_sha256": jcs_sha256(export),
        "project_id": str(project),
        "task_id": str(task),
        "bundle_sha256": bundle,
        "submission_id": str(submission),
        "submission_version": 1,
        "submission_sha256": authored_sha,
        "approved_record_id": str(approved),
        "approval_review_id": str(uuid4()),
        "coverage_approval_sha256": coverage_sha,
        "coverage_rows_sha256": coverage_rows_sha,
        "sme_signoffs": [
            {
                **row,
                "sha256": signs[row["scope"]],
                "subject_sha256": jcs_sha256(subjects[row["scope"]]),
            }
            for row in signoffs
        ],
    }
    proof = {
        "schema_version": "studio.owner-task-binding.v1",
        "authority": "A-246",
        "authoring_verification_sha256": jcs_sha256(verification),
        "review_input_sha256": "3" * 64,
        "project_id": str(project),
        "export_sha256": jcs_sha256(export),
        "task": {
            **{
                key: export["tasks"][0][key]
                for key in (
                    "task_id",
                    "approved_record_id",
                    "coverage_approval_id",
                    "coverage_approval_sha256",
                )
            },
            "task_revision_at_submission": 4,
            "submission_id": str(submission),
            "submission_version": 1,
            "authored_sha256": authored_sha,
            "coverage_rows_sha256": coverage_rows_sha,
            "sme_signoff_sha256": signs,
        },
        "source": {
            "release_sha256": manifest["release_sha256"],
            "bundle_sha256": bundle,
            "case_manifest_sha256": jcs_sha256(manifest),
            "metric_protocol_sha256": jcs_sha256(protocol),
        },
        "case_manifest": {"sha256": jcs_sha256(manifest), "body": manifest},
        "metric_protocol": {"sha256": jcs_sha256(successor), "body": successor},
    }
    command = export_v3.PullRequest(
        authoring_project_id=project,
        export_sha256=jcs_sha256(export),
        owner_task={
            "review_input_sha256": proof["review_input_sha256"],
            "binding_sha256": jcs_sha256(proof),
            "release_sha256": manifest["release_sha256"],
            "task_id": task,
            "submission_id": submission,
            "submission_version": 1,
        },
    )
    return proof, command, export, protocol, manifest, verification


def checked(proof, command, export, protocol, manifest, verification):
    activation = {
        "bundle_sha256": proof["source"]["bundle_sha256"],
        "protocol_sha256": jcs_sha256(protocol),
        "envelope": {"metric_protocol_ref": {"sha256": jcs_sha256(protocol)}},
        "protocol": protocol,
    }
    return owner_task_binding.verify(
        proof, command, export, activation, manifest, verification, "owner-workspace"
    )


def test_exact_owner_proof_accepts_real_human_export_hash_shapes_and_preserves_baseline():
    proof, command, export, protocol, manifest, verification = example()
    unchanged = deepcopy((protocol, manifest))
    source, tasks = checked(proof, command, export, protocol, manifest, verification)
    assert tasks[0]["revision"] == 1
    assert tasks[0]["task_id"] == proof["task"]["task_id"]
    assert tasks[0]["actor"] == {"title": "Review", "assignment": "Follow the reviewed source."}
    assert source["owner_task_binding"]["binding_sha256"] == command.owner_task.binding_sha256
    assert source["release_sha256"] == manifest["release_sha256"]
    assert source["manifest_sha256"] == proof["case_manifest"]["sha256"]
    assert (protocol, manifest) == unchanged


@pytest.mark.parametrize(
    "change",
    [
        "old_task",
        "opportunity",
        "new_case",
        "signoff",
        "review",
        "task",
        "foreign",
        "automation",
        "unapproved",
        "wrong_subject",
    ],
)
def test_rehashed_scope_does_not_allow_dirty_provenance_or_protocol(change):
    proof, command, export, protocol, manifest, verification = example()
    proof = deepcopy(proof)
    if change == "old_task":
        proof["metric_protocol"]["body"] = protocol
    elif change == "opportunity":
        proof["metric_protocol"]["body"]["cases"][0]["checks"] = ["E02"]
    elif change == "new_case":
        proof["case_manifest"]["body"]["cases"].append(
            {"case_id": "other", "coverage_row_id": "row"}
        )
    elif change == "signoff":
        proof["task"]["sme_signoff_sha256"]["procedure"] = "4" * 64
    elif change == "review":
        proof["review_input_sha256"] = "4" * 64
    elif change == "task":
        proof["task"]["submission_id"] = str(uuid4())
    elif change == "foreign":
        proof["project_id"] = str(uuid4())
    elif change == "automation":
        verification["sme_signoffs"][0]["signer_role"] = "delegated_automation"
        proof["authoring_verification_sha256"] = jcs_sha256(verification)
    elif change == "wrong_subject":
        verification["sme_signoffs"][0]["subject_sha256"] = "4" * 64
        proof["authoring_verification_sha256"] = jcs_sha256(verification)
    elif change == "unapproved":
        verification["approval_review_id"] = None
        proof["authoring_verification_sha256"] = jcs_sha256(verification)
    for key in ("metric_protocol", "case_manifest"):
        proof[key]["sha256"] = jcs_sha256(proof[key]["body"])
    command.owner_task.binding_sha256 = jcs_sha256(proof)
    with pytest.raises(GymError):
        checked(proof, command, export, protocol, manifest, verification)


def test_successor_gym_project_id_cannot_alias_the_preserved_authoring_mapped_project():
    _, command, *_ = example()
    old = f"prj_{command.authoring_project_id.hex}"
    new = owner_task_binding.project_id(
        command.authoring_project_id, command.owner_task.submission_id
    )
    assert new != old
    assert new == owner_task_binding.project_id(
        command.authoring_project_id, command.owner_task.submission_id
    )
    assert UUID(new.removeprefix("prj_")).version == 5


def test_owner_pull_refuses_legacy_project_before_db_or_issuer_access():
    from types import SimpleNamespace

    _, command, *_ = example()
    old = f"prj_{command.authoring_project_id.hex}"
    with pytest.raises(GymError, match="own Gym project binding"):
        export_v3.pull(SimpleNamespace(c=None, ws=uuid4()), old, command)


def test_paid_owner_scope_is_held_before_loading_historical_run_inputs():
    from anvil.rlgym.v3.governed_run import release_inputs

    source = {"owner_task_binding": {"binding_sha256": "1" * 64}}
    # A-597: the pinned pilot paid path was removed; a paid run on an owner binding is refused before anything loads.
    with pytest.raises(GymError, match="pinned pilot run path was removed"):
        release_inputs(None, None, None, None, None, source)


def test_owner_suite_reload_rechecks_both_issuers_and_stored_import(monkeypatch):
    from types import SimpleNamespace

    from anvil.rlgym import integrations
    from anvil.rlgym.v3 import case_manifest, compiled_bundle

    proof, command, export, protocol, manifest, verification = example()
    saved, _ = checked(proof, command, export, protocol, manifest, verification)
    activation = {
        "bundle_sha256": proof["source"]["bundle_sha256"],
        "protocol_sha256": jcs_sha256(protocol),
        "envelope": {"metric_protocol_ref": {"sha256": jcs_sha256(protocol)}},
        "protocol": protocol,
    }
    calls = []

    def peer(kind, value):
        def read(*args, **kwargs):
            calls.append((kind, args, kwargs))
            return value

        return read

    monkeypatch.setattr(integrations, "authoring_project_export", peer("export", export))
    monkeypatch.setattr(
        integrations, "studio_owner_task_binding", peer("studio", (proof, jcs_sha256(proof)))
    )
    monkeypatch.setattr(
        integrations, "studio_case_manifest", peer("parent", (manifest, jcs_sha256(manifest)))
    )
    monkeypatch.setattr(
        integrations, "authoring_human_task_verification", peer("human", verification)
    )
    monkeypatch.setattr(compiled_bundle, "review_tables", lambda _: {})
    selected = SimpleNamespace(cases=manifest["cases"])
    monkeypatch.setattr(case_manifest, "verify", peer("manifest", selected))
    derived, digest, metrics = owner_task_binding.suite_artifacts(saved, activation)
    assert derived is selected
    assert digest == proof["case_manifest"]["sha256"]
    assert metrics == proof["metric_protocol"]["body"]
    assert metrics["cases"][0]["task_id"] != protocol["cases"][0]["task_id"]
    assert list(kind for kind, _, _ in calls) == [
        "export",
        "studio",
        "parent",
        "manifest",
        "human",
        "manifest",
    ]
    saved["manifest_sha256"] = "9" * 64
    with pytest.raises(GymError, match="stored owner import"):
        owner_task_binding.suite_artifacts(saved, activation)


@pytest.mark.parametrize("kind", ["reference", "lookup", "bulletin_blind", "probe_invents"])
def test_owner_suite_legacy_verification_queue_does_not_write(kind):
    from types import SimpleNamespace

    from anvil.rlgym.verification import jobs

    def query(sql, _):
        assert "JOIN projects.projects" in sql
        return SimpleNamespace(fetchone=lambda: {"owner_bound": True})

    with pytest.raises(GymError, match="verified owner suite"):
        jobs.enqueue(
            SimpleNamespace(execute=query), "workspace", uuid4(), kind, {}, "fixture-admin"
        )


def test_preexisting_owner_verification_job_never_dispatches(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from anvil.rlgym.verification import jobs

    c = SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchone=lambda: {"owner_bound": True}))
    monkeypatch.setattr(jobs, "system_scope", lambda _: nullcontext(c))
    monkeypatch.setitem(jobs.RUNNERS, "reference", lambda *_: pytest.fail("owner job dispatched"))
    completions = []
    monkeypatch.setattr(jobs, "finish", lambda *_, **kwargs: completions.append(kwargs))
    job = {
        "workspace_id": "workspace",
        "suite_version_id": uuid4(),
        "kind": "reference",
        "requested_by": "fixture-admin",
    }
    assert jobs.execute(job) is False
    assert completions == [
        {"result": None, "error": "The verified owner suite requires the governed reference path"}
    ]


@pytest.mark.parametrize("version", ["03", "3.0", True, 0, " 3"])
def test_native_owner_export_refuses_noncanonical_versions(version):
    _, _, raw, *_ = example()
    raw["template"]["version"] = version
    with pytest.raises(GymError):
        export_v3.parse_owner_package(raw, "owner-workspace")


def test_native_owner_export_checks_authenticated_workspace():
    _, _, raw, *_ = example()
    assert export_v3.parse_owner_package(raw, "owner-workspace").template.version == 3
    with pytest.raises(GymError, match="different Gym workspace"):
        export_v3.parse_owner_package(raw, "another-workspace")


def test_exact_owner_reference_scope_refuses_paid_unpinned_and_provider_enabled(monkeypatch):
    from types import SimpleNamespace

    from anvil.rlgym.v3 import governed_run

    workspace = str(uuid4())
    suite_id = str(uuid4())
    project_id = "prj_owner"
    owner_digest = "1" * 64
    project = {"project_id": project_id}
    suite = {"id": suite_id, "suite_sha256": "2" * 64}
    source = {
        "release_sha256": "3" * 64,
        "manifest_sha256": "4" * 64,
        "owner_task_binding": {
            "binding_sha256": owner_digest,
            "metric_protocol_sha256": "5" * 64,
        },
    }
    selection = {
        "owner_task_binding_sha256": owner_digest,
        "manifest_sha256": "4" * 64,
        "protocol_sha256": "5" * 64,
        "source_protocol_sha256": "5" * 64,
        "release_sha256": "3" * 64,
        "attempts": 4,
        "memory_snapshot": "none",
        "cases": [{"case_id": f"case-{i}"} for i in range(16)],
    }
    body = {
        "attempts": 4,
        "dry_run": True,
        "project_id": project_id,
        "memory_snapshot": "none",
        "suite_version_id": suite_id,
        "suite_sha256": suite["suite_sha256"],
        "release_sha256": source["release_sha256"],
    }
    ctx = SimpleNamespace(ws=workspace, actor=SimpleNamespace(kind="person", profile="admin"))
    pin = jcs_sha256(
        {
            "authority": "A-259",
            "workspace_id": workspace,
            "project_id": project_id,
            "suite_version_id": suite_id,
            "suite_sha256": suite["suite_sha256"],
            "release_sha256": source["release_sha256"],
            "case_manifest_sha256": source["manifest_sha256"],
            "metric_protocol_sha256": source["owner_task_binding"]["metric_protocol_sha256"],
            "owner_task_binding_sha256": owner_digest,
        }
    )
    monkeypatch.setenv("ANVIL_RLGYM_OWNER_REFERENCE_SCOPE_SHA256", pin)
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    monkeypatch.setenv("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED", "false")
    governed_run.require_owner_reference(
        ctx, project, body, suite, selection, source, provider_free=True
    )
    with pytest.raises(GymError):
        governed_run.require_owner_reference(
            ctx, project, body, suite, selection, source, provider_free=False
        )
    with pytest.raises(GymError):
        governed_run.require_owner_reference(
            ctx, project, body, dict(suite, id=str(uuid4())), selection, source, provider_free=True
        )
    with pytest.raises(GymError):
        governed_run.require_owner_reference(
            ctx,
            project,
            body,
            suite,
            dict(selection, manifest_sha256="9" * 64),
            source,
            provider_free=True,
        )
    for path in ("ANVIL_LIVE_PROVIDERS_ENABLED", "ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED"):
        with monkeypatch.context() as env:
            env.setenv(path, "true")
            with pytest.raises(GymError):
                governed_run.require_owner_reference(
                    ctx, project, body, suite, selection, source, provider_free=True
                )
    monkeypatch.delenv("ANVIL_RLGYM_OWNER_REFERENCE_SCOPE_SHA256")
    with pytest.raises(GymError):
        governed_run.require_owner_reference(
            ctx, project, body, suite, selection, source, provider_free=True
        )


def test_owner_rehearsal_loads_derived_scope_through_workspace_suite_route(monkeypatch):
    from types import SimpleNamespace

    from anvil.rlgym.suites import service as suites
    from anvil.rlgym.v3 import case_manifest, governed_run, suite_plan

    project = {"project_id": "prj_owner"}
    suite = {"id": "suite", "state": "saved", "project_id": project["project_id"]}
    binding = {
        "binding_sha256": "1" * 64,
        "metric_protocol_sha256": "2" * 64,
    }
    source = {"owner_task_binding": binding, "dataset": {"alias": "owner-data"}}
    manifest = object()
    manifest_digest = "3" * 64
    protocol = {"cases": []}
    scope = {"owner_task_binding_sha256": binding["binding_sha256"]}
    actor = SimpleNamespace(kind="person", profile="admin")
    c = SimpleNamespace(
        execute=lambda *_: SimpleNamespace(
            fetchone=lambda: {
                "governed_scope": scope,
                "enterprise_metrics": protocol,
            }
        )
    )
    ctx = SimpleNamespace(ws="workspace", actor=actor, c=c)
    body = {"suite_version_id": "suite"}
    selected = {
        "owner_binding_sha256": binding["binding_sha256"],
        "owner_manifest": (manifest, manifest_digest),
        "protocol": protocol,
        "protocol_sha256": binding["metric_protocol_sha256"],
    }
    monkeypatch.setattr(suites, "_sv", lambda *_: suite)
    monkeypatch.setattr(suites, "_verified_protocol_activation", lambda *_: selected)
    monkeypatch.setattr(
        case_manifest, "load", lambda *_, **__: pytest.fail("historical scope loaded")
    )
    monkeypatch.setattr(governed_run, "require_owner_reference", lambda *_, **__: None)

    def verify(v, cases, digest, selection, scoped, parent, request):
        assert (v, cases, digest, selection, scoped, parent, request) == (
            suite,
            manifest,
            manifest_digest,
            scope,
            protocol,
            protocol,
            body,
        )
        raise GymError("CONTENT_BLOCKED", "test reached existing frozen-scope verification")

    monkeypatch.setattr(suite_plan, "verify_frozen_scope", verify)
    with pytest.raises(GymError, match="test reached existing frozen-scope verification"):
        governed_run.release_inputs(
            ctx,
            project,
            body,
            {"envelope": {}, "bundle_sha256": "4" * 64},
            {},
            source,
            provider_free=True,
        )
    selected["owner_binding_sha256"] = "9" * 64
    with pytest.raises(GymError, match="Studio owner reference differs"):
        governed_run.release_inputs(
            ctx,
            project,
            body,
            {"envelope": {}, "bundle_sha256": "4" * 64},
            {},
            source,
            provider_free=True,
        )
