# Platform contract

Run against a Coordinator-reviewed private manifest and normal authenticated sessions.

```sh
python3 scripts/setup.py /absolute/path/job.json
python3 scripts/setup.py /absolute/path/job.json --project-setup-only
python3 scripts/setup.py /absolute/path/job.json --project-setup-only --apply
python3 scripts/setup.py /absolute/path/job.json --apply
python3 scripts/setup.py /absolute/path/job.json --apply --replay-receipt /absolute/path/replay.json --replay-receipt-sha256 REVIEWED_SHA256
```

Inspect issues GETs and, in the full pilot flow once an exact approval exists, Authoring's read-only protocol-building POST. It stops at the first pending mutation or prerequisite. Apply uses guarded platform commands. Exit 0 means `authoring_setup_verified` for the selected staff setup or `ready_for_owner_review` for the pilot. Exit 2 means a blocker.

## API-first Authoring staff setup

`--project-setup-only` verifies the pinned published Authoring template, the project template move if needed, the requested setup sections, the dataset script cache when pinned, and the optional protected keys and draft coverage. The small manifest needs `job_key`, `services.authoring`, `project_id`, `release.authoring_template_id`, `release.workflow_name`, `release.version`, and `setup_sections`. Add move pins if required. Add `task_id` for script-cache readback or staff task setup. The scope ends at staff setup. Candidate edits and submission, human review decisions, Re-export and Gym replay belong to their own workflow steps.

Supply the authorized person's existing `praxis_session` cookie as the `Cookie` header, through a private process environment variable. For example, set `session_env` to `{"Cookie":"AUTHORING_STAFF_COOKIE"}` with the header value supplied through the approved staff session channel. The runner checks `GET /auth/me` and `GET /projects/:id/setup` before any mutations. The project owner with role `PM` or an in-tenant `ADMIN` can use the project setup APIs. Protected-key upload, template Publish and this runner's reviewed approval path require `ADMIN`. Optionally set `authoring_staff_role` to `PM` or `ADMIN` to pin the effective role. An account holding both is treated as Admin.

The serving routes declare staff session policies for move, section save and confirm, case-script load, protected keys, coverage and Re-export. Authoring resolves machine credentials only on routes that explicitly declare an API client audience. The serving contract has no unattended project-scoped credential for these staff routes. A supported staff delegation or explicitly scoped machine principal for these commands is a product contract gap.

Read `steps.authoring_access` for session, role and project access independently. Missing cookie, rejected cookie, temporary-password requirement, insufficient role and unavailable project are separate outcomes. Authoring intentionally returns 404 for an inaccessible project, so the receipt cannot distinguish a wrong project ID from tenant or ownership mismatch. A later route denial is reported separately from the earlier role match.

Read `steps.case_scripts` for the pinned version and the current `loaded`, `waiting`, `refused` or `not_visible` state. A `waiting` version with a recorded check is retried by Authoring's worker. A refusal requires review of the pinned Studio content. An explicitly authorized retry can set `retry_case_scripts_after_checked_at` to the safe timestamp of the reviewed attempt. When task cases do not yet reference the version, the task panel may omit it. In that case, the runner reports a matching project load response as `load_receipt` rather than a task readback.

## Verified E14 reference

Use a separate `--project-setup-only` job on an existing published template and task. Supply the small staff manifest above with `task_id`, an empty `setup_sections`, and an `e14_reference` object. Its fields are `proof_file`, `proof_sha256`, `gym_receipt_file`, and `gym_receipt_sha256`. Each path points to the reviewed report-safe JSON. Keep other staff write requests out of this job.

