# M1 assumptions — rlgym

Reviewed against `origin/main` at `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`, also verified as the remote `forge-v3-rlgym` base. Local topic `codex/m1-foundation-rlgym` is isolated. This is a pre-implementation inventory. M1-T1 waits for the exact comms approval.

| Task and proposed scope | Existing source evidence at the branch base |
|---|---|
| M1-T1 route snapshot | FastAPI instantiated at `services/backend/src/anvil/api.py:44`. Routers included at `:209,210,214,221,225,229`; workspace prefix `services/backend/src/anvil/rlgym/routes.py:27`. Iterate the actual routes without starting the app or lifespan. Q-6 records module-level app vs brief factory wording. |
| M1-T1 tables and tests | SQL sources `services/backend/migrations/039_rlgym_foundation.sql:184`, `041_rlgym_suites.sql:5`, `042_rlgym_runs.sql:14`, `043_rlgym_results.sql:5`. Latest verified filename `services/backend/migrations/094_rlgym_efficiency.sql`. Collect permitted fixture test IDs without any serving dependencies. |
| M1-T3 archive marker and references | `projects.projects.state/state_reason` at `services/backend/migrations/039_rlgym_foundation.sql:184–192`, `projects.project_exports:193`, `projects.task_imports:203`. `suites.suites` and `suites.suite_versions` at `041_rlgym_suites.sql:5,12`; `runs.runs` at `042_rlgym_runs.sql:14`; `results.reports/report_renders` at `043_rlgym_results.sql:5,12`. Add only `095_v3_archive.sql` for the project marker and use inheritance for child write refusal unless the Q-3 answer changes this interpretation. |
| M1-T3 suite and export mutation surfaces | `services/backend/src/anvil/rlgym/suites/routes.py:23` POST project suites and `:290` PATCH suite version; service `suites/service.py:1036` create_suite and `:1342` patch. `services/backend/src/anvil/rlgym/routes.py:109` POST exports; service `projects/service.py:277` receive_export. |
| M1-T3 run and grader mutation surfaces | `services/backend/src/anvil/rlgym/runs/routes.py:23,64,73,165` POST runs, grader drafts, draft-rescore, rescore. Service `runs/service.py:217,1782,2001` admission_check, start, rescore. Error `services/backend/src/anvil/rlgym/common.py:27,50` STATUS map and GymError. Reads `runs/routes.py:40,51,138` and `results/routes.py:16,28,141` preserve stored reports, runs and episodes. |
| M1-T4 Studio generator input | `services/backend/src/anvil/rlgym/enterprise_metrics.py:169` `Profile` is the candidate generator source and `results/benchmark.py:13` provides `METRICS`. `runs/worker.py:1026,1052` consumes `metric_observation`. Studio owns generated schemas. |
| M1-T6, T7 | Add vendored schemas, fixtures and `SHA256SUMS` at `contracts/studio-v3/`; add dedicated Python tests for schema/manifests and core terms. Existing contract-test precedent `services/backend/tests/unit/test_workspace_adapter_contracts.py:1`; the brief’s `services/backend/tests/contract` is absent at baseline. |
| M1-T8 Gym manifest evidence | Studio routes are cross-checked against Gym’s actual app router. No new Gym endpoints. The exact three path patterns named in the brief were not found by `git grep` in `services/backend/src/anvil/rlgym`. Q-2 records the real Studio caller. |

## Proposed new paths
- M1-T0: `docs/benchmark-v3/M1-ASSUMPTIONS.md`, `docs/benchmark-v3/M1-REPORT.md`; new against the verified base.
- M1-T1: `docs/benchmark-v3/SNAPSHOT-BASE/{routes.json,tables.txt,tests.txt,make_snapshot.*}`; created only after approval.
- M1-T2: `docs/benchmark-v3/{TRACE.md,QUESTIONS.md,REMOVED.md,CORE-PATHS.txt}`.
- M1-T3: new archive migration and REQ-B2 tests adjacent to confirmed application paths. Exact guard location and additional mutation scope depend on Q-3. New names and tests will be recorded with exact paths before implementation.
- M1-T6/T7: repo-local REQ-I2 and REQ-G3 tests, or their Studio counterparts as applicable. Domain terms remain fixture content only. New core directory entries are scoped to this milestone; neither historic code nor tests are retroactively scanned.
- Files named as **new** have no base line number. No inferred route, column, function, or use-case truth will be used as if it already exists.

