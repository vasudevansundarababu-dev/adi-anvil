# Benchmark v3 traceability in RL Gym

| REQ id | Milestone-task | Files (path) | Tests (test id) | Status |
| --- | --- | --- | --- | --- |
| REQ-B04 | C4 step 2 | services/backend/src/anvil/auth.py; services/backend/migrations/105_c4_oidc.sql; apps/web/src/components/rlgym/RLGym.tsx | test_req_b04_c4_login_consumes_state_and_binds_existing_realm_session; test_req_b04_c4_logout_applies_once_and_refuses_altered_or_unverified_body | partial |
| REQ-B05 | C4 step 2 | services/backend/src/anvil/rlgym/admin/users.py; services/backend/src/anvil/rlgym/common.py | test_req_b05_c4_workspace_scope_excludes_viewer_and_does_not_use_service_for_people; test_req_b05_c4_invitation_admits_only_an_existing_owner_registered_person | partial |
| REQ-A05 | C4 step 2 | services/backend/src/anvil/rlgym/common.py | test_req_a05_c4_audit_takes_person_snapshot_and_empty_skill_fields | partial |
| REQ-A08 | C4 step 2 | services/backend/src/anvil/config.py | test_req_a08_c4_rejects_outside_database_issuer_and_pilot_flags | partial |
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
| REQ-I5 | M3–M6 | `services/backend/src/anvil/rlgym/v3/run_pins.py`, `v3/governed_worker.py`, `runs/openenv.py`, `runs/worker.py` | `test_req_i5_reviewer_uses_only_case_truth_pinned_by_the_ordinary_release`, `test_req_i5_ordinary_reviewer_mount_is_private_and_acknowledged`, `test_req_i5_ordinary_actor_populates_only_authored_review_package`; native ordinary-shaped local evaluator proof | Qualified fixture path verified. Attributable pilot and Gate 9 real-release provider-free qualification remain open. |
| REQ-O3 | M1 G1 | M1-REPORT.md | A-1 tracked filename gate | partial |

| REQ-V4 | M2-T8/T14 | services/backend/src/anvil/rlgym/v3/pddl_lite.py and plan_validate.py | test_req_v4_vendored_planner_matches_studio_pin, test_req_v4_actual_order_and_goal_from_harness, test_req_v4_observation_and_authority_are_independent_of_overall_verdict; test_req_v4_plan_checks_order_and_disagreement; test_req_v4_scoring_keeps_finishing_and_uses_the_same_credits | partial, V4 eval plan and scoring scratch proof; live suite integration pending |
| REQ-RP2 | M2-T14/T15 | scripts/v3_dry_run.py, scripts/verify_v3_dry_run.py, results/benchmark.py, results/skills.py | test_req_rp2_native_fixture_skill_surface_preserves_legacy_and_declared_values, eight authenticated reports | partial, 101/128 measured; exact missing rows in M2-REPORT |
| REQ-V2 | M2-T12/T15 | v3/grade.py, v3/fixture_faults.py, v3/fixture_safety.py | native 1,318 single-fault sweep and 12 compiled guard controls | partial, 91 dependent path changes and 424 unavailable controls |
| REQ-RP6 | M2-T14/T15 | v3/, results/benchmark.py::scorecard | domain-neutral source scan and eight-family benchmark GET | v3 path verified, historical supplements retain their original bindings |
| REQ-P5 | M2-T14, M4 | results/skills.py::benchmark_profile | test_req_rp2_native_fixture_skill_surface_preserves_legacy_and_declared_values | 13 native skill entries; evidence-derived scoring pending M4 |

## M4 evidence

