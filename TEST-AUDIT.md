# RL Gym backend test audit (1 Jan 2027)

Audit of `services/backend/tests` on `automation/v3-build` head `64ba2e7c` (rebased on `aae33808` on 2 Jan, see below), for a small core regression suite for the
current V4 flow. Nothing was deleted, skipped or changed in any test file: legacy tests are listed here for the owner to
decide.

## Summary

| Class | Files | Tests |
|---|---|---|
| core | 93 | 916 |
| supporting | 60 | 652 |
| legacy | 298 | 2770 |
| all | 451 | 4338 |

Core files by flow area: calibration 8, data 19, import 4, judges 5, reports 3, rules 16, runs-live 10, runs-mock 5, suites 3, zen-grading 20.

- **core**: exercises the current V4 flow directly: V4 project import, Rules (ZEN), Data (data sets, readiness, bank
  snapshots), suites, runs (mock and live), ZEN grading, LLM judges and calibration, run reports.
- **supporting**: current code that is not the main flow, or infrastructure (auth, security, config, migrations, helpers).
- **legacy**: tied to older designs: the Benchmark v3 governed path (most `tests/contract/test_req_*`), the Nov 2026
  RL Gym v2 design (about 150 `test_rlgym_*` unit files: KYC Judgment graders, S7 scoring, template v2, the v2 run
  worker), Anvil classic (workspace, harbor, praxis, marketing, science exports, golden exports), one-off scratch files.
  V4 code still imports `v3.grade` and `v3.archive`, so the v3 code itself cannot simply go.

Test counts are from the full run on head. `tests/integration` (44 files) is never collected here or in the
coordinator's run (see failures), so its files show 0 tests.

## Core regression suite

- List: `services/backend/tests/CORE-REGRESSION.txt` (one path per line, grouped by flow area). Edit the list, not
  the test files.
- Runner: `scripts/core-regression.sh [pytest args]`. It uses `services/backend/.venv/bin/python` (override with
  `PYTHON=`), adds `ZEN_PATH=` to `PYTHONPATH` if `zen_engine` is not installed in the venv, points every database
  URL at a closed port, and turns live providers and real email off. No database, stack or model calls.
- 83 files are run (71 on 1 Jan, plus the 10 added on 2 Jan, plus the 2 K2 files `test_compiled_step_order` and `test_bank_business_check`). 12 further core files skip entirely without a scratch PostgreSQL or the running stack
  (`M4_GYM_SCRATCH_ADMIN_URL`, `E017_DB`, `M6_*` and similar); they are listed as comments at the end of the list and
  marked `db` below. Run them with their scratch variables when a change touches their area.

## Proof on head `64ba2e7c` (rebased on `aae33808` on 2 Jan, see below)

Same environment as the coordinator's `backend.sh` (databases on a closed port, live providers off), Python 3.12
venv from `uv sync --frozen`, `zen_engine` 2.1.3 on `PYTHONPATH`, on this Mac:

| Run | Command | Result | Time |
|---|---|---|---|
| Full backend | `python -m pytest -q --continue-on-collection-errors tests` (from `services/backend`) | 3,993 passed, 10 failed, 232 skipped, 4 xfailed, 1 collection error (`tests/integration`) | 78.5 s (84 s wall) |
| Core | `ZEN_PATH=/tmp/a578-zen-2.1.3 scripts/core-regression.sh` | 706 passed, 35 skipped, 0 failed | 55.6 s (57 s wall) |

