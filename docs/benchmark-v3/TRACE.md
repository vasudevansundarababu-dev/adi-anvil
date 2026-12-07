# Benchmark v3 traceability in RL Gym

| REQ id | Milestone-task | Files (path) | Tests (test id) | Status |
| --- | --- | --- | --- | --- |
| REQ-B1 | M1-T0, M1-F2 | M1-REPORT.md | GitHub readback of draft PR #25 and its `forge-v3-rlgym` base | met |
| REQ-B2 | M1-T3, M1-F4 | services/backend/migrations/095_v3_archive.sql, services/backend/src/anvil/rlgym/v3/archive.py, apps/web/src/components/rlgym/Projects.tsx, .github/workflows/local-fixture.yml | services/backend/tests/contract/test_req_b2_archive.py, including required CI test `test_req_b2_archive_migration_preserves_rows_and_is_idempotent` | met |
| REQ-B4 | M1-T1, M1-F3 | SNAPSHOT-BASE/ | Repeat generation and byte comparison in M1-REPORT.md | partial |
| REQ-B5 | M1-T2, M1-F2 | TRACE.md | Four-file existence and whitespace check in M1-REPORT.md | partial |
| REQ-G3 | M1-T7, M2-T9 | CORE-PATHS.txt, services/backend/src/anvil/rlgym/v3/, services/plugins/pattern-match/ | test_req_g3_core_source_is_domain_neutral; test_req_g3_pattern_verifier_uses_only_declared_inputs | met |
| REQ-G4 | M2-T11, M2-T14 | services/backend/src/anvil/rlgym/v3/scripted.py | test_req_g4_truth_trajectory_checks_expected_values_without_exposing_truth; test_req_g4_each_supported_fault_is_isolated_and_schema_valid; eight-family dry-run receipts in M2-T14 | partial |
| REQ-V1 | M2-T9, M2-T12 | services/plugins/pattern-match/, services/backend/src/anvil/rlgym/scoring/kinds.py | test_req_v1_pattern_known_cases; test_req_v1_pattern_exact_sets_and_partial_diagnostics | partial |
| REQ-T1 | M1-T6 | contracts/studio-v3/schemas/template.v3.schema.json | test_req_i2_req_t1_req_t2_req_t3_fixture_inventory; test_req_i2_exact_negative_schema_pointer | met |
| REQ-T2 | M1-T6 | contracts/studio-v3/schemas/check.v1.schema.json | test_req_i2_req_t1_req_t2_req_t3_fixture_inventory; test_req_i2_exact_negative_schema_pointer | met |
| REQ-T3 | M1-T6, M3-T3 | contracts/studio-v3/schemas/template.v3.schema.json | test_req_i2_positive_fixture_schema; environment case system in Studio M3-T3 | partial |
| REQ-P2 | M1-T6 | contracts/studio-v3/schemas/plan.v1.schema.json | test_req_i2_positive_fixture_schema; test_req_i2_req_p2_fixture_workflow_controls | met |
| REQ-E5 | M1-T6, M2-T10, M3-T7, M4-T5, M5-T2, M5-T8 | contracts/studio-v3/schemas/conformance.v1.schema.json | test_req_i2_positive_fixture_schema via shared validator setup; pinned import, conformance, truth and project/export bindings in the listed later tasks | partial |
| REQ-E6 | M2-T13 | services/stubs/env_image/golden_kyc_env.py, services/stubs/studio_stub.py, services/backend/src/anvil/rlgym/runs/worker.py | test_req_e6_stdio_observations_recovery_and_reset; test_req_e6_studio_http_stub_emits_the_same_wire_schema | partial |
| REQ-I1 | M1-T6, M2-T6/T10/T12, M3-T7/T12, M4-T5/T10, M5-T11 | contracts/studio-v3/SHA256SUMS | test_req_i2_vendored_bytes_match_studio_and_profile_pin; runtime integration and frozen grading inputs in the listed later tasks | partial |
| REQ-I2 | M1-T6 | contracts/studio-v3/, services/backend/tests/contract/test_req_i2_studio_contracts.py | test_req_i2_vendored_bytes_match_studio_and_profile_pin; test_req_i2_positive_fixture_schema; test_req_i2_exact_negative_schema_pointer; test_req_i2_all_schema_references_resolve_offline; test_req_i2_compiled_bundle_nonempty_release_gate | met |
| REQ-I3 | M1-T1, Studio M1-T8, M3-T7, M4-T5, A-2 / E-1 | SNAPSHOT-BASE/routes.json | T1 repeat generation; Studio client parity accepts the existing E-1 caller until the M3-T7 / M4-T5 effective-binding flow | partial |
| REQ-I4 | M1-T3, M2-T6/T10, M3-T9/T10, M5-T2/T3 | SNAPSHOT-BASE/routes.json | M1 empty route diff; idempotency and draft revision tests belong to the listed mutation tasks | partial |
| REQ-I5 | M3–M6 | — | — | not started |
| REQ-O3 | M1 G1 | M1-REPORT.md | A-1 tracked filename gate | partial |

| REQ-V4 | M2-T8/T14 | services/backend/src/anvil/rlgym/v3/pddl_lite.py and plan_validate.py | test_req_v4_vendored_planner_matches_studio_pin, test_req_v4_actual_order_and_goal_from_harness, test_req_v4_observation_and_authority_are_independent_of_overall_verdict | 40 fixture truth plans reached their goals; 91 wrong-order mutations also changed dependent checks |
| REQ-RP2 | M2-T14/T15 | scripts/v3_dry_run.py, scripts/verify_v3_dry_run.py, results/benchmark.py, results/skills.py | test_req_rp2_native_fixture_skill_surface_preserves_legacy_and_declared_values, eight authenticated reports | partial, 101/128 measured; exact missing rows in M2-REPORT |
| REQ-V2 | M2-T12/T15 | v3/grade.py, v3/fixture_faults.py, v3/fixture_safety.py | native 1,318 single-fault sweep and 12 compiled guard controls | partial, 91 dependent path changes and 424 unavailable controls |
| REQ-RP6 | M2-T14/T15 | v3/, results/benchmark.py::scorecard | domain-neutral source scan and eight-family benchmark GET | v3 path verified, historical supplements retain their original bindings |
| REQ-P5 | M2-T14, M4 | results/skills.py::benchmark_profile | test_req_rp2_native_fixture_skill_surface_preserves_legacy_and_declared_values | 13 native skill entries; evidence-derived scoring pending M4 |
