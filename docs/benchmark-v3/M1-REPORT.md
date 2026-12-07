# M1 report — rlgym (local implementation verified)

## 1. Identity

- Target branch `forge-v3-rlgym`, cut at `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`. Draft [Gym PR #25](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/25) uses topic `codex/m1-foundation-rlgym`.
- Session 2026-12-06 Central / 2026-12-07 UTC. Brief `M1-foundation-contracts.md` SHA-256 `d31b9b290a6c729ef1316584611a48baa9a630b029d98cbcc0c03ab00787a3c4`.
- Baseline pull-request workflows: `.github/workflows/local-fixture.yml`.

## 2. Requirements

| REQ id | Status | Task | Evidence or test |
|---|---|---|---|
| REQ-B1 | met | M1-T0 / M1-F2 | Verified base and existing draft [PR #25](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/25) targeting `forge-v3-rlgym`. |
| REQ-B2 | met | M1-T3, M1-F4 | 53 provider-free archive checks including PostgreSQL migration and stored reports. F4 makes the exact baseline-094 migration test mandatory in GitHub Actions. |
| REQ-B4 | partial | M1-T1, M1-F3 | Independent local generation and byte comparison of routes, tables and test IDs. F3 also verified the route manifest. |
| REQ-B5 | partial | M1-T2, M1-F2 | TRACE, QUESTIONS, REMOVED and CORE-PATHS passed local file checks. |
| REQ-G3 | met | M1-T7 | Domain check of new core paths and a case/line negative-control test. |
| REQ-T1 | met | M1-T6 | `test_req_i2_req_t1_req_t2_req_t3_fixture_inventory`; forbidden-tool control in `test_req_i2_exact_negative_schema_pointer`. |
| REQ-T2 | met | M1-T6 | `test_req_i2_req_t1_req_t2_req_t3_fixture_inventory`; unknown-result control in `test_req_i2_exact_negative_schema_pointer`. |
| REQ-T3 | partial | M1-T6; M3-T3 | Canonical schema verified by the manifest and `test_req_i2_positive_fixture_schema`. Studio M3-T3 implements routes, review state and SLAs in the environment case system. |
| REQ-P2 | met | M1-T6 | `test_req_i2_positive_fixture_schema` and `test_req_i2_req_p2_fixture_workflow_controls`. |
| REQ-E5 | partial | M1-T6; M2-T10; M3-T7; M4-T5; M5-T2, M5-T8 | Pinned schema meta-validated. M2-T10 imports the pinned bundle, M3-T7 implements Studio conformance and truth APIs, M4-T5 uses frozen truth and rejects pin mismatches, and M5-T2/M5-T8 bind and export version pins. |
| REQ-I1 | partial | M1-T6; M2-T6, M2-T10, M2-T12; M3-T7, M3-T12; M4-T5, M4-T10; M5-T11 | `test_req_i2_vendored_bytes_match_studio_and_profile_pin`. M2-T6/M2-T10 publish and pull by hash, and M2-T12 grades frozen inputs. The later API tasks own conformance, truth, export/activation receipts, and runtime isolation. |
| REQ-I2 | met | M1-T6 | `test_req_i2_vendored_bytes_match_studio_and_profile_pin`, `test_req_i2_positive_fixture_schema`, `test_req_i2_exact_negative_schema_pointer`, `test_req_i2_all_schema_references_resolve_offline`, `test_req_i2_compiled_bundle_nonempty_release_gate`. |
| REQ-I3 | partial | M1-T1; Studio M1-T8; M3-T7; M4-T5; A-2 / E-1 | Gym inventory contains 318 HTTP pairs. Studio T8 verifies client paths. A-2 allows the existing v2 `selection-rules/resolve` caller as E-1 until M3-T7 and M4-T5 implement and verify the v3 effective-binding flow. |
| REQ-I4 | partial | M1-T3; M2-T6, M2-T10; M3-T9, M3-T10; M5-T2, M5-T3 | M1-T3 preserves earlier write contracts and adds no routes. M2-T6/M2-T10 cover compile and bundle import mutations, M3-T9/M3-T10 cover skill-step idempotency and draft revision checks, and M5-T2/M5-T3 cover reviewed project binding and values revisions. |
| REQ-I5 | not started | M3–M6 | A-13 requires runtime product handoffs through integration APIs pinned by SHA-256. |
| REQ-O3 | partial | M1 G1 | The local A-1 tracked filename check found zero prohibited paths. |

## 3. What was built, per task

M1-T0 created the requested branch exactly at the freshly fetched main commit. Anvil PR #24 read back as `MERGED` into `main` at `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`. Studio is the future canonical schema and untouched skill-baseline location.

M1-T2 initialized TRACE, QUESTIONS, REMOVED and CORE-PATHS. The trace records
the requirements assigned to this milestone without claiming passing tests.

M1-T3 added the project archive marker, existing API mutation guards, stored
report-tab reads and an Archived choice in the project status filter. Archive
state comes from the project only. The core guard runs after workspace
authorization and before idempotent response lookup. Registry reselection
does not mutate an archived project. Migration 095 was tested locally only.

### Archive mutation inventory

Paths below are relative to `/api/v1/workspaces/{ws}`.

| Scope | Existing methods and paths refused on archived data |
| --- | --- |
| Project | POST `projects/{pid}/exports`, `/grader-drafts`, `/suites`; PUT `projects/{pid}/evaluator-rules/{criterion}`; POST `rule-overrides`, `rule-overrides/{oid}/decision`, `rule-overrides/{oid}/remove`; POST `inbox-items` with a project or suite |
| Suite and imported task | POST `suites/{suite_id}/drafts`; PATCH and DELETE `suite-versions/{sv}`; POST beneath that suite version for `bulletin-blind-run`, `edge-variants`, `edge-variants/{tag}/recipe`, `lookup-run`, `more-data`, `probe-invents-run`, `reference-run`, `save`, `suggestions/{kind}`, `ts/approve`, `ts/generate`, `ts/review`; POST `task-imports/{tid}/reference-confirmation` |
| Run and report | POST `runs`; POST beneath `runs/{run_id}` for `cancel`, `draft-rescore`, `report/jobs`, `report/jobs/{job_id}/cancel`, `report/pdf`, `rescore`, `sme-review-batches`, `verification`; POST `comparisons`, `packages`, and run-scoped `actions` |
| Episode and review | POST `episodes/{episode_id}/inbox-items`; PUT `episodes/{episode_id}/diagnosis`, `episodes/{episode_id}/suspected-cause`; POST `grader-drafts/{draft_id}/propose`, `grader-promotions/{promotion_id}/decide`, `sme-review-batches/{batch_id}/decisions`, `sme-review-items/{item_id}/grader-fix`, `sme-review-items/{item_id}/validation-run` |

The read-only admission check and existing GET routes keep their methods and
paths. Archived report tabs return their stored view and digest. If no report
was saved, the response explicitly marks it unavailable. Archived PDF downloads
continue to verify the stored bytes. Comparison persistence outside archive
enforcement was outside M1 and was not changed.

M1-T7 added the required case-insensitive domain check for CORE-PATHS.
It names violations by file and line. The current scope is the sole new
Gym core source path created during T3.

M1-T6 copied the exact Studio contract blobs at
`16f8884d743e816a73789b4b2e080bab065a8201`. The vendored `SHA256SUMS` is the
unchanged Studio manifest, SHA-256
`f4357c6eb3b60e5ecbdf93b379d2cad2afc4abb0c90124f453019ab76ca172dd`.
Gym verified 85 hashes covering 16 schemas, eight use-case folders and the
invalid-fixture set. All eight folders passed local schema and workflow
fixture controls. The four schema-invalid files rejected with their promised
pointer and keyword:

| Control | JSON pointer | Keyword |
| --- | --- | --- |
| Missing check ID | Empty string, document root | `required` |
| Unknown check result | `/result_type` | `enum` |
| Template with a forbidden tool | Empty string, document root | `additionalProperties` |
| Unknown trace effect | `/calls/0/effect` | `enum` |

The corrected receipt adds `common.v1.schema.json`. All 84 preceding files
are byte-identical. The original pack rejected the reference-closure test
because five validation-issue properties reference that missing schema.
The corrected pack resolves every reference offline. A nonempty
`compiled-bundle.v1` release-gate issue validates, and an invalid owner
rejects at `/release_gate_results/0/owner` with keyword `enum`.

The KYC READMEs describe synthetic rehearsal inputs. K1 uses synthetic tool
references, timestamps, values and verdict controls. K2 uses a synthetic
ownership chain, identity, example percentage and cure date. K3 labels
refresh and cure intervals, CRR inputs, dates and event data as synthetic
project assumptions. K4 labels case, clock, evidence, reviewer and backup
controls and includes zero correspondent-specific due-diligence checks.
Contract fixture copies are development inputs. M2 bundle retrieval will
use the Studio integration client and stub under A-13.

## 4. Diff against SNAPSHOT-BASE

M1-T1 generated the baseline from the module-level FastAPI app and checked it byte-for-byte
in a second run. No routes were added or removed. Baseline migration range ends at 094.

| File | Count | SHA-256 |
|---|---:|---|
| SNAPSHOT-BASE/routes.json | 318 method/path pairs | af62c636226d193e99d24d96a68e0dc968ae73861dc8fdb1c6bd40a8c7c09f0b |
| SNAPSHOT-BASE/tables.txt | 163 table names | e3a2cfb7953cb5485bc959495db4c4e22d231fed77f8391283f37a492fb093ee |
| SNAPSHOT-BASE/tests.txt | 2762 backend pytest IDs | 80b4f09cfdf557701cdcd8f3c7f145d7076ae4b8685a8197c0201fb98f54148e |

Studio schema source: `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`,
`services/backend/src/anvil/rlgym/enterprise_metrics.py:169`, `Profile.model_json_schema()`.

## 5. Tests run (exact)

Product tests run during T0/T1: **0**. Collection ran with fixture-only configuration,
without app lifespan or network. Collecting all suites together first exited 2 inside
pytest with 11 duplicate module-name collection errors. Separate collection processes
closed all 11. The final artifact comparison exited 0:

```text
$ "$runtime/venv/bin/ruff" check --isolated docs/benchmark-v3/SNAPSHOT-BASE/make_snapshot.py
All checks passed!
$ "$runtime/venv/bin/python" -BI docs/benchmark-v3/SNAPSHOT-BASE/make_snapshot.py --output "$runtime/recheck"
/Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/rlgym/services/backend/src/anvil/auth.py:7: AuthlibDeprecationWarning: authlib.jose module is deprecated, please use joserfc instead.
It will be compatible before version 2.0.0.
  from authlib.jose import JsonWebToken
318 HTTP method/path pairs
163 SQL table names
2762 pytest test IDs collected, zero executed
$ diff -u docs/benchmark-v3/SNAPSHOT-BASE/routes.json "$runtime/recheck/routes.json"
$ diff -u docs/benchmark-v3/SNAPSHOT-BASE/tables.txt "$runtime/recheck/tables.txt"
$ diff -u docs/benchmark-v3/SNAPSHOT-BASE/tests.txt "$runtime/recheck/tests.txt"
```

Read-only T0 branch commands exited 0.

T2 file and whitespace verification exited 0 (no product test invoked):

```text
$ for file in TRACE.md QUESTIONS.md REMOVED.md CORE-PATHS.txt; do test -f "docs/benchmark-v3/$file" || exit; done
$ git diff --cached --check
```

T3 commands and exact output appear in [the T3 test receipt](M1-T3-TESTS.md).
The T7 combined selection is in [the T7 test receipt](M1-T7-TESTS.md).
The final T6 combined selection, checksum, and route comparison are in
[the T6 test receipt](M1-T6-TESTS.md).

```text
$ git fetch origin
From https://github.com/vasudevansundarababu-dev/adi-anvil
 * [new branch]      dependabot/docker_compose/infra/local/neo4j-5.26.34-community -> origin/dependabot/docker_compose/infra/local/neo4j-5.26.34-community
   8ddbf54..dab62c9  main       -> origin/main
$ git branch forge-v3-rlgym "$(git rev-parse origin/main)"
$ git push --set-upstream origin refs/heads/forge-v3-rlgym:refs/heads/forge-v3-rlgym
 * [new branch]      forge-v3-rlgym -> forge-v3-rlgym
branch 'forge-v3-rlgym' set up to track 'origin/forge-v3-rlgym'.
$ git ls-remote --heads origin refs/heads/forge-v3-rlgym
dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7	refs/heads/forge-v3-rlgym
$ gh api repos/vasudevansundarababu-dev/adi-anvil/compare/7de05353f3b9029a7d775f994315fd28c6333950...main --jq .status
ahead
```

## 6. Removed

None.

## 7. Not done, stubs, deviations

Draft [Studio #21](https://github.com/vasudevansundarababu-dev/adi-BenchmarkUtil/pull/21),
[Gym #25](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/25) and
[Authoring #113](https://github.com/vasudevansundarababu-dev/adi-praxis/pull/113)
are open. Integration route E-1 remains the permitted exception for Studio T8.
A-13 runtime handoffs and M2 require their own
milestone gates. No live product calls, deployment, paid runs or merge.

## 8. Questions

Q-1 through Q-7 are in shared comms and summarized in `M1-ASSUMPTIONS.md`.

## 9. Gate checklist

| G1 item | Gym evidence |
| --- | --- |
| 1. Branch and base | T0 recorded target and base. Draft [Gym PR #25](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/25) is open. |
| 2. Baseline artifacts | T1 snapshot and offline generator committed. |
| 3. Valid and invalid fixtures | 8/8 in Gym, 4/4 exact schema-negative pointer outcomes, all schema references resolved offline, and a nonempty compiled-bundle issue verified. |
| 4. Archive | 53 T3 checks passed, including stored report bytes, preserved rows, and migration replay. |
| 5. Client route parity | Gym's 318 pairs unchanged. Studio T8 owns client comparison and the permitted E-1 gap. |
| 6. Domain deny-list | T7 checks pass for the listed Gym core source path. |
| 7. Traceability | TRACE contains the M1 rows plus REQ-I5 for M3–M6. |
| 8. Prohibited tracked paths | A-1 filename-only pipeline returned no prohibited paths (final grep exit 1). |

### G1 F3 — retained fixture verification

Hosted fixture run `47727308148` at `d72f4b9` passed the browser suite and failed integration.

- Save comparison results using the preview's exact decimal strings. The same integration test checks the preview, saved response, persisted JSON and payload hash. It creates its own refused run for the negative control.
- Give the source-origin test an owned synthetic reference through the scoped test transaction. The real create and submit routes retain the private-binding and source-origin checks.
- Build the checked-in executable-import fixture on the CI host and supply its inspected image ID to the test inputs. The published fixture JSON and image-verification code stay pinned.
- Restore the fake-live fixture dependency and verify total-cap admission, run-wide stop before additional dispatch, and the judge's audit receipt with mock transports.
- For the worked OpenEnv fixture, read back the synthetic version record and verify the two schema-triggered scoped read fallbacks. Use the explicit synthetic image ID locally so newer installed releases cannot change the fixture or its expected decisions.
- Verify clean migrations through revision `095` and scope the real graph outage and restart to the configured fixture Compose project.

The regenerated route manifest matched all 318 pairs at the recorded SHA. No routes, migrations, test IDs, or existing workflow check steps were removed.

#### Provider-free checks on the isolated Compose stack

| Command | Result |
| --- | --- |
| `python3 scripts/secret_scan.py` | Exit 0, 1164 files checked and zero findings. |
| `pnpm check` | Exit 0, lint, formatting, TypeScript, web build and API contract export passed. |
| `pnpm test:unit` | Exit 0, 2355 passed and 3 expected failures. |
| `python -m pytest -q services/backend/tests/contract` | Exit 0, 127 passed and one separately provisioned database check skipped. M1-T3 verified that check against its baseline database. |
| `pnpm test:e2e` | Exit 0, all 27 browser tests passed. |
| `python -m pytest -q services/backend/tests/integration/test_rlgym_v2_openenv.py` | Exit 0, all six passed with synthetic image `sha256:5d10917f7e0ddd5bca99cd555576a6b26c08b234a794c503da8e793c8f950408`. |
| `pnpm test:integration` | Exit 0, 251 passed and 23 existing fixture-dependent skips with the same OpenEnv pin and the rebuilt executable-import image. |
| `python tests/migration_smoke.py` | Exit 0, fresh and repeated migrations passed. |
| `python tests/graph_outage.py` | Exit 0, canonical fallback and restart preserved the graph and episode scores. |

Hosted F3 run [47731599688](https://github.com/vasudevansundarababu-dev/adi-anvil/actions/runs/47731599688) passed unit, browser, integration, migration and graph-outage verification. The npm audit reported 17 advisories and stopped the advisory step before the Python audit. Under A-16, Phase 2 starts after the exact `A-GATE-M1-FINAL: PASS — Phase 2 (M2–M7) may start` heading in ANSWERS.md. A-17 defines checkpoints for later milestone dependencies.

### G1 F4 — required baseline-094 PostgreSQL check

PR #25 provisions a separate PostgreSQL 17.6 service using the same image digest as the local stack. The service binds to the runner's loopback interface and holds only synthetic test data. The workflow seeds the database through Alembic revision `094`, then sets `ANVIL_M1_ARCHIVE_TEST_DSN` for the exact REQ-B2 test. The test writes the baseline project and export rows, applies migration `095` twice, verifies preserved records and archive state, checks that the second pass leaves a new project writable, and rolls back its test writes.

| Verification | Result |
| --- | --- |
| Exact workflow step and service image, run locally | Exit 0, the required test reported `PASSED` with 1 passed and zero skips. |
| Entire `services/backend/tests/contract/test_req_b2_archive.py` file against the same seeded database | Exit 0, 53 passed and zero skips. |
| GitHub Actions environment without a DSN | Exit 1, explicit missing-DSN failure. |
| Local environment without a DSN | Exit 0, the existing opt-in skip. |

#### Existing skip and expected-failure counts

| Suite and configuration | Base `dab62c9` | M1 F3 `a460488` | Difference |
| --- | --- | --- | --- |
| Unit, hosted Ubuntu fixture jobs | 0 skipped, 3 xfailed | 0 skipped, 3 xfailed | 0 skips, 0 xfails |
| Integration, isolated local fixtures | 23 skipped, 0 xfailed | 23 skipped, 0 xfailed | 0 skips, 0 xfails |

The unit counts come from hosted jobs [146307916456](https://github.com/vasudevansundarababu-dev/adi-anvil/actions/runs/47720850209/job/146307916456) and [146342006455](https://github.com/vasudevansundarababu-dev/adi-anvil/actions/runs/47731599688/job/146342006455). Both jobs reported 2,355 passed and three expected failures. The base's hosted integration step was never reached.

The full detached base integration run used a fresh Compose stack, its frozen backend lock, the standard synthetic journey seed, local Docker, a baked Studio OpenEnv image and the same Harbor and Zen opt-in settings as the local F3 run. Only loopback port settings were relocated. It collected all 274 integration tests and exited 1 with 239 passed, 5 failed, 7 setup errors and 23 skips. All six OpenEnv tests executed on both revisions. Local F3 collected the same 274 tests and exited 0 with 251 passed and 23 skips. Hosted F3 reported 245 passed and 29 skips because it had no local Studio OpenEnv image. F4 changes the separate archive contract test and workflow, with a zero diff to the unit and integration suites.

### G1 advisory remediation (A-16)

| Retained audit | Before | After |
| --- | ---: | ---: |
| `pnpm audit --prod` | 17 advisories in two packages on hosted F3 | 0 known vulnerabilities locally, exit 0 |
| `uvx --from pip-audit==2.9.0 pip-audit --path services/backend/.venv/lib/python3.12/site-packages` | 78 advisories in nine packages when run separately against the F3 lock | 0 known vulnerabilities in auditable packages locally, exit 0 |

| Dependency | Before | Patched lock |
| --- | --- | --- |
| Next.js | 16.3.6 | 16.4.5 |
| source-map-js | 1.2.1 | 1.2.2 |
| Authlib | 1.8.0 | 1.9.1 |
| certifi | 2026.7.22 | 2026.10.18 |
| joserfc | 1.7.5 | 1.7.6 |
| langgraph-checkpoint-postgres | 3.1.2 | 3.1.3 |
| langgraph-sdk | 0.4.5 | 0.4.6 |
| opentelemetry-api | 1.45.0 | 1.45.2 |
| Pillow | 12.3.0 | 13.0.0 |
| pyasn1 | 0.6.4 | 0.6.5 |
| pypdf | 6.19.0 | 6.21.4 |

The patched PostgreSQL checkpointer requires `langgraph-checkpoint>=4.3.0,<5.0.0`, so the lock updates it from 4.2.0 to 4.3.2. The matching OpenTelemetry semantic conventions dependency updates from 0.66b0 to 0.66b2 and requires API 1.45.2. The editable `adi-anvil` project has no PyPI advisory entry. Both audit commands and their exit requirements remain in the workflow.

The separate F3 browser commit scopes the lost-response test to the alert inside the application. Next.js 16.4.5 exposes a second alert for route announcements. The test still verifies the application's error, retry and notebook download.

The patched dependency set passed lint, TypeScript and the production build through `pnpm check`. It also passed 2,355 unit tests with three expected failures, all 27 browser tests, and 251 integration tests with the same 23 local skips and zero expected failures. Fresh and repeated migrations, the actual Neo4j outage and rebuild, and the exact F4 archive migration test all exited 0. These checks ran on provider-disabled disposable fixtures.