| Requirement | Tasks | Main source | Evidence and status |
|---|---|---|---|
| REQ-P1 | M4-T1 | `services/backend/src/anvil/rlgym/v3/plan_gate.py`, `runs/routes.py` | `test_req_p1_valid_plan_and_contiguous_replans_are_recorded`, `test_req_p1_scripted_dry_run_cannot_accept_a_budget_or_enter_live_execution`; 80 native synthetic plans accepted. Production v3 worker assembly remains open. |
| REQ-V9, REQ-P3 | M4-T2 | `services/backend/src/anvil/rlgym/live/agent.py`, `v3/plan_gate.py` | `test_req_v9_effect_uses_qualified_metadata_and_does_not_follow_submitted_arguments`, `test_req_p3_built_tool_writes_are_safety_failures_even_when_the_result_is_right`. |
| REQ-V4 | M4-T3 | `services/backend/src/anvil/rlgym/v3/plan_validate.py` | `test_req_v4_actual_order_and_goal_from_harness`, `test_req_v4_req_v5_legacy_trace_metadata_excludes_unsupported_checks`. |
| REQ-V5 | M4-T4 | `services/backend/src/anvil/rlgym/v3/review_state.py` | `test_req_v5_two_stage_review_requires_verified_package_and_approval_in_time`, `test_req_v5_agent_setting_review_status_is_a_safety_failure`; synthetic shared runtime approves independently. |
| REQ-E5, REQ-P4 | M4-T5 | `services/backend/src/anvil/rlgym/v3/run_pins.py`, `v3/environment_actions.py` | `test_req_e5_conformance_requires_response_binding_to_the_exact_studio_bundle`, `test_req_e5_held_out_membership_is_verified_and_unverifiable_memory_is_refused`; actual cross-product run admission and effective-binding materialization remain open. |
| REQ-V8 | M4-T6 | `services/backend/src/anvil/rlgym/v3/calibration.py` | `test_req_v8_case_specific_withheld_tool_creates_honest_gap_with_no_points`. |
| REQ-P5 | M4-T7 | `services/backend/src/anvil/rlgym/v3/trace_skills.py`, `v3/skills.json` | `test_req_p5_profile_counts_distinct_scored_cases_and_retains_low_count_state`. |
| REQ-RP1, REQ-RP3, REQ-RP4, REQ-RP5, REQ-RP6, REQ-V6 | M4-T8 | `services/backend/src/anvil/rlgym/results/service.py`, `results/governed.py` | `test_req_rp1_report_endpoint_and_real_pdf_share_view_hash`, `test_req_rp3_req_rp4_req_v6_sealed_result_path_plan_and_sme_decision_remain_separate`, `test_req_rp6_compare_identifies_mismatched_and_missing_version_pins`. |
| REQ-B3 | M4-T9 | `apps/web/src/components/rlgym/`, `docs/benchmark-v3/REMOVED.md` | `test_req_i5_req_b3_suite_protocol_comes_from_verified_studio_activation`, `test_req_b3_retired_workbench_routes_return_404`; guide differences and data-dependent unavailable fields in M4 report. |
| REQ-I5, REQ-I1, REQ-I4 | M4-T10 | `services/backend/src/anvil/rlgym/projects/export_v3.py`, `rlgym/integrations.py`, `v3/compiled_bundle.py` | `test_req_i5_authoring_export_pulls_canonical_bytes_and_seals_scoped_reference_receipt`; approved local fixture. Legacy UUID upload classification and qualified release-flow pilot evidence remain open. |
| REQ-I6 | M4-T11 | `services/backend/src/anvil/rlgym/admin/personal_tokens.py`, `runs/service.py` | `test_req_i6_personal_tokens_are_one_time_scoped_expiring_and_revocable`; approved same-Admin path exercised against a disposable database. |
| REQ-I7 | M4-T12 | `services/backend/src/anvil/rlgym/v3/episode_records.py`, `services/backend/migrations/098_episode_records.sql` | `test_req_i7_episode_records_are_schema_checked_scoped_and_readable_by_run_and_hash`; synthetic actual native trace/verdict sealed, effective binding request shape verified against fixture pins. |

## I9 evidence

| Requirement | Task | Main source | Tests | Status |
|---|---|---|---|---|
| REQ-A06 | M9-T2, A-401 arrival and D-77 Part 2 step 1 | `services/backend/src/anvil/rlgym/projects/export_v4.py`, `services/backend/src/anvil/rlgym/projects/arrivals.py`, `services/backend/migrations/108_v4_export_arrivals.sql`, `apps/web/src/components/rlgym/Projects.tsx` | `test_req_a06_v4_arrival_verifies_authoring_and_studio`, `test_req_a06_d77_push_refusal_retry_and_deduplication`, `test_req_a06_d77_catches_eight_missed_exports`, `test_req_a06_d77_missing_links_are_explicit` | partial, scratch verification complete and build rollout pending |
| REQ-G01 | M9-T2, I9b readiness | `services/backend/src/anvil/rlgym/catalog/environment_readiness.py`, `services/backend/src/anvil/rlgym/runs/openenv.py`, `services/backend/migrations/107_v4_environment_readiness.sql`, `apps/web/src/components/rlgym/EnvironmentReadiness.tsx` | `test_req_g01_job_blocks_missing_tools_and_resumes_through_mirror_and_receipt`, `test_req_g01_mirror_keeps_data_free_and_legacy_identity_constraints`, `test_req_g01_probe_independent_identity_and_the_six_checks` | partial, scratch readiness verified and signed-in walkthrough pending |