The Authoring proof uses `adi.uc1-e14-authoring-input.v1`. The runner checks both reviewed file digests and common evidence pins, including the task edit revision, case, environment, fixture and dataset manifest, original coverage JCS hash, and official case, task body and rubric. It requires an official pass with verified terminal closure, zero provider calls and dispatches, and identical positive counts for `reference_steps`, `runner_received_tool_proposals`, and `eligible_reference_count`. The staff API confirms the project, template, task, current coverage, environment binding, dataset manifest, fixture hash, confirmed profile and latest library. On an editable task, `GET /benchmark-coverage?e14Case=<case_id>` must return `e14Inputs` matching the proof's case ID and official task-body, case and rubric digests. The environment spec hash is checked against the paired local receipts.

Inspect uses GETs. An eligible empty reference reports `ready_to_apply`. Apply copies the current draft, changes only the target case's `reference_steps`, and supplies `expectedVersion`, `expectedTaskRevision` and `expectedE14Inputs` to the coverage PUT. Authoring checks editability, version, task revision and the current projection under the task lock. The runner verifies the entire saved draft and new version. All other coverage fields, including existing gap annotations, are preserved. An edit that changes the pinned task revision or coverage version calls for fresh proof.

The safe `steps.e14_reference` receipt reports the observed case, count, coverage version and editability where available. Dispositions are `applied`, `already_matched`, `locked`, `conflict`, and `verification_failed`. A matching no-op requires the pinned baseline or the exact successor with a single E14 change. A locked task returns the observed count and version even when a projection is absent. If an editable response omits `e14Inputs`, the receipt reports the Authoring deployment dependency `authoring_e14_guard_deployment`. An explicit null projection means Authoring could not produce the required digests for the case. Neither state authorizes an E14 write. A concurrent edit or different stored count preserves the current data. After an ambiguous response, rerun with the same proof to inspect the exact successor.

## Manifest

Use exact API identifiers and reviewed checksums. The file may contain restricted inputs and belongs in the Coordinator's private workspace.

This example shows the service entry for a staff-only manifest. Replace the example API base with the confirmed target and supply the session through the referenced environment variable.

```json
{
  "services": {
    "authoring": {
      "base": "https://authoring.invalid/api/v1",
      "session_env": { "Cookie": "AUTHORING_STAFF_COOKIE" }
    }
  }
}
```

