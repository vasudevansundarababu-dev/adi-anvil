# Benchmark v3 traceability in RL Gym

| REQ id | Milestone-task | Files (path) | Tests (test id) | Status |
| --- | --- | --- | --- | --- |
| REQ-B1 | M1-T0 | M1-REPORT.md | — | not started |
| REQ-B2 | M1-T3 | services/backend/migrations/095_v3_archive.sql, services/backend/src/anvil/rlgym/v3/archive.py, apps/web/src/components/rlgym/Projects.tsx | services/backend/tests/contract/test_req_b2_archive.py | met |
| REQ-B4 | M1-T1 | SNAPSHOT-BASE/ | Repeat generation and byte comparison in M1-REPORT.md | partial |
| REQ-B5 | M1-T2 | TRACE.md | Four-file existence and whitespace check in M1-REPORT.md | partial |
| REQ-G3 | M1-T7 | CORE-PATHS.txt, services/backend/src/anvil/rlgym/v3/ | services/backend/tests/contract/test_req_g3_domain_neutral.py | met |
| REQ-T1 | M1-T6 | contracts/studio-v3/schemas/template.v3.schema.json | test_req_i2_req_t1_req_t2_req_t3_fixture_inventory; test_req_i2_exact_negative_schema_pointer | met |
| REQ-T2 | M1-T6 | contracts/studio-v3/schemas/check.v1.schema.json | test_req_i2_req_t1_req_t2_req_t3_fixture_inventory; test_req_i2_exact_negative_schema_pointer | met |
| REQ-T3 | M1-T6 | contracts/studio-v3/schemas/template.v3.schema.json | test_req_i2_positive_fixture_schema | partial |
| REQ-P2 | M1-T6 | contracts/studio-v3/schemas/plan.v1.schema.json | test_req_i2_positive_fixture_schema; test_req_i2_req_p2_fixture_workflow_controls | met |
| REQ-E5 | M1-T6; M3 runtime | contracts/studio-v3/schemas/conformance.v1.schema.json | test_req_i2_positive_fixture_schema via shared validator setup | partial |
| REQ-I1 | M1 onwards | contracts/studio-v3/SHA256SUMS | test_req_i2_vendored_bytes_match_studio_and_profile_pin | partial |
| REQ-I2 | M1-T6 | contracts/studio-v3/, services/backend/tests/contract/test_req_i2_studio_contracts.py | test_req_i2_vendored_bytes_match_studio_and_profile_pin; test_req_i2_positive_fixture_schema; test_req_i2_exact_negative_schema_pointer; test_req_i2_all_schema_references_resolve_offline; test_req_i2_compiled_bundle_nonempty_release_gate | met |
| REQ-I3 | M1-T1, Studio M1-T8 | SNAPSHOT-BASE/routes.json | T1 repeat generation; Studio route parity pending | partial |
| REQ-I4 | M1 onwards | — | — | not started |
| REQ-I5 | M3–M6 | — | — | not started |
| REQ-O3 | M1 G1 | M1-REPORT.md | A-1 tracked filename gate | partial |