## Questions and safe defaults
- Q-1 (M1-T0/G1): All fetched bases already track `.env.example` by filename. The literal gate regex matches it, while the repo instructions permit a configuration example. No file contents examined. Preserve the existing sample pending a decision on the exact gate; do not mark it passed.
- Q-2 (M1-T8): Studio coordinator actually invokes the absent Gym `selection-rules/resolve` route. The brief stops that subtask when used. Preserve it and do not add routes, delete callers, or rely on the stub as authority.
- Q-3 (M1-T3): Confirm archive guard breadth, Studio release resume/other writes, and how each platform recognizes v3 creation if there is no explicit version marker in its existing request. Preserve archived reads; do not invent markers or routes.
- Q-4 (M1-T5): Need exact authorized AML SOP packet and KYC K1 design/evaluator file paths. The previously cited local Downloads/Task path is absent. Do not substitute synthetic outcomes for SME truth.
- Q-5 (M1-T5/G1): Confirm K2 SOP and expected evidence, and accept explicit K3/K4 `BLOCKED.md` per T5 while those SOPs are unavailable. Distinguish README’s 8-use-case gate from six possible valid fixtures.
- Q-6 (M1-T1): Gym baseline builds a module-level FastAPI app. Confirm using its registered routes without starting the app is the intended snapshot target. No factory is assumed.
- Q-7 (M1-T0): Verify the untouched installed skill snapshot enters the Studio milestone draft PR targeting `forge-v3-studio`. The base branch currently remains the exact cut from main. No baseline skill behavior will be rewritten.

## Eval basic blocks · A-417 to A-419

| Existing source | Use |
|---|---|
| Studio `contracts/schemas/shared/template.v4.schema.json:215–308`, `api/utility/templates/v4_fit.py:310–335` | The V4 result kinds, parts, plan rules and source fields come from the existing procedure. |
| `services/backend/src/anvil/rlgym/routes.py:451` and `services/backend/src/anvil/rlgym/common.py:168–183,239–259` | Reuse person and peer scope, body-bound idempotency, and advisory serialization. |
| `services/backend/migrations/106_v4_export_snapshots.sql:1–13` and `services/backend/src/anvil/rlgym/projects/export_v4.py:244–260` | Read the pinned approved project export and its verified Studio publication. |
| Authoring `apps/api/src/benchmark-v3/v4-project-setup.ts:13–17,85–93`, `v4-setup-documents.ts:190–200` | Resolve the Setup value's document and named section, and fingerprint the source text. |
| `services/backend/src/anvil/rlgym/scoring/kinds.py:1307–1383`, `scoring/rubric.py:1–9` | Reuse the state comparison against the sealed environment snapshot. Existing GoZen rule execution remains in the M2 path. |
| `services/backend/src/anvil/rlgym/v3/pddl_lite.py:160–211`, `v3/plan_validate.py:122–201` | Reuse the deterministic validator and sealed observation pattern. The legacy v3 plan adapter keeps its contract. |
| `services/backend/src/anvil/rlgym/plugins/runner.py:20–47` | Run VAL with the existing pinned-image isolation flags. |
| `services/backend/migrations/107_v4_environment_readiness.sql:26–50` and `services/backend/src/anvil/rlgym/catalog/environment_readiness.py:334–385` | Use durable progress, workspace isolation and the existing local worker loop. |
| `apps/web/src/components/rlgym/Projects.tsx:273–384`, `Admin.tsx:204–256` | Use the existing Admin and project surfaces for Eval Fit receipts and library cards. |