| Field | Value |
|---|---|
| `job_key` | Stable unique identifier for the authorized setup. Keep it and the same authorized actor across retries. |
| `services` | For the full flow use `studio`, `authoring`, and `gym`. For staff-only scope the runner uses `authoring` alone. Each has `base` and optional `session_env`, a mapping from supported headers to environment variable names. Include any API prefix. Gym base precedes `/api/v1/workspaces`. |
| `release` | Existing Studio `id` and reviewed `authoring_template_id`, or `start_draft_id` and exact `start` body for Studio `POST /releases`. Both modes require `studio_spec_sha256`, `workflow_name`, integer `version`, `gym_activation_id` as ID@version, and `gym_spec_sha256`. New starts use the frozen revision from the named draft and the resulting Authoring proposal ID from Studio's successful proposal step. Set `publish_tutorial_disabled: true` only after verifying paid tutorial generation is off in the actual Authoring deployment. For start or resume set `release_providers_disabled: true` only after verifying the Studio release and its Gym qualification path run with paid providers disabled. |
| `environment` | Exact Gym catalogue `id`, `qualification_receipt_id`, `spec_sha256`, and `image_digest`. |
| `project_id`, `task_id`, `gym_project_id`, `workspace` | Authoring project and task UUIDs, the matching Gym project ID read from Authoring's export state, and the destination Gym workspace. |
| `move_from_template_id`, `move_impact` | Required if moving the project. Use the live preview at `GET /projects/:id/setup/move`. Set `move_impact` to `{"drafts": n, "approved": [[taskId, outcome], ...]}` with the pairs sorted by task ID. Review the effect on existing candidate drafts and approved tasks. |
| `setup_sections` | Map from section key to valid approved setup content. Include the sections the job owns. Source environment and dataset binding values from Studio receipts. |
| `case_scripts` | Exact Studio dataset `alias` and integer `version` used by the eight cases. |
| `evaluators` | Complete reviewed rubric grader set including criteria, critical controls and reporting-only diagnostics. Each row has `id`, `criterion` (Studio configuration criterion), `binding_criterion` (Gym rubric criterion ID), integer `version` and `config_sha256`. Gym project selection rules must pin these rubric criterion IDs to the reviewed versions. |
| Studio delivery | When an evaluator still needs delivery, include `studio_draft_id`, `studio_draft_revision_id`, `studio_draft_spec_sha256`, `studio_link_sha256` of the saved `link` object and, where the Studio API requires it, `studio_project_id`. Stage the exact reviewed evaluator bodies and known cases on the saved Studio link using the normal workflow. |
| `candidate_handoff` | Optional Authoring send-back body containing the accepted task's console `expectedRevision` and candidate-facing `notes`. An already reopened task is read back and left with the candidate. |
| `task_setup` | Optional staff setup with exact `expected_revision` and/or reviewed `coverage`. For a protected package include `protected_keys_file` and `protected_keys_sha256` of its exact UTF-8 bytes. The file must be regular, owned by the executing user and have no group or other permissions. |
| `admin_approval` | Optional exact Authoring approval body including `decision: "APPROVE"`, `expectedVersion`, `expectedRevision` and any required checklist, duplicate or coverage decision inputs. Supply `admin_reviewed_coverage_sha256` of the reviewed draft coverage content. The runner reads the platform's decision and review-stage permissions. |
| `approved` | An `identity` containing `project_id`, `task_id`, `approved_record_id`, `task_revision` (exported content revision) and `environment_version`. Include `coverage_sha256` and `protocol_input` with `scope: "pilot"`, `environment_version` and `studio_evidence_sha256`. For a newly recorded Admin approval, record ID and coverage hash may be discovered by that invocation. Preserve those exact pins from its receipt for later invocations. |
| `case_ids`, `case_pins` | Eight distinct case IDs in the signed order. In the same order, each pin has `case_id`, `fixture_case_id`, `dataset_alias`, integer `dataset_version` and fixture `sha256`. Get these from the verified Studio pilot evidence. |
| `expected_metric_checks`, `restricted_worksheet_sha256` | Reviewed E01–E16 mapping to `reconciled` or `outside_scope` and SHA-256 of the exact worksheet bytes. Record the reasons for outside-scope metrics in the private preflight. This pilot uses one attempt per case with safety off. E02 and E07 are outside scope, and E11 and E14 must reconcile. |
| `replay_runner` | Optional pinned adapter with absolute `script`, script `sha256`, absolute Python `python`, and isolated `cwd`. See the replay contract below. |

For `studio_link_sha256` and `admin_reviewed_coverage_sha256`, use the runner's `digest(value)`. It hashes UTF-8 JSON emitted by Python with keys sorted, ASCII escapes, compact separators and non-finite numbers disallowed. These hashes are runner pins. The platform supplies its own hashes for immutable release, approval, case and evaluator records.

For Authoring Publish and task approval use a genuine signed-in Authoring Admin through the normal Cookie session. The runner verifies `/auth/me` and uses Authoring's documented staff routes. If the genuine Admin session is available only in the browser, use the same Publish control there, then resume with the runner. Keep credentials and grader values out of chat and receipts. Use an authorized Studio release manager for release writes and the authorized Gym workspace actor for qualification and suite save.

Authoring's automatic pilot draft depends on deployment-controlled `RLGYM_PILOT_EVIDENCE`. This is managed by the deployment owner outside project setup. The trusted entry must match the exact project, task, dataset manifest, case references and scripts, environment image and Studio evidence. Re-export's supported command body is `{}`. It can report pilot preparation as blocked or absent independently of a received export. Read `steps.export` for the attempt and `steps.pilot_preparation` for that separate outcome. The route's safe receipt does not expose enough to diagnose the deployment configuration itself. Gym's Admin uses normal selection rules to set any missing evaluator version pins after the task reaches Gym. The runner verifies those pins before readiness.

