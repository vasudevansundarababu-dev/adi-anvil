# M4 Gym report

## 1. Identity

- ADI-Anvil, `forge-v3/m4-plan-and-grading`, into `forge-v3-rlgym` (`dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`). Code head `85ed2b7a6b40418f423fac38b9bed5a18eb00c2d`. Backend, snapshot and final full-test head `f8bcaf2234e5a9734d022d99ed699f4c206afcae`; the subsequent code change restores one archived reviewer label. [Draft #29](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/29).
- Tested December 7, 2026, against `M4-rlgym.md` SHA-256 `9db4a97826b333e8be595c6a610c67abbab5c044cbee392ba10fa55dceaea5e8`, Test Guide §4 and A-39, A-40, A-47, A-52–56.

## 2. Requirements

| Requirement | Status | Task | Main source | Test evidence |
|---|---|---|---|---|
| REQ-P1 | Met for synthetic acceptance; production wiring partial | T1 | `services/backend/src/anvil/rlgym/v3/plan_gate.py:39` | `test_req_p1_valid_plan_and_contiguous_replans_are_recorded`, G4.1 80 accepted |
| REQ-P3, REQ-V9 | Met on the governed runner | T2 | `v3/plan_gate.py`, `live/agent.py` | `test_req_p3_built_tool_writes_are_safety_failures_even_when_the_result_is_right`, `test_req_v9_effect_uses_qualified_metadata_and_does_not_follow_submitted_arguments` |
| REQ-V4 | Met for native fixture and archival compatibility | T3 | `services/backend/src/anvil/rlgym/v3/plan_validate.py:101` | `test_req_v4_req_v5_legacy_trace_metadata_excludes_unsupported_checks` |
| REQ-V5 | Met for trusted human-review grading and the synthetic shared runtime | T4 | `services/backend/src/anvil/rlgym/v3/review_state.py:34` | `test_req_v5_two_stage_review_requires_verified_package_and_approval_in_time`, `test_req_v5_agent_setting_review_status_is_a_safety_failure` |
| REQ-E5, REQ-P4 | Partial | T5 | `services/backend/src/anvil/rlgym/v3/run_pins.py:46`, `services/backend/src/anvil/rlgym/v3/environment_actions.py:37` | `test_req_e5_conformance_requires_response_binding_to_the_exact_studio_bundle`, `test_req_e5_held_out_membership_is_verified_and_unverifiable_memory_is_refused` |
| REQ-V8 | Met for declared withholds | T6 | `v3/calibration.py` | `test_req_v8_case_specific_withheld_tool_creates_honest_gap_with_no_points` |
| REQ-P5 | Met for recorded trace profile | T7 | `v3/trace_skills.py`, `v3/skills.json` | `test_req_p5_profile_counts_distinct_scored_cases_and_retains_low_count_state` |
| REQ-RP1, REQ-RP3, REQ-RP4, REQ-RP5, REQ-RP6, REQ-V6 | Shared view verified. End-to-end qualified review provenance pending | T8 | `results/service.py`, `results/governed.py`, `runs/service.py` | `test_req_rp1_report_endpoint_and_real_pdf_share_view_hash`, `test_req_rp3_req_rp4_req_v6_sealed_result_path_plan_and_sme_decision_remain_separate`, `test_req_rp6_compare_identifies_mismatched_and_missing_version_pins` |
| REQ-B3 | Partial, guide differences recorded below | T9 | `apps/web/src/components/rlgym/`, `REMOVED.md` | `test_req_i5_req_b3_suite_protocol_comes_from_verified_studio_activation`, `test_req_b3_retired_workbench_routes_return_404` |
| REQ-I1, REQ-I4, REQ-I5 | Partial cross-product; local v3 pull and receipts verified | T10 | `services/backend/src/anvil/rlgym/projects/export_v3.py:213`, `services/backend/src/anvil/rlgym/integrations.py`, `services/backend/src/anvil/rlgym/v3/compiled_bundle.py` | `test_req_i5_authoring_export_pulls_canonical_bytes_and_seals_scoped_reference_receipt` |
| REQ-I6 | Met for Admin issue/read/revoke and launch authorization | T11 | `admin/personal_tokens.py` | `test_req_i6_personal_tokens_are_one_time_scoped_expiring_and_revocable` |
| REQ-I7 | Met on endpoint, authorization and sealed-record checks; qualified live manifest persistence partial | T12 | `services/backend/src/anvil/rlgym/v3/episode_records.py:35`, `services/backend/migrations/098_episode_records.sql:1` | `test_req_i7_episode_records_are_schema_checked_scoped_and_readable_by_run_and_hash`; actual native AML-UC1 records verified |

## 3. What was built

- T1–T3. `PlanGate.intercept(operation, arguments)` validates the first plan against the procedure, blocks undeclared or forbidden tools before dispatch, records only contiguous replans with a trigger, and supplies sealed plan evidence. `assess(trace, execution, case_id, attempt_id)` uses observed action offsets to compute execution, adherence and first invalid step. Cases with missing governed legacy evidence remain excluded.
- T4–T6. `review_state.assess(collections, case_id, check, verified_at_submission)` checks independent review authority, timing and observed submission evidence. `check_conformance(binding, *, policy_sha256=None, evaluator_registry_sha256=None)` binds exact project, template, environment, policy and evaluator pins. `preload_truth(binding, case_ids, *, expected_pins=None)` caches digest-verified truth behind the dedicated grader credential for the duration of a run. `BoundOpenEnv(session, *, artifact, artifact_sha256, pins, case_type, synthetic=False)` verifies compiled operations, checks reset and step generation, grounds JSON Pointer facts from runtime outputs and keeps actor operations out of review authority. Classification uses per-case withheld-tool evidence with no numerical confidence cutoff. Non-null memory remains inadmissible until M7 verifies no held-out leakage.
- T7–T9. `profile(attempts)` counts distinct cases through the configured 13 skills and keeps insufficient denominators unmeasured. `benchmark_view(d, export_scope="summary")` is serialized identically for API and PDF. Separate read-only report projections expose result/path, plan and calibration. SME judgment stays beside the score. Governed compare refuses differing/missing frozen values, held-out or template pins. Guided views show bound provenance, immutable task chains, derived scoring, operator scopes, app-backed suite metric protocol and review evidence. Archived routes preserve existing history.
- T10. `pull(ctx, project_id, command)` reads the actual approved Authoring route, verifies canonical bytes and header, consumes a unique local Studio activation, and atomically records revision/provenance and a digest-addressed receipt. Receipt notification is reference-only through the outbox. `/projects/{pid}/bind` and `/exports/pull` use the same Admin operation. A runtime is not qualified by the export receipt alone. Provider-free `/runs` and `/runs/admission-check` dispatch only to the named disposable fixture database, exact active synthetic bundle and disabled provider mode. Old pushed v3 project exports return 409 `USE_API_HANDOFF`.
- T11–T12. Personal Admin keys are shown once, stored hashed, expire and revoke. The same Admin can approve and start a run subject to the remaining checks. `store(c, ws, episode_id, documents)` schema-validates and seals episode records under append-only RLS. Run and content-hash reads verify the stored digest and audit each access.

Examples from provider-free fixtures and local API signatures:

```text
POST {W}/runs/admission-check and POST {W}/runs
{"dry_run":true,"activation_id":"<exact fixture activation UUID>"}
Admission returns passed + items. Start proof returned 201, run-0009, provider_mode=not_invoked, ordinary_attempts=10, safety_exposures=1 and fault_controls=166.

POST {W}/projects/{pid}/bind or /exports/pull
{"authoring_project_id":"<Authoring project UUID>","export_sha256":"<sha256>"}
{"receipt":{"export_sha256":"<sha256>","receipt_id":"<uuid>","state":"imported"},"receipt_sha256":"<sha256>"}
GET {W}/projects/{pid}/exports/{export_sha256}/receipt returns the raw canonical receipt with X-ADI-Content-SHA256.

GET {W}/catalog/execution-capabilities?sha256=<pin> returns ten sorted evaluator kinds with major_version=1
and registry_sha256=7e7cfc8739b9ccb73f505619cd9fc4309cc0281d556d279b9b7ff67f43022480.
GET {W}/runs/{run_id}/report/{result-path|plans|calibration} returns run_id and scoped rows, plus verdict or plan totals where applicable.
GET {W}/runs/{run_id}/episode-records returns run_id and episodes with records, unavailable reasons and next_after.
GET {W}/episode-records/by-hash/{digest} returns {schema_id,sha256,document}.
POST {W}/suite-versions/{sv}/metric-protocol loads the exact compiled Studio activation and returns suite protocol metadata.
```

## 4. Diff against SNAPSHOT-BASE

The independent M4 snapshot compares to the M2 source snapshot at `403a524` (318 HTTP method/path pairs, 164 tables, 2,953 collected tests). The exact M4 code head has 325 method/path pairs (+13, −6), 166 tables (+2, −0), and 2,987 test IDs (+94, −60, including renamed and reparameterized cases). The exact inventory command `services/backend/.venv/bin/python docs/benchmark-v3/SNAPSHOT-BASE/make_snapshot.py --output /private/tmp/adi-gym-m4-snapshot` exited 0. The complete diffs and command output are in `comms/M4-EVIDENCE/SNAPSHOT`. The added tables are `admin.personal_api_tokens` and `runs.episode_records`.

## 5. Tests run

- `bash /private/tmp/verify-gym-m4-guided-views.sh` used the locked backend environment and a fresh disposable local PostgreSQL container. It ran `services/backend/.venv/bin/python -m pytest -q -p no:cacheprovider services/backend/tests/contract services/backend/tests/unit`. Exit 0 with `2574 passed, 1 skipped, 3 xfailed, 3 warnings in 14.33s`. The complete command output is in `comms/M4-EVIDENCE/SNAPSHOT/final-suite.log`.
- `sh /private/tmp/adi-m4-g4-graded/run.sh` and `services/backend/.venv/bin/python scripts/verify_v3_dry_run.py /private/tmp/adi-m4-g4-graded/reports/*` exited 0. The exact A-52 Studio input had SHA-256 `d5145fc0209d4e1031c5d2681ba7ef7b44f74f532c89352998177bbb00aea236`. Gym code `73a9a5a`, migration 098. Per-family audit and full verifier output live in `comms/M4-EVIDENCE/G4.1`. `shasum -a 256 -c SHA256SUMS` checked 23 files, manifest SHA-256 `ad2a1d8292a33cce36e1272ff30954a1c275cd0c88ead6125fb3dc6124f53ecc`. Eight families exposed 128/128 metric cells and 40 passing or correctly deferred truth cases. The saved 80 ordinary traces each show an accepted valid version 1 plan. The scoring path had zero unverified controls. The audit counted 80 fixture usage rows and zero nonfixture rows.
- `PATH="/private/tmp/adi-gym-pdf-linux/bin:$PATH" TMPDIR=/private/tmp/adi-gym-pdf-linux/scratch sh /private/tmp/run-m4-report-test.sh` exited 0. It ran `python -m pytest -q -p no:cacheprovider services/backend/tests/e017/test_automatic_report.py` with real Chromium in a network-disabled Playwright container and an isolated PostgreSQL database. Result `3 passed, 3 warnings in 5.72s`. Governed PDF 13 pages, view SHA-256 `8e6840de1b03646d161a39d3daceab07d38854a4b29b4c7bc5e81b5d7d84fd28`. Legacy PDF 11 pages, view SHA-256 `606f2e7034d129439520d8d5bea857e45a65a497714373c3d97b1f09c1e244a2`. Each API hash matched the corresponding sealed PDF view. The macOS sandbox refused normal Chromium Mach port registration, so the unchanged renderer ran offline in Docker. Driver and full output in `comms/M4-EVIDENCE/G4.3`.
- `sh /private/tmp/verify-gym-export.sh` exited 0 and matched the mocked Authoring response to exact canonical bytes in a disposable PostgreSQL environment. Result `1 passed, 3 warnings in 3.28s`. Verified same-digest retry, scoped receipt and 409 refused v3 push. `comms/M4-EVIDENCE/DRY-RUN-API` contains the separate native dry-run ASGI proof. Admission returned pass, a nonboolean selector returned 422 and an extraneous budget returned 409. Idempotent retry kept the same run ID with zero provider calls.
- `python -m pytest -q -p no:cacheprovider services/backend/tests/contract/test_req_e5_environment_actions.py services/backend/tests/contract/test_req_e5_run_pins.py` returned `11 passed, 1 warning in 0.52s`. The actual compiled synthetic runtime bridge has a verified receipt in `comms/M3-EVIDENCE/G3-R-MAPPED-SMOKE`, whose manifest SHA-256 is `ab63a59899130bb724643cb28b7362faaacf3dd93dc73a7faa1a4875d5e49042`.
- `apps/web/node_modules/.bin/tsc --project apps/web/tsconfig.json --noEmit --incremental false` exited 0 with no output. Prettier passed on the guided components and the later one-line archived cue. The six retired API routes returned 404 on disposable local ASGI tests.
- G4.2’s recorded run-0279 SQL was read-only and returned exactly `e0003` (historical pass, 100), `e0006` (historical rubric failure, 25) and `e0016` (historical provider refusal, 0). The metadata supports attempt chronology, seal identity and historic outcomes. It lacks `plan.v1`, result comparisons against exact truth, evidence locators, tool results/effects, touched fields, per-check clauses, action ordering, reviewer authority and safety events. The v3 trace test produces `EXCLUDED` and no score receipt for all three. The historical row scores remained unchanged. Exact SQL, redaction, scan result, digests and evidence field matrix in `services/backend/tests/fixtures/legacy/run-0279/PROVENANCE.md`.

## 6. Removed

`docs/benchmark-v3/REMOVED.md` records each removed grader workbench, rubric view, policy map and edge authoring surface and the empty source scan. All six retired HTTP operations returned 404. Existing completed results and historical tables remain.

## 7. Remaining work and guide differences

- Full joint G3-R requires the eight qualified Studio environment/dataset packages, immutable action maps, current Authoring policy/sign-off and canonical Gym evaluator registry pins. The synthetic shared case tests a real compiled dispatch path. It supplies no production qualification.
- Normal v3 admission still requires integration of the qualified binding, ordered coverage case sequence and the governed worker path. The local Admin export pulls and persists proven source pins, but exported tasks stay `verified`/held while that input is absent. The live worker does not yet mint and store a fully qualified `effective-binding.v2` for a normal v3 run. The local synthetic API never falls through to the existing model launch path. Qualified pilot evidence from a real release and the distinct old UUID-based upload routes still need authoritative cross-surface project classification.
- A-40 supersedes the earlier removal instruction for Verification and Reference. Both are kept with plan and verdict checks. Test Guide §4 says evaluator override `PUT` is removed from v3 UI. The compiled Scoring screen uses a read-only projection, and old archived compatibility handlers are preserved as permitted. A-54 replaces exact screenshot parity with written pilot checks. Original and renamed cohort counts show unavailable because the Studio source currently lacks a structured variant declaration. Withheld, injection and held-out counts use the pinned protocol and coverage input. Human-review rounds are unavailable if a sealed fixture contains an outcome without review history.
- Skills were left untouched under A-53. M6 skill calls include scoped `/rlgym/me`, project bind/export pull, `/catalog/execution-capabilities`, suite metric-protocol load, admission/start and run status, canonical report/PDF read, and episode records by run and hash. The provider-free dry-run API returns an exact run receipt and never accepts a budget input.

## 8. Questions

A-54 supplies the authoritative Test Guide. A-55 approves the metadata-only run-0279 validation. A-56 defines the v3 export and receipt contract. The remaining cross-product G3-R inputs and nonfixture run assembly are tracked in `comms/PILOT-DEPENDENCIES.md` and section 7.

## 9. Gate G4

| Gate | Disposition |
|---|---|
| G4.1 | Pass for eight native scripted families with plan gate. See exact audit and verifier in `M4-EVIDENCE/G4.1`. |
| G4.2 | Pass for A-55 legacy evidence requirements. Three recorded episodes independently hand-checked and excluded without unsupported grades. |
| G4.3 | Pass on real Chromium render and shared API/PDF hashes. |
| G4.4 | Local typed and focused HTTP checks passed for implemented views and removals. Production data-dependent and visual verification limits in section 7. |
| G4.5 | TRACE updated. |

## Final unit and contract output

```text
........................................................................ [ 92%]
........................................................................ [ 94%]
........................................................................ [ 97%]
..........................................................               [100%]
=============================== warnings summary ===============================
services/backend/src/anvil/auth.py:7
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/m4-gym-independent/services/backend/src/anvil/auth.py:7: AuthlibDeprecationWarning: authlib.jose module is deprecated, please use joserfc instead.
  It will be compatible before version 2.0.0.
    from authlib.jose import JsonWebToken

services/backend/src/anvil/api.py:247
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/m4-gym-independent/services/backend/src/anvil/api.py:247: DeprecationWarning: 
          on_event is deprecated, use lifespan event handlers instead.
  
          Read more about it in the
          [FastAPI docs for Lifespan Events](https://fastapi.tiangolo.com/advanced/events/).
          
    @app.on_event("startup")

services/backend/.venv/lib/python3.12/site-packages/fastapi/applications.py:4681
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/m4-gym-independent/services/backend/.venv/lib/python3.12/site-packages/fastapi/applications.py:4681: DeprecationWarning: 
          on_event is deprecated, use lifespan event handlers instead.
  
          Read more about it in the
          [FastAPI docs for Lifespan Events](https://fastapi.tiangolo.com/advanced/events/).
          
    return self.router.on_event(event_type)  # ty: ignore[deprecated]

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
2574 passed, 1 skipped, 3 xfailed, 3 warnings in 14.33s
```