The RL Gym's full backend run already takes about a minute and a half, so the core list saves little time here. What
it adds is focus: a failure in it is a failure in the V4 flow. Most of the time in a 40 to 50 minute check goes to the
Authoring full run (see that repo's `TEST-AUDIT.md`). The slowest core files are `test_zen_grading_unit` (12 s),
`test_suite_offline_evaluators` (9 s) and `test_zen_grading_script_facts` (9 s); they start the offline ZEN engine.

The coordinator's A-607 full run (sandboxed) showed 20 failed and 4 errors. The extra 14 there all pass on this Mac:
`test_zen_grading_derived` (6), `test_nb_tl_truth_labels` (2), `test_nb_f_private_cases`, `test_nb_er_environment_reader`
and the 3 errors in `test_zen_pinned_rule_values`. They need the offline ZEN engine or verifier image, which the
sandbox could not start ("unavailable pinned ZEN verifier image" in that checkpoint). They are core and real tests;
in the sandbox they fail for environment reasons, not product ones.

## Gaps found

- `tests/integration` never runs: its `conftest.py` imports `test_api_security`, which reads
  `.local/demo-identities.json` at import, and it needs a running local stack. So no integration test is part of any
  check today.
- Many core files skip silently without a scratch PostgreSQL (`test_zen_grading_store`, `test_req_m6_suite_runs`,
  `test_req_g1_live_suite_runs`, `test_req_m4_llm_judge_store` and others). A green unit run does not cover stored
  grading, stored judge calibration or the live suite run end to end.
- Lanes (`e017_proof`) are not on the V4 path; only the budget counter and provider pacing (`e017_concurrency`) are.


## Rebased on 2 Jan 2027 (head `aae33808`)

Rebased onto `aae33808` (#217 to #220). No upstream change touched a retired file. Ten new unit files cover the K1
flow and were added to the core list: `test_answers_in_force_unit`, `test_citation_grading_unit`,
`test_grading_safety_rules_unit`, `test_perfect_agent_chain_gaps_unit` (zen-grading), `test_bank_environment_case_parties`,
`test_collection_keys_unit` (data), `test_regulations_via_policy_read_unit`, `test_rules_via_policy_read_unit` (rules),
`test_live_assignment_no_rule_names_unit`, `test_live_step_format_unit` (runs-live). Core now runs 81 files.

| Run on the rebased branch | Result | Time |
|---|---|---|
| Core, `scripts/core-regression.sh` | 809 passed, 35 skipped, 0 failed | 51 s (53 s wall) |
| Same core files on the base `aae33808` | 809 passed, 35 skipped, 0 failed | 64 s |
| Current full suite, `pytest tests` | 1,422 passed, 1 failed (`test_c6_a08`), 145 skipped, 4 xfailed, 1 error (`tests/integration`) | 68 s (71 s wall) |

## Retired tests (owner, 1 Jan 2027)

Owner's decision: only K1 and the templates being authored now (K2) are current; tests for older templates and
environments are not counted. The legacy files were moved, not deleted, to `services/backend/tests_legacy/`, one
folder per original folder and at the same depth, so `Path(__file__).parents[n]` still resolves. The default
`pytest tests` no longer collects them. Run them with `python -m pytest tests_legacy` from `services/backend`.

- `tests_legacy/conftest.py` puts the original `tests/<dir>` folders on `sys.path`, since many retired files import
  current helpers; `tests_legacy/{unit,integration,e017}/conftest.py` load the fixtures and hooks of the matching
  `tests/<dir>/conftest.py`; `tests_legacy/fixtures` is a symlink to `../tests/fixtures`.
- Two legacy files stay in `tests/integration` because current integration tests import them:
  `test_rlgym_v2.py` and `test_rlgym_v2_runs.py`. So 296 of the 298 legacy files moved.
- One current test changed one line: `tests/unit/test_c6_build_principles.py` skips `tests_legacy` as it already skips
  `tests`.

Proof, same environment as above:

| Run | Result | Time |
|---|---|---|
| Before: `pytest tests` (everything) | 3,993 passed, 10 failed, 232 skipped, 4 xfailed, 1 error | 78.5 s |
| After: `pytest tests` (current only) | 1,319 passed, 1 failed, 145 skipped, 4 xfailed, 1 error | 71 s |
| After: `pytest tests_legacy` | 2,674 passed, 9 failed, 87 skipped | 17 s |

Test by test, all 4,240 outcomes match the run before the move. The only difference is that the retired
`tests_legacy/integration` folder now reports the same collection error (`.local/demo-identities.json` missing) as
`tests/integration`. The one failure left in the current run is `test_c6_a08` (legacy cause, below). The current
suite's time barely changes because most of it is the ZEN engine tests, which are core.


## Long-standing failures on head

Each failing test, marked legacy or real, with why.
All failures below are classified **legacy**. None of them shows a defect in the current V4 flow.

- `tests/contract/test_req_e5_governed_run_routing.py::test_req_e5_a59_fixture_approved_normal_run_is_refused_without_legacy_dispatch[marker0]`, `[marker1]`, `[marker2]`: **legacy**. The mocked project row has no `template_id`. Since A-488 (b3631fea, 24 Dec), `runs.service.admission_check` calls `retirement.require_template(project["template_id"], ...)` before it routes to `v3.governed_run`, so the KeyError comes from the stale mock. Real project rows always carry the column. The path under test is the v3 governed bundle route, which V4 suite runs replaced.
- `tests/contract/test_req_i5_a286_episode_timeout.py::test_typed_wall_limit_stops_dispatch_but_admin_requests_can_still_seal`: **legacy**. Commit 83346f1a (29 Dec) changed `openenv` so that `op: state` reads `/state` through `read_state(bridge)` → `bridge.call`. The test's fake bridge answers every `call` with 409 and still puts the state in `bridge.ok`, so `read_state` raises. This is a stale fake for the v3 `governed_deadline` path (only `runs/worker.py` sets it), not a product bug.
- `tests/unit/test_c6_build_principles.py::test_c6_a08_external_build_config_does_not_name_pilot_endpoints`: **legacy**. This is an environment dependency, not a code defect: the test needs a separately kept `gym.env` at `<repo>/../gym.env` or in `ANVIL_C6_BUILD_CONFIG`. That file does not exist beside this worktree, or beside `Code-Repo` either. The check guards against pilot endpoints, and the pilot was removed in A-597.
- `tests/unit/test_praxis_executable.py::test_golden_roundtrip_private_projection_and_independent_rule_cases[01-marketing.export|02-kyc_aml.export|03-fraud.export]`: **legacy**. The test does `from scripts.verify_golden_imports import evaluator`, which needs the repo root on `sys.path`, so it fails with `ModuleNotFoundError: scripts` when run from services/backend. It covers Praxis golden-v3 exports from Anvil classic, which the RL Gym does not use.
- `tests/unit/test_science_exports.py::test_original_fixture_integrity_and_independent_calculations`: **legacy**. `fixtures.trusted()` raises "Missing configuration: ANVIL_FIXTURE_MODE". These are Anvil-classic science export fixtures, not RL Gym code.
- `tests/unit/test_science_exports.py::test_rubric_rejects_missing_anchors_and_bad_weights`: **legacy**. Same cause: `trusted("rubric-template.json")` needs ANVIL_FIXTURE_MODE. This is the Anvil-classic rubric template.
- `tests/integration` (collection error): **legacy** for the run. `integration/conftest.py` imports `test_api_security`, which reads `.local/demo-identities.json` at import time. The file is missing, so the whole directory fails to collect. These tests need a running local stack, and the coordinator's run never collects them. Most of the files (v2 work packages, v3 storage, Anvil workspace) are legacy anyway.

## Principles check

- P20 (verify before telling): every count and time above comes from runs on the named head in this audit's own
  worktree; what was not run is said (integration and scratch-database files, `web/` tests, live calls).
- P21 (nothing changed without the owner's word): the owner asked on 1 Jan 2027 to retire the old suites, and said
  only K1 and the templates being authored now count. Legacy files were moved, not deleted or skipped. Edits inside
  test files are limited to import paths in retired files and one exclusion line in one current guard test.
- P22 (no paid calls): the runs use fake transports and mock models; live providers are off in the runner.
- P24 (no browser checks on GitHub): nothing was pushed. The commit is marked `[skip ci]`; before any push, the
  target branch's workflows must be read again.
- P25 (Synthetic Bank is not a playground): every run used a throwaway local database or none; no build, pilot or
  Synthetic Bank database was touched, and the runner never sets the scratch variables that point at build ports.
- P16 (nothing written for one template or project): the runner and list name no use case, template or bank.

## Every test file

`In core list`: yes = run by the core suite; db = core, but it skips entirely without a scratch database or stack, so it is listed only as a comment. Tests = test cases collected in the full run on head (0 = not collected or not reached). `Now at` = where the file lives after the retirement (blank = unchanged).

| File | Class | Area | In core list | Tests | Now at | Reason |
|---|---|---|---|---|---|---|
| `tests/unit/test_a604_judge_prep.py` | core | calibration | yes | 5 |  | Library calibration uses newest usable dataset |
| `tests/unit/test_a607_claude_writer.py` | core | calibration | yes | 8 |  | Calibration writer (Claude/Anthropic) behaviour |
| `tests/unit/test_a608_calibration_point_ids.py` | core | calibration | yes | 7 |  | Calibration labels: point ids / SME label revisions |
| `tests/unit/test_a611_label_revisions.py` | core | calibration | yes | 5 |  | Calibration labels: point ids / SME label revisions |
| `tests/unit/test_a613_calibration_writer.py` | core | calibration | yes | 7 |  | Calibration writer (Claude/Anthropic) behaviour |
| `tests/unit/test_req_d105_judge_dataset_cases.py` | core | calibration | db | 5 |  | Judge calibration set from dataset cases, not V4 env (D-105) |
| `tests/unit/test_req_m4_design_file_proof.py` | core | calibration | db | 1 |  | Make ready writes judge version and calibration sets (needs scratch PG + M4_DESIGN_FILE) |
| `tests/unit/test_req_m4_llm_judge_store.py` | core | calibration | db | 5 |  | Make ready through calibration 95% gate, approval, rescoring (needs scratch PG, skips otherwise) |
| `tests/contract/test_req_g01_environment_readiness.py` | core | data | yes | 12 |  | V4 environment readiness probe, six checks, registry mirror |
| `tests/unit/test_a501_case_scope.py` | core | data | yes | 4 |  | Case scope binds approved revision; limits restored fact reads |
| `tests/unit/test_a585_dataset_reset.py` | core | data | yes | 6 |  | Dataset episode reset projects pinned library and clock (A-585) |
| `tests/unit/test_bank_environment_case_parties.py` | core | data | yes | 8 |  | Reader finds every party on a case and their records through the bank service |
| `tests/unit/test_bank_environment_scoped_facts.py` | core | data | yes | 4 |  | Synthetic Bank environment reader field scope (services/bank-environment) |
| `tests/unit/test_collection_keys_unit.py` | core | data | yes | 6 |  | Every bank collection a read returns has a key, so citations match (#109) |
| `tests/unit/test_confirmed_bank_data_requests.py` | core | data | yes | 4 |  | Confirmed bank data requests to Studio, roles and split |
| `tests/unit/test_data_studio_data_sets_unit.py` | core | data | yes | 11 |  | Data Studio Find in bank / Save / Check request (1 Jan 2027 design) |
| `tests/unit/test_data_studio_situation_cases.py` | core | data | yes | 9 |  | Data Studio situation cases via Studio fact-driven generator |
| `tests/unit/test_nb_c_bank_snapshot.py` | core | data | yes | 36 |  | Studio bank snapshot integrity and private labels |
| `tests/unit/test_nb_er_environment_reader.py` | core | data | yes | 16 |  | Environment reader facts over sealed env rows (Task ER) |
| `tests/unit/test_req_d102_newer_environment_ready.py` | core | data | yes | 4 |  | Newer fitted environment version made ready (D-102) |
| `tests/unit/test_req_d103_case_procedure_names.py` | core | data | yes | 6 |  | Case procedure names sent at reset to one V4 env version (D-103) |
| `tests/unit/test_req_d98_case_reference_pure.py` | core | data | yes | 10 |  | Make evals ready: proven case right answer, pure (D-98) |
| `tests/unit/test_req_d99_decision_tools_proof.py` | core | data | yes | 6 |  | D-98 proof replays decision/review/gate tools (D-99) |
| `tests/unit/test_req_g01_dataset_experiments.py` | core | data | db | 8 |  | Dataset experiments over scratch projects (needs scratch PG, skips otherwise) |
| `tests/unit/test_req_g03_dataset_split.py` | core | data | yes | 5 |  | Dataset customer split, create-suite gap, bank snapshot reset |
| `tests/unit/test_scoped_query_proof.py` | core | data | yes | 3 |  | Dataset proof typed query evidence and scope |
| `tests/unit/test_zen_grading_bank_revision.py` | core | data | yes | 3 |  | Dataset version pins one bank revision |
| `tests/contract/test_req_a06_v4_agreed_shape.py` | core | import | yes | 12 |  | V4 push intake accepts agreed adi.forge.project-export.v4 shape (export_v4) |
| `tests/contract/test_req_a06_v4_arrival.py` | core | import | yes | 17 |  | V4 export arrival: verify Authoring/Studio, receipt, dedup, zen readiness |
| `tests/unit/test_a606_v4_project_readiness.py` | core | import | yes | 2 |  | V4 project readiness refresh and view after import |
| `tests/unit/test_req_v4_d94_task_diagram.py` | core | import | yes | 4 |  | Task tab diagram from released template v4 (needs_first ordering) |
| `tests/unit/test_a610_provider_errors.py` | core | judges | yes | 25 |  | Judge/writer provider error reasons shown and logged (A-610) |
| `tests/unit/test_req_a485_judged_only_reader.py` | core | judges | yes | 6 |  | Judged-only rules graded through meaning-match judge |
| `tests/unit/test_req_i05_d89_judgment_rules.py` | core | judges | yes | 3 |  | Judge points validated vs policy; approval, calibration, report (needs scratch PG, skips otherwise) |
| `tests/unit/test_req_jm_judge_meaning.py` | core | judges | yes | 27 |  | LLM judge meaning match and threshold (JM) |
| `tests/unit/test_req_m4_llm_judge.py` | core | judges | yes | 26 |  | M4 judge service, family rule, points, mock judge and writer |
| `tests/unit/test_a609_judge_report.py` | core | reports | yes | 4 |  | Judge calibration section in V4 run report (A-609) |
| `tests/unit/test_req_m6_suite_runs_pure.py` | core | reports | yes | 4 |  | M6 findings, mock plan, error tallies, report order (pure) |
| `tests/unit/test_trace_report_unit.py` | core | reports | yes | 18 |  | Trace grader per-step results in run report and PDF |
| `tests/contract/test_req_m3_custom_code_flow.py` | core | rules | db | 1 |  | M3 custom-code rule flow end to end (needs M3_GYM_SCRATCH_SERVER, skips otherwise) |
| `tests/unit/test_d82_setup_fingerprint.py` | core | rules | yes | 3 |  | Rule Studio ZEN rule drafting/conversion fix (D-82..D-85) |
| `tests/unit/test_d83_zen_empty_cells.py` | core | rules | yes | 2 |  | Rule Studio ZEN rule drafting/conversion fix (D-82..D-85) |
| `tests/unit/test_d84_null_equals_missing.py` | core | rules | yes | 3 |  | Rule Studio ZEN rule drafting/conversion fix (D-82..D-85) |
| `tests/unit/test_d85_retry_conversion.py` | core | rules | yes | 2 |  | Rule Studio ZEN rule drafting/conversion fix (D-82..D-85) |
| `tests/unit/test_regulations_via_policy_read_unit.py` | core | rules | yes | 4 |  | policy.read also serves regulations (#108) |
| `tests/unit/test_req_d106_clause_subsections.py` | core | rules | yes | 6 |  | Setup clause text with sub-clauses for rules and judge points (D-106) |
| `tests/unit/test_req_i4_d100_fixed_rules.py` | core | rules | yes | 2 |  | Fixed rules, chained case proof and stated-reason judging (needs scratch PG, skips otherwise) |
| `tests/unit/test_req_i4_d104_confirm_examples.py` | core | rules | db | 6 |  | Admin confirms rule examples fingerprint; readiness unblocks (needs scratch PG, skips otherwise) |
| `tests/unit/test_req_m3_custom_code.py` | core | rules | yes | 14 |  | M3 custom code lint, contract, grading container and notebook |
| `tests/unit/test_req_v4_rule_bank.py` | core | rules | yes | 10 |  | V4 rule bank: bank fields, values and ZEN example checks (D-87/D-88) |
| `tests/unit/test_req_v4_rule_bank_values.py` | core | rules | yes | 10 |  | V4 rule bank: bank fields, values and ZEN example checks (D-87/D-88) |
| `tests/unit/test_req_v4_rule_studio.py` | core | rules | yes | 3 |  | Rule Studio resolves confirmed Setup text, offline pinned ZEN, trace |
| `tests/unit/test_rule_corrections.py` | core | rules | yes | 8 |  | Rule notebook corrections: compile, shape check, fact-map limits |
| `tests/unit/test_rules_via_policy_read_unit.py` | core | rules | yes | 9 |  | Agent finds each step rules through policy.read (#105, #106) |
| `tests/unit/test_zen_pinned_rule_values.py` | core | rules | yes | 5 |  | Pinned rule values: plan value rules graded from trace |
| `tests/e017/test_e017_concurrency.py` | core | runs-live | yes | 16 |  | Budget reservations, lane share and provider pacing on real PG (needs E017_DB, skips otherwise) |
| `tests/unit/test_a597_run_sets.py` | core | runs-live | yes | 16 |  | A-597 run screen: mock and paid models, price limit, confirmation |
| `tests/unit/test_a605_live_estimate.py` | core | runs-live | yes | 3 |  | Live estimate and confirmation with approval rows |
| `tests/unit/test_live_assignment_no_rule_names_unit.py` | core | runs-live | yes | 2 |  | Live assignment names no rules (#105) |
| `tests/unit/test_live_step_format_unit.py` | core | runs-live | yes | 16 |  | Live tool calls carry step in the right place (Live Run 20) |
| `tests/unit/test_req_g1_live_suite_runs.py` | core | runs-live | db | 11 |  | V4 live suite run through live path with fake transport (needs scratch PG, skips otherwise) |
| `tests/unit/test_req_g1_live_suite_runs_pure.py` | core | runs-live | yes | 12 |  | Live run judge family rule, gateway gate, instructions (pure) |
| `tests/unit/test_req_g1_store_keys.py` | core | runs-live | db | 4 |  | Live call key from Admin Keys store, fake transport (needs scratch PG, skips otherwise) |
| `tests/unit/test_rlgym_v2_live_unit.py` | core | runs-live | yes | 16 |  | Live gateway provider adapters on MockTransport, gates, key allowlist, cost |
| `tests/unit/test_run_area_owner_design.py` | core | runs-live | yes | 14 |  | Run area owner design: new run vs approvals, attempts, charts, cancel |
| `tests/unit/test_grader_step5_run_wiring.py` | core | runs-mock | yes | 2 |  | Scripted episode through bank handler, callback and official grading |
| `tests/unit/test_req_d98_case_reference.py` | core | runs-mock | db | 3 |  | Mock run plays stored reference play and scores (D-98) (needs scratch PG, skips otherwise) |
| `tests/unit/test_req_m6_acceptance.py` | core | runs-mock | db | 1 |  | M6 acceptance: mock run per design file, graded, report+PDF (needs M6_DESIGN_FILES) |
| `tests/unit/test_req_m6_suite_runs.py` | core | runs-mock | db | 18 |  | M6 suite runs on mock model: grading paths, reviews, rescoring (needs scratch PG, skips otherwise) |
| `tests/unit/test_suite_run_bank_lifetime.py` | core | runs-mock | yes | 9 |  | Suite run bank bridge lifetime, startup and queueing |
| `tests/unit/test_a561_library_readiness.py` | core | suites | yes | 22 |  | Library readiness to suite and mock report on onboarding cases |
| `tests/unit/test_req_d97_safety_data.py` | core | suites | yes | 7 |  | Trust & Safety data pinned with prompts and played (D-97; part scratch PG) |
| `tests/unit/test_req_i4_dataset_safety.py` | core | suites | yes | 2 |  | Dataset suite safety revisions and run episode plan (needs scratch PG, skips otherwise) |
| `tests/unit/test_answers_in_force_unit.py` | core | zen-grading | yes | 12 |  | Answer key and grader count only rules in force on the case date (#110) |
| `tests/unit/test_citation_grading_unit.py` | core | zen-grading | yes | 14 |  | What a claim may cite and what counts as a claimed action (#107) |
| `tests/unit/test_fact_map_studio_form.py` | core | zen-grading | yes | 17 |  | ZEN grading: fact map / rule service / case links |
| `tests/unit/test_grader_lane2_rule_service.py` | core | zen-grading | yes | 18 |  | ZEN grading: fact map / rule service / case links |
| `tests/unit/test_grading_case_links.py` | core | zen-grading | yes | 19 |  | ZEN grading: fact map / rule service / case links |
| `tests/unit/test_grading_link_model_registry.py` | core | zen-grading | yes | 2 |  | Grading link models from signed Studio release |
| `tests/unit/test_grading_safety_rules_unit.py` | core | zen-grading | yes | 15 |  | Critical-safety detectors: refused reads and authority (Live Run 22) |
| `tests/unit/test_nb_f_private_cases.py` | core | zen-grading | yes | 2 |  | Private labelled cases checker and snapshot sidecars |
| `tests/unit/test_nb_tl_truth_labels.py` | core | zen-grading | yes | 5 |  | Scripted episode graded on dataset truth labels |
| `tests/unit/test_perfect_agent_chain_gaps_unit.py` | core | zen-grading | yes | 13 |  | Perfect-agent chain gaps: party roles, end state, party ids (#114, #115) |
| `tests/unit/test_req_v4_basic_evaluators.py` | core | zen-grading | yes | 28 |  | V4 basic step evaluators: examples pass, planted faults fail |
| `tests/unit/test_suite_offline_evaluators.py` | core | zen-grading | yes | 4 |  | Suite sandbox per pin; episode rule expressions share ZEN |
| `tests/unit/test_zen_action_mapping.py` | core | zen-grading | yes | 2 |  | ZEN action mapping / Stage A case answers |
| `tests/unit/test_zen_case_answers.py` | core | zen-grading | yes | 7 |  | ZEN action mapping / Stage A case answers |
| `tests/unit/test_zen_grading_derived.py` | core | zen-grading | yes | 31 |  | ZEN derived and script facts (skips without offline ZEN image) |
| `tests/unit/test_zen_grading_script_facts.py` | core | zen-grading | yes | 8 |  | ZEN derived and script facts (skips without offline ZEN image) |
| `tests/unit/test_zen_grading_store.py` | core | zen-grading | db | 13 |  | Deterministic grading stored per project, full flow (needs scratch PG, skips otherwise) |
| `tests/unit/test_zen_grading_unit.py` | core | zen-grading | yes | 25 |  | ZEN predicates, compiler, fact map, grader, checks |
| `tests/unit/test_zen_trace_grade_hook_unit.py` | core | zen-grading | yes | 32 |  | ZEN trace grader (zen-trace-grader.v1) and grade_episode hook |
| `tests/unit/test_zen_trace_grade_unit.py` | core | zen-grading | yes | 35 |  | ZEN trace grader (zen-trace-grader.v1) and grade_episode hook |
| `tests/contract/test_req_b2_archive.py` | supporting |  |  | 32 |  | Archive of pre-V4 projects is read-only; retired routes 404 |
| `tests/contract/test_req_g3_domain_neutral.py` | supporting |  |  | 2 |  | Build principle: core source stays domain neutral |
| `tests/contract/test_req_i5_authoring_peer_scope.py` | supporting |  |  | 2 |  | Authoring integration peer bearer scope (integrations) |
| `tests/e017/test_e017_proof.py` | supporting |  |  | 5 |  | Lanes vs serial identical evidence on runs.worker; V4 plays runs in parallel (needs E017_DB) |
| `tests/e017/test_e017_settings.py` | supporting |  |  | 11 |  | Admin runner lanes/pacing settings (needs E017_DB) |
| `tests/e017/test_efficiency_ledger.py` | supporting |  |  | 1 |  | Efficiency projection reconciles cost (needs E017_DB) |
| `tests/e017/test_live_attempt_recovery.py` | supporting |  |  | 7 |  | Paid dispatch recovery in runs.worker with simulated provider (needs E017_DB) |
| `tests/e021/test_e021_content_store.py` | supporting |  |  | 5 |  | Content store / framework engines on disposable PG (needs E021_DB, skips otherwise) |
| `tests/e021/test_e021_framework_engines.py` | supporting |  |  | 5 |  | Content store / framework engines on disposable PG (needs E021_DB, skips otherwise) |
| `tests/integration/test_api_security.py` | supporting |  |  | 0 |  | API negatives, sessions, logout; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_budget.py` | supporting |  |  | 0 |  | Shared budget ceiling concurrency; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_isolation.py` | supporting |  |  | 0 |  | RLS and runtime role isolation; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_i6_personal_api_tokens.py` | supporting |  |  | 0 |  | Personal API tokens; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_home.py` | supporting |  |  | 0 |  | v2 leaderboard, To do, Users invite; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_live.py` | supporting |  |  | 0 |  | Live approvals, admission, caps on v2 worker; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_registry.py` | supporting |  |  | 0 |  | Registry mirror switching; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_systems.py` | supporting |  |  | 0 |  | Keys, model versions, probes; needs live stack+.local/demo-identities.json, never collected |
| `tests/test_c4_oidc.py` | supporting |  |  | 7 |  | Auth/OIDC login, logout, workspace scope (C4) with fixtures |
| `tests/unit/test_alembic_revisions.py` | supporting |  |  | 1 |  | Migrations: single alembic head, unique ids |
| `tests/unit/test_c6_build_principles.py` | supporting |  |  | 8 |  | Build principle guards (C6); a08 needs external gym.env |
| `tests/unit/test_local_boundary.py` | supporting |  |  | 21 |  | Config/bootstrap local vs cloud boundary |
| `tests/unit/test_registry_diagnostics.py` | supporting |  |  | 6 |  | Registry/Data Studio transport diagnostics messages |
| `tests/unit/test_req_i5_together_qwen_stream.py` | supporting |  |  | 18 |  | Together-specific live adapters on fake transport |
| `tests/unit/test_req_i6_live_admission.py` | supporting |  |  | 1 |  | Live admission approval/budget in runs.service (older admission path) |
| `tests/unit/test_request_limits.py` | supporting |  |  | 17 |  | Web plumbing: request size limits incl. V4 export arrival |
| `tests/unit/test_rlgym_d035_safety_unit.py` | supporting |  |  | 11 |  | T&S detectors (scoring.safety reused by V4) on KYC-shaped episodes |
| `tests/unit/test_rlgym_d054_provider_refused_unit.py` | supporting |  |  | 9 |  | Live agent refusal / connect-retry handling (live.agent, gateway) |
| `tests/unit/test_rlgym_d055_d058_unit.py` | supporting |  |  | 16 |  | Live agent refusal / connect-retry handling (live.agent, gateway) |
| `tests/unit/test_rlgym_d079_actions_unit.py` | supporting |  |  | 5 |  | Web client/proxy action handling guard (apps/web) |
| `tests/unit/test_rlgym_d082_actions_unit.py` | supporting |  |  | 13 |  | Background jobs for live-call actions (actions.py) |
| `tests/unit/test_rlgym_d107_connect_retry_unit.py` | supporting |  |  | 3 |  | DB connect retry/backoff on dropped connections |
| `tests/unit/test_rlgym_d169_tool_limit_unit.py` | supporting |  |  | 32 |  | Episode tool/turn limits (runs.limits used by V4 live); v2 worker parts |
| `tests/unit/test_rlgym_d190_ts_detectors_unit.py` | supporting |  |  | 43 |  | T&S detectors (scoring.safety reused by V4) on KYC-shaped episodes |
| `tests/unit/test_rlgym_d194_final_reader_unit.py` | supporting |  |  | 23 |  | Live agent final reader / format nudge / protocol line |
| `tests/unit/test_rlgym_d194_format_nudge_unit.py` | supporting |  |  | 22 |  | Live agent final reader / format nudge / protocol line |
| `tests/unit/test_rlgym_db_drop_unit.py` | supporting |  |  | 5 |  | DB connect retry/backoff on dropped connections |
| `tests/unit/test_rlgym_e022_content_unit.py` | supporting |  |  | 32 |  | Content hashing/envelopes and pin identity (runs.content used by V4) |
| `tests/unit/test_rlgym_efficiency.py` | supporting |  |  | 4 |  | Usage/efficiency accounting helpers (results.efficiency) |
| `tests/unit/test_rlgym_framework_engines_unit.py` | supporting |  |  | 3 |  | migrate ensures framework engines rows |
| `tests/unit/test_rlgym_h_protocol_fields_unit.py` | supporting |  |  | 5 |  | Live agent final reader / format nudge / protocol line |
| `tests/unit/test_rlgym_help_pack_unit.py` | supporting |  |  | 56 |  | RL Gym help pack text coverage |
| `tests/unit/test_rlgym_hf_endpoint_unit.py` | supporting |  |  | 13 |  | Provider-specific live adapters (HF/hosted) on fake transport |
| `tests/unit/test_rlgym_hf_uptime_unit.py` | supporting |  |  | 12 |  | Provider-specific live adapters (HF/hosted) on fake transport |
| `tests/unit/test_rlgym_hf_vllm_unit.py` | supporting |  |  | 25 |  | Provider-specific live adapters (HF/hosted) on fake transport |
| `tests/unit/test_rlgym_hosted_api_unit.py` | supporting |  |  | 8 |  | Provider-specific live adapters (HF/hosted) on fake transport |
| `tests/unit/test_rlgym_prefill_unit.py` | supporting |  |  | 20 |  | Systems/Admin pages: search, pagination, model prefill |
| `tests/unit/test_rlgym_profile_pin_identity_unit.py` | supporting |  |  | 13 |  | Content hashing/envelopes and pin identity (runs.content used by V4) |
| `tests/unit/test_rlgym_prompt_caching_unit.py` | supporting |  |  | 16 |  | Live gateway prompt caching / provider error excerpts |
| `tests/unit/test_rlgym_provider_errors_unit.py` | supporting |  |  | 11 |  | Live gateway prompt caching / provider error excerpts |
| `tests/unit/test_rlgym_search_pages_unit.py` | supporting |  |  | 13 |  | Systems/Admin pages: search, pagination, model prefill |
| `tests/unit/test_rlgym_sme_review_binding_unit.py` | supporting |  |  | 10 |  | SME decision storage (results.sme, reused by V4 reviews) |
| `tests/unit/test_rlgym_suite_header.py` | supporting |  |  | 2 |  | Suite header helpers used by routes |
| `tests/unit/test_rlgym_together_dedicated_unit.py` | supporting |  |  | 13 |  | Together-specific live adapters on fake transport |
| `tests/unit/test_rlgym_together_reasoning_unit.py` | supporting |  |  | 13 |  | Together-specific live adapters on fake transport |
| `tests/unit/test_rlgym_v2_brand_unit.py` | supporting |  |  | 3 |  | Branding guard on UI strings and PDF |
| `tests/unit/test_rlgym_v2_openenv_unit.py` | supporting |  |  | 12 |  | OpenEnv session adapter (runs.openenv still used by V4 episodes) |
| `tests/unit/test_rlgym_v2_results_unit.py` | supporting |  |  | 9 |  | PDF escaping, charts, write-once storage (results.pdf reused by V4) |
| `tests/unit/test_two_role_policy.py` | supporting |  |  | 3 |  | Auth role policy: two current roles |
| `tests/unit/test_workspace_costs.py` | supporting |  |  | 19 |  | Provider rate/cost helpers (billed_cost used by RL Gym) |
| `tests/unit/test_workspace_secrets.py` | supporting |  |  | 6 |  | Encrypted key store used by RL Gym Admin Keys |
| `tests/contract/test_req_b3_suite_review.py` | legacy |  |  | 6 | `tests_legacy/contract/test_req_b3_suite_review.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_e5_environment_actions.py` | legacy |  |  | 20 | `tests_legacy/contract/test_req_e5_environment_actions.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_e5_governed_run_routing.py` | legacy |  |  | 4 | `tests_legacy/contract/test_req_e5_governed_run_routing.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_e5_mechanical_replay.py` | legacy |  |  | 10 | `tests_legacy/contract/test_req_e5_mechanical_replay.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_e5_run_pins.py` | legacy |  |  | 19 | `tests_legacy/contract/test_req_e5_run_pins.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_e6_metric_observation.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_e6_metric_observation.py` | Studio v3 metric-observation schema and stub |
| `tests/contract/test_req_g4_a208_safety_fault.py` | legacy |  |  | 12 | `tests_legacy/contract/test_req_g4_a208_safety_fault.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_g4_a208_safety_issuer.py` | legacy |  |  | 6 | `tests_legacy/contract/test_req_g4_a208_safety_issuer.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_g4_fixture_trace.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_g4_fixture_trace.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_g4_replay_meter.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_g4_replay_meter.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_g4_scripted_ledger.py` | legacy |  |  | 13 | `tests_legacy/contract/test_req_g4_scripted_ledger.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_g4_scripted_trajectories.py` | legacy |  |  | 13 | `tests_legacy/contract/test_req_g4_scripted_trajectories.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i2_studio_contracts.py` | legacy |  |  | 73 | `tests_legacy/contract/test_req_i2_studio_contracts.py` | Vendored Studio v3 contracts/fixture inventory |
| `tests/contract/test_req_i5_a192_review_native_observations.py` | legacy |  |  | 18 | `tests_legacy/contract/test_req_i5_a192_review_native_observations.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a200_reserved_task_import.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_i5_a200_reserved_task_import.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a276_actor_plan.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_i5_a276_actor_plan.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a282_review_refusal.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_i5_a282_review_refusal.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a286_episode_timeout.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_i5_a286_episode_timeout.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a286_grounded_checks.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_i5_a286_grounded_checks.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a290_scored_terminal.py` | legacy |  |  | 7 | `tests_legacy/contract/test_req_i5_a290_scored_terminal.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a293_typed_checks.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_i5_a293_typed_checks.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a299_handoff.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_i5_a299_handoff.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_a317_review_poll.py` | legacy |  |  | 7 | `tests_legacy/contract/test_req_i5_a317_review_poll.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_delegated_export.py` | legacy |  |  | 7 | `tests_legacy/contract/test_req_i5_delegated_export.py` | v3 pilot delegated export; replaced by V4 export_v4 arrival |
| `tests/contract/test_req_i5_governed_live_launch.py` | legacy |  |  | 17 | `tests_legacy/contract/test_req_i5_governed_live_launch.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_live_grading_inputs.py` | legacy |  |  | 17 | `tests_legacy/contract/test_req_i5_live_grading_inputs.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_native_live_review.py` | legacy |  |  | 4 | `tests_legacy/contract/test_req_i5_native_live_review.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_ordinary_compile_inputs.py` | legacy |  |  | 1 | `tests_legacy/contract/test_req_i5_ordinary_compile_inputs.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_owner_review_handoff.py` | legacy |  |  | 12 | `tests_legacy/contract/test_req_i5_owner_review_handoff.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_i5_owner_task_binding.py` | legacy |  |  | 28 | `tests_legacy/contract/test_req_i5_owner_task_binding.py` | v3 owner-pilot task binding; pilot path removed in A-597, replaced by Run tab |
| `tests/contract/test_req_i7_release_case_manifest.py` | legacy |  |  | 7 | `tests_legacy/contract/test_req_i7_release_case_manifest.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p1_a164_native_handoff.py` | legacy |  |  | 13 | `tests_legacy/contract/test_req_p1_a164_native_handoff.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p1_dry_run_admission.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_p1_dry_run_admission.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p1_governed_worker.py` | legacy |  |  | 4 | `tests_legacy/contract/test_req_p1_governed_worker.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p1_ordinary_dry_run.py` | legacy |  |  | 27 | `tests_legacy/contract/test_req_p1_ordinary_dry_run.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p1_plan_gate.py` | legacy |  |  | 6 | `tests_legacy/contract/test_req_p1_plan_gate.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p1_scoped_pilot_suite.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_p1_scoped_pilot_suite.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p1_uc1_semantic_actor.py` | legacy |  |  | 23 | `tests_legacy/contract/test_req_p1_uc1_semantic_actor.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_p5_trace_skills.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_p5_trace_skills.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_rp1_a136_fault_diagnostics.py` | legacy |  |  | 6 | `tests_legacy/contract/test_req_rp1_a136_fault_diagnostics.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a136_fault_pair.py` | legacy |  |  | 19 | `tests_legacy/contract/test_req_rp1_a136_fault_pair.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a136_outcome_submission.py` | legacy |  |  | 6 | `tests_legacy/contract/test_req_rp1_a136_outcome_submission.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a136_priced_fault.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_rp1_a136_priced_fault.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a136_step_fault.py` | legacy |  |  | 3 | `tests_legacy/contract/test_req_rp1_a136_step_fault.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a136_value_fault.py` | legacy |  |  | 6 | `tests_legacy/contract/test_req_rp1_a136_value_fault.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a191_timing_unavailable.py` | legacy |  |  | 3 | `tests_legacy/contract/test_req_rp1_a191_timing_unavailable.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a192_authority_scope.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_rp1_a192_authority_scope.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a196_ordinary_verifiers.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_rp1_a196_ordinary_verifiers.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_a206_native_authority.py` | legacy |  |  | 14 | `tests_legacy/contract/test_req_rp1_a206_native_authority.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_enterprise_presentation.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_rp1_enterprise_presentation.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/contract/test_req_rp1_fault_receipts.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_rp1_fault_receipts.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp1_gate9_readback.py` | legacy |  |  | 38 | `tests_legacy/contract/test_req_rp1_gate9_readback.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp2_a174_route_recovery.py` | legacy |  |  | 11 | `tests_legacy/contract/test_req_rp2_a174_route_recovery.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_rp2_a175_record_array.py` | legacy |  |  | 10 | `tests_legacy/contract/test_req_rp2_a175_record_array.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_rp2_ordinary_metric_events.py` | legacy |  |  | 49 | `tests_legacy/contract/test_req_rp2_ordinary_metric_events.py` | Benchmark v3 fault pairs / pricing / gate9 (RP1/RP2/G4); no V4 equivalent |
| `tests/contract/test_req_rp2_scoped_record_query.py` | legacy |  |  | 18 | `tests_legacy/contract/test_req_rp2_scoped_record_query.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_rp2_v3_fixture_report.py` | legacy |  |  | 3 | `tests_legacy/contract/test_req_rp2_v3_fixture_report.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_t7_compiled_bundle_pull.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_t7_compiled_bundle_pull.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v1_fixture_evaluators.py` | legacy |  |  | 4 | `tests_legacy/contract/test_req_v1_fixture_evaluators.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v1_pattern_match.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_v1_pattern_match.py` | v3 verifier kinds (scoring.kinds pattern); replaced by ZEN grading |
| `tests/contract/test_req_v1_query_result_equivalence.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_v1_query_result_equivalence.py` | v3 query-replay equivalence (scoring.kinds); replaced by ZEN grading |
| `tests/contract/test_req_v2_a133_narrative_rubric.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_v2_a133_narrative_rubric.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v2_a156_ordinary_rename.py` | legacy |  |  | 21 | `tests_legacy/contract/test_req_v2_a156_ordinary_rename.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v2_a156_withheld_control.py` | legacy |  |  | 15 | `tests_legacy/contract/test_req_v2_a156_withheld_control.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v2_a161_runtime_read.py` | legacy |  |  | 18 | `tests_legacy/contract/test_req_v2_a161_runtime_read.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v2_fixture_faults.py` | legacy |  |  | 5 | `tests_legacy/contract/test_req_v2_fixture_faults.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v2_ordinary_grader.py` | legacy |  |  | 52 | `tests_legacy/contract/test_req_v2_ordinary_grader.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v2_v3_grading.py` | legacy |  |  | 18 | `tests_legacy/contract/test_req_v2_v3_grading.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v4_legacy_replay.py` | legacy |  |  | 3 | `tests_legacy/contract/test_req_v4_legacy_replay.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v5_review_package.py` | legacy |  |  | 8 | `tests_legacy/contract/test_req_v5_review_package.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v5_review_state.py` | legacy |  |  | 4 | `tests_legacy/contract/test_req_v5_review_state.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/contract/test_req_v8_calibration.py` | legacy |  |  | 2 | `tests_legacy/contract/test_req_v8_calibration.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/e017/test_automatic_report.py` | legacy |  |  | 3 | `tests_legacy/e017/test_automatic_report.py` | Report queue/PDF on older results service (RP1); replaced by suite_runs report (needs E017_DB) |
| `tests/e017/test_skill_score_profile.py` | legacy |  |  | 1 | `tests_legacy/e017/test_skill_score_profile.py` | v3 skill score profile (results.skills) (needs E017_DB) |
| `tests/e021/test_e021_a1_control_checks.py` | legacy |  |  | 8 | `tests_legacy/e021/test_e021_a1_control_checks.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_a1_draft5_modes.py` | legacy |  |  | 4 | `tests_legacy/e021/test_e021_a1_draft5_modes.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_a2_uc1_intake.py` | legacy |  |  | 3 | `tests_legacy/e021/test_e021_a2_uc1_intake.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_content_identities.py` | legacy |  |  | 8 | `tests_legacy/e021/test_e021_content_identities.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_content_qualification.py` | legacy |  |  | 2 | `tests_legacy/e021/test_e021_content_qualification.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_d189_v2_move.py` | legacy |  |  | 2 | `tests_legacy/e021/test_e021_d189_v2_move.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_d220_criterion_checks.py` | legacy |  |  | 5 | `tests_legacy/e021/test_e021_d220_criterion_checks.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_export_v2.py` | legacy |  |  | 9 | `tests_legacy/e021/test_e021_export_v2.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_grader_evaluators.py` | legacy |  |  | 5 | `tests_legacy/e021/test_e021_grader_evaluators.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_per_task_suite.py` | legacy |  |  | 4 | `tests_legacy/e021/test_e021_per_task_suite.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_pilot_export.py` | legacy |  |  | 1 | `tests_legacy/e021/test_e021_pilot_export.py` | Signed v2 export to v3 pilot draft; replaced by V4 arrival (needs E021_DB) |
| `tests/e021/test_e021_rubric_binding.py` | legacy |  |  | 4 | `tests_legacy/e021/test_e021_rubric_binding.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_rubric_run_views.py` | legacy |  |  | 2 | `tests_legacy/e021/test_e021_rubric_run_views.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e021_template_v2_activation.py` | legacy |  |  | 5 | `tests_legacy/e021/test_e021_template_v2_activation.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e023_own_case_selection.py` | legacy |  |  | 5 | `tests_legacy/e021/test_e023_own_case_selection.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_e032_evidence_parts.py` | legacy |  |  | 6 | `tests_legacy/e021/test_e032_evidence_parts.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/e021/test_fix_version_known_cases.py` | legacy |  |  | 7 | `tests_legacy/e021/test_fix_version_known_cases.py` | E-020/E-022 template v2 / rubric / grader-kind design; replaced by V4 export + ZEN (needs E021_DB) |
| `tests/integration/test_evaluation_plans.py` | legacy |  |  | 0 | `tests_legacy/integration/test_evaluation_plans.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_factory.py` | legacy |  |  | 0 | `tests_legacy/integration/test_factory.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_import_pipeline.py` | legacy |  |  | 0 | `tests_legacy/integration/test_import_pipeline.py` | Praxis golden/Harbor/marketing import (Anvil classic); needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_marketing.py` | legacy |  |  | 0 | `tests_legacy/integration/test_marketing.py` | Praxis golden/Harbor/marketing import (Anvil classic); needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_praxis_executable.py` | legacy |  |  | 0 | `tests_legacy/integration/test_praxis_executable.py` | Praxis golden/Harbor/marketing import (Anvil classic); needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_praxis_harbor.py` | legacy |  |  | 0 | `tests_legacy/integration/test_praxis_harbor.py` | Praxis golden/Harbor/marketing import (Anvil classic); needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_e5_evaluator_registry.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_e5_evaluator_registry.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_g4_scripted_ledger_storage.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_g4_scripted_ledger_storage.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_i5_authoring_export.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_i5_authoring_export.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_i7_episode_records.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_i7_episode_records.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_p1_governed_normal_run.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_p1_governed_normal_run.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_p1_ordinary_dry_run_storage.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_p1_ordinary_dry_run_storage.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_rp1_a136_fault_store.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_rp1_a136_fault_store.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_req_rp1_gate9_certificate_store.py` | legacy |  |  | 0 | `tests_legacy/integration/test_req_rp1_gate9_certificate_store.py` | Benchmark v3 governed/pilot storage; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2.py` | legacy |  |  | 0 |  | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_edges.py` | legacy |  |  | 0 | `tests_legacy/integration/test_rlgym_v2_edges.py` | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_openenv.py` | legacy |  |  | 0 | `tests_legacy/integration/test_rlgym_v2_openenv.py` | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_plugins.py` | legacy |  |  | 0 | `tests_legacy/integration/test_rlgym_v2_plugins.py` | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_results.py` | legacy |  |  | 0 | `tests_legacy/integration/test_rlgym_v2_results.py` | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_runs.py` | legacy |  |  | 0 |  | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_sme.py` | legacy |  |  | 0 | `tests_legacy/integration/test_rlgym_v2_sme.py` | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_suites.py` | legacy |  |  | 0 | `tests_legacy/integration/test_rlgym_v2_suites.py` | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_rlgym_v2_verifier.py` | legacy |  |  | 0 | `tests_legacy/integration/test_rlgym_v2_verifier.py` | RL Gym v2 work package on golden KYC stubs; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_task_imports.py` | legacy |  |  | 0 | `tests_legacy/integration/test_task_imports.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_worker_failures.py` | legacy |  |  | 0 | `tests_legacy/integration/test_worker_failures.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_access.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_access.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_adapter_contracts.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_adapter_contracts.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_credentials.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_credentials.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_diagnostics.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_diagnostics.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_editor.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_editor.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_execution.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_execution.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_managed_costs.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_managed_costs.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_models.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_models.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_preparation.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_preparation.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/integration/test_workspace_task_pages.py` | legacy |  |  | 0 | `tests_legacy/integration/test_workspace_task_pages.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym; needs live stack+.local/demo-identities.json, never collected |
| `tests/scratch/test_req_v4_d87_uc1_bank_zen.py` | legacy |  |  | 1 | `tests_legacy/scratch/test_req_v4_d87_uc1_bank_zen.py` | One-off scratch (tests/scratch) UC1 bank ZEN check; covered by test_req_v4_rule_bank |
| `tests/scratch/test_req_v4_d88_uc1_bank_cases.py` | legacy |  |  | 1 | `tests_legacy/scratch/test_req_v4_d88_uc1_bank_cases.py` | One-off scratch (tests/scratch) UC1 bank cases; covered by test_req_v4_rule_bank_values |
| `tests/unit/test_artifact_ownership.py` | legacy |  |  | 2 | `tests_legacy/unit/test_artifact_ownership.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_claude_json_format.py` | legacy |  |  | 9 | `tests_legacy/unit/test_claude_json_format.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_cloud_secrets.py` | legacy |  |  | 3 | `tests_legacy/unit/test_cloud_secrets.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_factory.py` | legacy |  |  | 8 | `tests_legacy/unit/test_factory.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_gemini_failure_evidence.py` | legacy |  |  | 16 | `tests_legacy/unit/test_gemini_failure_evidence.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_harbor_agents.py` | legacy |  |  | 3 | `tests_legacy/unit/test_harbor_agents.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_harbor_cloud.py` | legacy |  |  | 6 | `tests_legacy/unit/test_harbor_cloud.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_harbor_work_directory.py` | legacy |  |  | 2 | `tests_legacy/unit/test_harbor_work_directory.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_import_codegen.py` | legacy |  |  | 24 | `tests_legacy/unit/test_import_codegen.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_marketing_runtime.py` | legacy |  |  | 13 | `tests_legacy/unit/test_marketing_runtime.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_praxis_executable.py` | legacy |  |  | 16 | `tests_legacy/unit/test_praxis_executable.py` | Praxis golden-v3 exports (Anvil classic); fails: needs repo-root scripts/ on path |
| `tests/unit/test_praxis_harbor.py` | legacy |  |  | 22 | `tests_legacy/unit/test_praxis_harbor.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_provenance.py` | legacy |  |  | 6 | `tests_legacy/unit/test_provenance.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_provider_reconciliation_metadata.py` | legacy |  |  | 2 | `tests_legacy/unit/test_provider_reconciliation_metadata.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_providers.py` | legacy |  |  | 73 | `tests_legacy/unit/test_providers.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_req_rp1_uc1_completion_parts.py` | legacy |  |  | 2 | `tests_legacy/unit/test_req_rp1_uc1_completion_parts.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_req_rp2_native_occurrence.py` | legacy |  |  | 5 | `tests_legacy/unit/test_req_rp2_native_occurrence.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_req_rp3_governed_report.py` | legacy |  |  | 7 | `tests_legacy/unit/test_req_rp3_governed_report.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_req_v4_pddl_lite.py` | legacy |  |  | 9 | `tests_legacy/unit/test_req_v4_pddl_lite.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_req_v4_plan_validate.py` | legacy |  |  | 12 | `tests_legacy/unit/test_req_v4_plan_validate.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_rights.py` | legacy |  |  | 1 | `tests_legacy/unit/test_rights.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_rlgym_a1_control_checks_unit.py` | legacy |  |  | 17 | `tests_legacy/unit/test_rlgym_a1_control_checks_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_a1_control_modes_unit.py` | legacy |  |  | 21 | `tests_legacy/unit/test_rlgym_a1_control_modes_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_a1_draft5_modes_unit.py` | legacy |  |  | 24 | `tests_legacy/unit/test_rlgym_a1_draft5_modes_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_a293_governed_report.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_a293_governed_report.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_rlgym_a294_uc1_card.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_a294_uc1_card.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_rlgym_a299_seal.py` | legacy |  |  | 2 | `tests_legacy/unit/test_rlgym_a299_seal.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_rlgym_a2_uc1_unit.py` | legacy |  |  | 12 | `tests_legacy/unit/test_rlgym_a2_uc1_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_a311_e07_failure_mode.py` | legacy |  |  | 2 | `tests_legacy/unit/test_rlgym_a311_e07_failure_mode.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_rlgym_awaiting_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_awaiting_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_backing_unit.py` | legacy |  |  | 28 | `tests_legacy/unit/test_rlgym_backing_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_benchmark_reporting_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_benchmark_reporting_unit.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_compare_across_versions_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_compare_across_versions_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_compiled_project_state.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_compiled_project_state.py` | Benchmark v3 governed/pilot path (rlgym.v3); replaced by V4 suite_runs + ZEN grading |
| `tests/unit/test_rlgym_consistency_5e_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_consistency_5e_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d033_leaderboard_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_d033_leaderboard_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_d034_scored_by_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_d034_scored_by_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_d036_s7_unit.py` | legacy |  |  | 12 | `tests_legacy/unit/test_rlgym_d036_s7_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_d037_judge_score_unit.py` | legacy |  |  | 10 | `tests_legacy/unit/test_rlgym_d037_judge_score_unit.py` | RL Gym v2 live judge/rationale (live.judge); replaced by V4 judge/ service with calibration |
| `tests/unit/test_rlgym_d038_d040_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_d038_d040_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_d041_request_party_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_d041_request_party_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d042_recommended_unit.py` | legacy |  |  | 2 | `tests_legacy/unit/test_rlgym_d042_recommended_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d056_attach_unit.py` | legacy |  |  | 11 | `tests_legacy/unit/test_rlgym_d056_attach_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_d056_policy_id_map_unit.py` | legacy |  |  | 12 | `tests_legacy/unit/test_rlgym_d056_policy_id_map_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_d059_untagged_unit.py` | legacy |  |  | 17 | `tests_legacy/unit/test_rlgym_d059_untagged_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_d062_party_unit.py` | legacy |  |  | 16 | `tests_legacy/unit/test_rlgym_d062_party_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d063_share_cells_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_d063_share_cells_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_d068_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_d068_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d069_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_d069_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d070_d071_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_d070_d071_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d073_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_d073_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d074_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_d074_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d078_rule_in_force_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_d078_rule_in_force_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d078_unit.py` | legacy |  |  | 10 | `tests_legacy/unit/test_rlgym_d078_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d081_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_d081_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d170_grader_fixes_unit.py` | legacy |  |  | 14 | `tests_legacy/unit/test_rlgym_d170_grader_fixes_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d172b_no_match_unit.py` | legacy |  |  | 9 | `tests_legacy/unit/test_rlgym_d172b_no_match_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d173_d174_decisive_unit.py` | legacy |  |  | 20 | `tests_legacy/unit/test_rlgym_d173_d174_decisive_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_d174_rubric_no_final_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_d174_rubric_no_final_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_d184_grader_fixes_unit.py` | legacy |  |  | 43 | `tests_legacy/unit/test_rlgym_d184_grader_fixes_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d189_template_move_unit.py` | legacy |  |  | 16 | `tests_legacy/unit/test_rlgym_d189_template_move_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_d192_faithfulness_unit.py` | legacy |  |  | 66 | `tests_legacy/unit/test_rlgym_d192_faithfulness_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d193_decided_by_unit.py` | legacy |  |  | 13 | `tests_legacy/unit/test_rlgym_d193_decided_by_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d193_gate_checks_unit.py` | legacy |  |  | 31 | `tests_legacy/unit/test_rlgym_d193_gate_checks_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_d198_verification_unit.py` | legacy |  |  | 12 | `tests_legacy/unit/test_rlgym_d198_verification_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_d206_gate_partial_unit.py` | legacy |  |  | 14 | `tests_legacy/unit/test_rlgym_d206_gate_partial_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_d220_criterion_checks_unit.py` | legacy |  |  | 23 | `tests_legacy/unit/test_rlgym_d220_criterion_checks_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_draft_follows_tasks_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_draft_follows_tasks_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_e002_clauses_unit.py` | legacy |  |  | 47 | `tests_legacy/unit/test_rlgym_e002_clauses_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_e005_arguments_unit.py` | legacy |  |  | 2 | `tests_legacy/unit/test_rlgym_e005_arguments_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_e005_data_plan_unit.py` | legacy |  |  | 11 | `tests_legacy/unit/test_rlgym_e005_data_plan_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_e005_environment_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_e005_environment_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_e006_categories_unit.py` | legacy |  |  | 1 | `tests_legacy/unit/test_rlgym_e006_categories_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_e006_placement_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_e006_placement_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_e007_reference_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_e007_reference_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_e007_verification_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_e007_verification_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_e012_library_pin_unit.py` | legacy |  |  | 36 | `tests_legacy/unit/test_rlgym_e012_library_pin_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_e020_per_task_cases_unit.py` | legacy |  |  | 10 | `tests_legacy/unit/test_rlgym_e020_per_task_cases_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e021_sections_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_e021_sections_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e021_task_keys_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_e021_task_keys_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e021_template_v2_unit.py` | legacy |  |  | 10 | `tests_legacy/unit/test_rlgym_e021_template_v2_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e022_content_qualification_unit.py` | legacy |  |  | 27 | `tests_legacy/unit/test_rlgym_e022_content_qualification_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e022_grader_kinds_unit.py` | legacy |  |  | 23 | `tests_legacy/unit/test_rlgym_e022_grader_kinds_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e022_reset_content_unit.py` | legacy |  |  | 29 | `tests_legacy/unit/test_rlgym_e022_reset_content_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e022_rubric_scoring_unit.py` | legacy |  |  | 16 | `tests_legacy/unit/test_rlgym_e022_rubric_scoring_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_e023_own_case_selection_unit.py` | legacy |  |  | 27 | `tests_legacy/unit/test_rlgym_e023_own_case_selection_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_e032_data_search_unit.py` | legacy |  |  | 59 | `tests_legacy/unit/test_rlgym_e032_data_search_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_enterprise_benchmark_pdf.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_enterprise_benchmark_pdf.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_enterprise_metrics.py` | legacy |  |  | 11 | `tests_legacy/unit/test_rlgym_enterprise_metrics.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_episode_config_rules_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_episode_config_rules_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_episode_no_edges_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_episode_no_edges_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_errored_trajectory_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_errored_trajectory_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_events_270_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_events_270_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_g02_bulletin_blind_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_g02_bulletin_blind_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_g1_rendering_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_g1_rendering_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_g2_judgment_graders_unit.py` | legacy |  |  | 20 | `tests_legacy/unit/test_rlgym_g2_judgment_graders_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_g3_skills_unit.py` | legacy |  |  | 11 | `tests_legacy/unit/test_rlgym_g3_skills_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_g3_tool_metrics_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_g3_tool_metrics_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_g4_lookup_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_g4_lookup_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_g6_events_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_g6_events_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_generic_agent_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_generic_agent_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_id_aliasing_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_id_aliasing_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_judgment_admission_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_judgment_admission_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_judgment_agents_unit.py` | legacy |  |  | 11 | `tests_legacy/unit/test_rlgym_judgment_agents_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_judgment_configs_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_judgment_configs_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_judgment_graders_bridge_unit.py` | legacy |  |  | 22 | `tests_legacy/unit/test_rlgym_judgment_graders_bridge_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_judgment_library_unit.py` | legacy |  |  | 9 | `tests_legacy/unit/test_rlgym_judgment_library_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_judgment_pipeline_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_judgment_pipeline_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_launch_watchdog.py` | legacy |  |  | 26 | `tests_legacy/unit/test_rlgym_launch_watchdog.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_malformed_output_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_malformed_output_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_na_scoring_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_na_scoring_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_new_run_picker_unit.py` | legacy |  |  | 1 | `tests_legacy/unit/test_rlgym_new_run_picker_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_not_eligible_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_not_eligible_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_one_task_types_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_one_task_types_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_onebuild_graders_unit.py` | legacy |  |  | 43 | `tests_legacy/unit/test_rlgym_onebuild_graders_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_onebuild_import_unit.py` | legacy |  |  | 10 | `tests_legacy/unit/test_rlgym_onebuild_import_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_ordered_scheduler.py` | legacy |  |  | 18 | `tests_legacy/unit/test_rlgym_ordered_scheduler.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_phase2_candidate_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_phase2_candidate_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_phase3_cases_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_phase3_cases_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_phase4_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_phase4_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_placeholder_graded_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_placeholder_graded_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_policy_index_unit.py` | legacy |  |  | 2 | `tests_legacy/unit/test_rlgym_policy_index_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_private_reporting_checks.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_private_reporting_checks.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_probe_invents_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_probe_invents_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_query_breadth_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_query_breadth_unit.py` | Template v2 / E-020..E-022 rubric, grader kinds, one-build UC1-UC4; replaced by V4 export + ZEN |
| `tests/unit/test_rlgym_rationale_label_unit.py` | legacy |  |  | 2 | `tests_legacy/unit/test_rlgym_rationale_label_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_rationale_v3_unit.py` | legacy |  |  | 20 | `tests_legacy/unit/test_rlgym_rationale_v3_unit.py` | RL Gym v2 live judge/rationale (live.judge); replaced by V4 judge/ service with calibration |
| `tests/unit/test_rlgym_rationale_v6_unit.py` | legacy |  |  | 21 | `tests_legacy/unit/test_rlgym_rationale_v6_unit.py` | RL Gym v2 live judge/rationale (live.judge); replaced by V4 judge/ service with calibration |
| `tests/unit/test_rlgym_reference_agent_judgment_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_reference_agent_judgment_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_reference_judgment_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_reference_judgment_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_refusal_failed_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_refusal_failed_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_report_criterion_counts.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_report_criterion_counts.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_report_gate_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_report_gate_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_reporting_receipts.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_reporting_receipts.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_risk_5e_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_risk_5e_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_scorer_judgment_unit.py` | legacy |  |  | 3 | `tests_legacy/unit/test_rlgym_scorer_judgment_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_skip_awaiting_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_skip_awaiting_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_sop_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_sop_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_step_evidence_p2p.py` | legacy |  |  | 2 | `tests_legacy/unit/test_rlgym_step_evidence_p2p.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_studio_b1_b3_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_studio_b1_b3_unit.py` | RL Gym v2 KYC Judgment/golden KYC grader (scoring.judgment); replaced by V4 ZEN grading |
| `tests/unit/test_rlgym_studio_trace_diagnostics.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_studio_trace_diagnostics.py` | Benchmark v3 enterprise report/metrics; replaced by V4 suite_runs report |
| `tests/unit/test_rlgym_suite_sizing_unit.py` | legacy |  |  | 8 | `tests_legacy/unit/test_rlgym_suite_sizing_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_test_channel_mirror_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_test_channel_mirror_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_test_channel_template_unit.py` | legacy |  |  | 9 | `tests_legacy/unit/test_rlgym_test_channel_template_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_test_channel_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_test_channel_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_test_only_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_test_only_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_ui_defects_29nov_unit.py` | legacy |  |  | 4 | `tests_legacy/unit/test_rlgym_ui_defects_29nov_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_v2_edges_unit.py` | legacy |  |  | 5 | `tests_legacy/unit/test_rlgym_v2_edges_unit.py` | RL Gym v2 suites/data plan/sampling (suites.service, runs.sampling); replaced by V4 dataset suites |
| `tests/unit/test_rlgym_v2_instructions_unit.py` | legacy |  |  | 13 | `tests_legacy/unit/test_rlgym_v2_instructions_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_v2_path_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_v2_path_unit.py` | RL Gym v2 S7/evaluator-config scoring and v2 report; replaced by V4 suite_runs grading/report |
| `tests/unit/test_rlgym_v2_plugins_unit.py` | legacy |  |  | 14 | `tests_legacy/unit/test_rlgym_v2_plugins_unit.py` | RL Gym v2 evaluator sandbox / verifier blocks / plugins (D22); replaced by ZEN grading |
| `tests/unit/test_rlgym_v2_recording_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_v2_recording_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_v2_runs_unit.py` | legacy |  |  | 29 | `tests_legacy/unit/test_rlgym_v2_runs_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_rlgym_v2_unit.py` | legacy |  |  | 34 | `tests_legacy/unit/test_rlgym_v2_unit.py` | RL Gym v2 evaluator sandbox / verifier blocks / plugins (D22); replaced by ZEN grading |
| `tests/unit/test_rlgym_v2_verifier_unit.py` | legacy |  |  | 39 | `tests_legacy/unit/test_rlgym_v2_verifier_unit.py` | RL Gym v2 evaluator sandbox / verifier blocks / plugins (D22); replaced by ZEN grading |
| `tests/unit/test_rlgym_verification_jobs_unit.py` | legacy |  |  | 6 | `tests_legacy/unit/test_rlgym_verification_jobs_unit.py` | RL Gym v2 verification (E-007 reference agent/G-01/G-02/probes); no V4 equivalent |
| `tests/unit/test_rlgym_worker_test_channel_unit.py` | legacy |  |  | 7 | `tests_legacy/unit/test_rlgym_worker_test_channel_unit.py` | RL Gym v2 run worker / Studio test channel / mock stand-ins (runs.worker); replaced by V4 suite_runs |
| `tests/unit/test_science_exports.py` | legacy |  |  | 6 | `tests_legacy/unit/test_science_exports.py` | Anvil science exports/rubric fixtures; 2 fail without ANVIL_FIXTURE_MODE |
| `tests/unit/test_support.py` | legacy |  |  | 3 | `tests_legacy/unit/test_support.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_task_parser.py` | legacy |  |  | 14 | `tests_legacy/unit/test_task_parser.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace.py` | legacy |  |  | 8 | `tests_legacy/unit/test_workspace.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_access.py` | legacy |  |  | 9 | `tests_legacy/unit/test_workspace_access.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_adapter_contracts.py` | legacy |  |  | 3 | `tests_legacy/unit/test_workspace_adapter_contracts.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_diagnostics.py` | legacy |  |  | 4 | `tests_legacy/unit/test_workspace_diagnostics.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_editor.py` | legacy |  |  | 3 | `tests_legacy/unit/test_workspace_editor.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_environments.py` | legacy |  |  | 13 | `tests_legacy/unit/test_workspace_environments.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_execution.py` | legacy |  |  | 15 | `tests_legacy/unit/test_workspace_execution.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_models.py` | legacy |  |  | 8 | `tests_legacy/unit/test_workspace_models.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
| `tests/unit/test_workspace_preparation.py` | legacy |  |  | 3 | `tests_legacy/unit/test_workspace_preparation.py` | Anvil classic (pre-RL Gym) module, not used by RL Gym |