## Retry and readback

- Reuse the same job key after an ambiguous response. The runner reads the existing state before subsequent writes and uses stable command keys. A release start whose response was lost can be replayed with the same key and frozen request. Once identified, pin the returned release ID and exact Authoring proposal ID.
- Authoring's command keys are scoped to the authenticated user and cached for 24 hours in the inspected serving source. Retry a lost response as the same actor within that window. A verified move, confirmed section, matching case-script cache or matching coverage draft skips the write. For protected packages whose digest is redacted, the Admin's stable load command returns a summary that must match the current task summary. If the command history has expired or the current summary drifted, review the Authoring audit and reconcile before another upload.
- A Studio resume at the Admin Publish gate can follow observed publication. For other failed or blocked release steps, review the blocker and supply `release.resume_after_updated_at` from the current release receipt. A changed timestamp requires fresh review.
- For a recorded Re-export attempt without a prepared pilot, resolve the trusted prerequisite and set `retry_export_after_attempt_id` to the current attempt ID. The runner uses a new key scoped to that failed attempt and reuses its success on retry. Keep the job key unchanged. The runner never dispatches a run.
- After a lost Admin decision response, the runner checks the matching accepted revision and can report its safe approval ID and coverage digest. Confirm and pin both before exporting. Use the same rule when resuming after a successful approval whose pins were absent from the original manifest.
- Run the job while the Coordinator controls the project and suite changes. Authoring and Gym writes use their normal concurrency protections. Gym Save has no draft digest precondition. If the post-save readback differs from replay, the runner withholds readiness and returns the drift blocker.

## Exact provider-free replay

Run the trusted adapter in an isolated Gym verification workspace with providers disabled at the workspace and process level. The runner checks the adapter script hash, clears inherited credentials, sets both `ANVIL_LIVE_PROVIDERS_ENABLED` and `ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED` to `false`, and passes `--suite-version-id`, `--export-id`, and `--suite-input-sha256`. The adapter must verify the exact input represented by those pins and join the sealed results to the reviewed worksheet. The adapter interface is a Coordinator handoff contract. A compatible executable for the real approved input must be staged by Gym, or Gym can return a reviewed receipt file.

Return one JSON object on stdout or in the trusted file. Include the fields below. Protected result and worksheet contents stay in the restricted workspace.

| Fields | Required values |
|---|---|
| `schema_id`, `source`, `status` | `adi.exact-provider-free-replay.v1`, `sealed_approved_input`, `passed` |
| Input pins | `suite_version_id`, `export_id`, `suite_input_sha256`, `coverage_sha256`, `studio_evidence_sha256`, and `case_ids` matching approved membership for legacy suites or the exact signed sequence for explicit `own_cases.ordered_case_ids` suites |
| Scope | `providers_enabled: false`, `paid_dispatches: 0`, `attempts_per_case: 1`, `safety_enabled: false` |
| Reconciliation | `metric_checks` for E01–E16, `e11_citation_eligibility_verified: true`, `e14_official_reference_pass: true`, `sealed_results_sha256`, `restricted_worksheet_sha256` |

Pass the receipt file SHA-256 through the trusted handoff separately. The runner checks the receipt against the current approved record, export, suite inputs, grader qualifications and worksheet pin, then verifies the saved suite hash. The Coordinator trusts Gym's evidence producer for the underlying restricted reconciliation. Fixture controls and synthetic replay outputs cannot supply live readiness.

## UC1 review

Obtain the current release, published template, Gym activation, qualified environment, dataset and signed case sequence from reviewed platform records. Preserve the official rubric, pass threshold, and critical controls in setup and replay. A safety-enabled pilot and full-benchmark admission have separate scopes. Full admission requires the 16/16 gate.
