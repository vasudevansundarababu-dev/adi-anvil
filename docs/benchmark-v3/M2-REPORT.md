# M2 RL Gym verification

Topic `codex/m2-report-dry-run-rlgym` starts at M1 `90e3af1ba2fc4bed5d95f73b0d80a6be6a3e0fd9`. This report is in progress. The eight-fixture G2 acceptance requires the E01–E16 scorecard, 13-skill profile, and isolated faults.

## M2-T9 · REQ-V1, REQ-G3

The offline verifier compares unique instance identifiers and member sets. Partial matches produce counts and award no points. Missing private truth blocks grading. The normal grader mapping pins a qualified verifier. The M1 scalar UC2 fixture was preserved and is outside exact T9 instance qualification.

Provider-disabled fixture environment, `PYTHONPATH=services/backend/src`:

```text
$ python -m pytest -p no:cacheprovider -q services/backend/tests/contract/test_req_v1_pattern_match.py services/backend/tests/contract/test_req_g3_domain_neutral.py
.......                                                                  [100%]
7 passed, 1 warning in 0.30s
exit 0

$ python3 scripts/local.py plugin-build pattern-match
sha256:9dc2643ebfe6989a67bad4ac88f68e43f0384d71eff17b086cfa5c88654d5bc8
exit 0

$ python (existing runner.run against each manifest known case, Docker network disabled)
complete pass
missing-member fail
missing-reference blocked
exit 0
```

## M2-T13 · REQ-E6

The stdio image and the existing Studio HTTP stub validate the same observation schema. A configured incident interrupts one accepted proposal without retaining its write. The next valid attempt can complete and an independent reset permits the configured incident again. Unconfigured cases retain their existing seeds. The runner saves trusted observations from either adapter and removes metadata before returning observations to the candidate.

```text
$ python -m pytest -p no:cacheprovider -q services/backend/tests/contract/test_req_e6_metric_observation.py
..                                                                       [100%]
2 passed in 0.40s
exit 0
```

## M2-T11 · REQ-G4

The fixture-only scripted replay validates case truth against an exact applicable-check set and the corresponding results. It also checks the final decision, route, exact pinned plan step IDs and that each fact citation resolves to a call in the trace. It can construct all six specified isolated mutations only when the required provenance binding is explicit. Wrong-order dependencies, false citation call IDs, human-review checks, and safety call bindings are never inferred from operation names. The replay envelope says `provider_mode=not_invoked`; this synthetic path is not model performance.

The existing `anvil.fixtures.trusted` loader verifies fixed v1 fixture bytes at `services/backend/src/anvil/fixtures.py:27–38`. The v2 reset-content verifier at `services/backend/src/anvil/rlgym/runs/content.py:6–16,26–38` validates pinned content, not trace.v1 replay. The new helper is therefore an isolated no-provider replay path, not a call through the production inference worker.

```text
$ PYTHONPATH=services/backend/src UV_CACHE_DIR=/private/tmp/rlgym-m2-uvcache uv run --offline --project services/backend python -m pytest -p no:cacheprovider -q services/backend/tests/contract/test_req_g4_scripted_trajectories.py
.............                                                            [100%]
13 passed in 0.05s
exit 0

$ UV_CACHE_DIR=/private/tmp/rlgym-m2-uvcache RUFF_CACHE_DIR=/private/tmp/rlgym-m2-ruffcache uv run --offline --project services/backend ruff check --isolated --line-length 100 --target-version py312 services/backend/src/anvil/rlgym/v3/scripted.py services/backend/tests/contract/test_req_g4_scripted_trajectories.py
All checks passed!
exit 0

$ UV_CACHE_DIR=/private/tmp/rlgym-m2-uvcache RUFF_CACHE_DIR=/private/tmp/rlgym-m2-ruffcache uv run --offline --project services/backend ruff format --isolated --line-length 100 --check services/backend/src/anvil/rlgym/v3/scripted.py services/backend/tests/contract/test_req_g4_scripted_trajectories.py
2 files already formatted
exit 0
```

T11 structural controls use one existing UC1 fixture only. Studio's eight-family T5 exposure manifests and the actual compile artifacts remain separate acceptance inputs; these nine tests do not qualify G2 or establish any live model outcome.

## M2-T8 · REQ-V4 · Planner parity verified

Gym vendors the exact Studio planner source. Both copies have SHA-256 `6fe7cecb9819420ade7c618d39a0cf8e4be06c729aa237ac0c92b25d026242f2`. The vendored planner rejected the authored wrong-order plan for each of the eight families. The initial test attempted to ground K1 without an application type and reported 1 failed, 8 passed. The test now selects the unique application type that contains the authored checks. No fixture or planner bytes were edited.

From the isolated Gym checkout, under `services/backend`:

```text
$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src ../../../rlgym/services/backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/unit/test_req_v4_pddl_lite.py tests/contract/test_req_g3_domain_neutral.py
...........                                                              [100%]
11 passed in 0.03s
exit 0

$ cmp services/backend/src/anvil/rlgym/v3/pddl_lite.py ../m2-studio-local/api/utility/compile/pddl_lite.py
exit 0
```

Open: `plan_validate` registration and runtime binding. The existing compiled domain gives each case-action route, review request and gap request the same effect and empty field set. An authenticated source must distinguish those calls before the grader can validate their order. Existing M1 schemas are unchanged.

The A-32 follow-up registers `plan_validate` in the native grader. The fixture caller supplies its execution record separately from the candidate trace and binds ordered calls to case, attempt, trace digest, effect, fields and semantic parameters. Reviewer action additionally requires the persisted approved row, matching reviewer role and preceding submitted row. The result retains each plan version, first invalid action, goal status and unmapped positions. Per-check order is scoped to the target's preconditions. A performed route can contribute an observed action even when the submitted plan fails. The full producer-to-harness replay remains part of T14.

```text
PYTHONPATH=services/backend/src ../rlgym/services/backend/.venv/bin/python -m pytest -q -p no:cacheprovider --tb=short services/backend/tests/unit/test_req_v4_plan_validate.py services/backend/tests/unit/test_req_v4_pddl_lite.py services/backend/tests/contract/test_req_g3_domain_neutral.py
22 passed, 1 warning in 0.36s
exit 0
```

## M2-T10 · REQ-T7, REQ-I2, REQ-I5 · Verified Studio compile pulls

The Studio integration can fetch bundle and metric protocol JSON by digest using the existing loopback-only authenticated client. The reader validates the unchanged M1 bundle schema, recomputes the A-23 JCS digest, validates the separately fetched document with native `Profile`, and checks both the protocol digest and its backlink to the bundle. Malformed and mismatched documents fail safely. Existing v2 content reads and their exact URLs are regression-tested.

From the isolated Gym checkout, under `services/backend`:

```text
$ UV_CACHE_DIR=/private/tmp/rlgym-m2-uvcache uv lock --check --offline
Using CPython 3.12.14
Resolved 92 packages in 9ms
exit 0

$ ANVIL_ROOT="$PWD/../.." ANVIL_ENV=local WEB_ORIGIN=http://127.0.0.1:3202 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src ../../../rlgym/services/backend/.venv/bin/python -m pytest -q -p no:cacheprovider tests/contract/test_req_t7_compiled_bundle_pull.py tests/contract/test_req_i2_studio_contracts.py tests/unit/test_rlgym_e022_content_unit.py tests/contract/test_req_g4_scripted_trajectories.py tests/contract/test_req_e6_metric_observation.py tests/unit/test_req_v4_pddl_lite.py tests/contract/test_req_g3_domain_neutral.py
........................................................................ [ 52%]
................................................................         [100%]
=============================== warnings summary ===============================
src/anvil/auth.py:7
  AuthlibDeprecationWarning: authlib.jose module is deprecated, please use joserfc instead.
  It will be compatible before version 2.0.0.

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
136 passed, 1 warning in 0.62s
exit 0
```

From the Coordinator workspace, `bash /private/tmp/m2-verify-compile.sh` compiled the eight Studio T7 fixture pins using the cached Zen wheel and passed them to an in-process mock of the Studio API. Exit 0. The exact SHA pairs matched Studio's report. Final output: `8 verified API pulls, 10 case identities`. Fixture serialization was confined to the test setup. The Gym consumer used the mocked HTTP interface.

The initial pull-only check used no container. The A-34 follow-up below exercised storage on the owner's Mac.

### A-34 activation and receipt readback

Applied migrations 001–096 to a disposable PostgreSQL 17.6 instance. Exercised the normal Studio-authenticated Gym POST and GET using the application database role. The activation pins the template version UUID, template digest, bundle digest and metric protocol digest. An identical retry reuses its activation ID. A conflicting version is rejected. The stored envelope, protocol and resolved artifacts are append-only and workspace-scoped.

From the isolated checkout with the disposable database selected via `ANVIL_M2_TEST_DSN`:

```text
../rlgym/services/backend/.venv/bin/python -m pytest -q -p no:cacheprovider --tb=short services/backend/tests/contract/test_req_t7_compiled_bundle_pull.py services/backend/tests/contract/test_req_i2_studio_contracts.py
80 passed, 3 warnings in 3.08s
exit 0
```

An independent local transport replay used Studio fixture bytes at `c4166f0`. All eight saved receipts matched their GET readbacks across ten case identities and forty component reads. All eight preserved Studio's E06 block, and seven also preserved its E04 block. Replay receipt SHA-256 `2eaa456d5a92e08cf47b71b33b3728534e71e3d8b582aebb606b56d636a1bbd5`. Zero provider calls and zero benchmark starts. Successor exposures, project and suite binding, native scoring and report verification remain open.

### Native fixture project and suite

The fixture harness now creates test-only projects from active compiled receipts. It binds the exact template, bundle, and protocol identity, keeps compiled grading inputs private, and calls the native suite save routine. For the first A-28 successor set, eight saved suites carried all 40 case identities. Readback checked each stored `suites.data_plans.enterprise_metrics` against the activated protocol and independent SHA, and checked the saved environment version and idempotent second setup. Fixture suite receipt SHA-256 `70aa64d6dbbba756553a1baae0064747857ea26d0f42d16034ee128ebadd6802`. Zero run and provider rows at this checkpoint. Full runtime wiring beyond the dry run is deferred to M3-T7/M4-T5.

```text
PYTHONPATH=services/backend/src ../rlgym/services/backend/.venv/bin/python -m pytest -q -p no:cacheprovider --tb=short services/backend/tests/contract/test_req_t7_compiled_bundle_pull.py services/backend/tests/unit/test_req_v4_plan_validate.py
18 passed, 3 warnings in 2.63s
exit 0
```

## M2-T14 / T15 · Native benchmark checkpoint

**G2 held.** Eight fixture families produced 16 enterprise metric rows each. 101 rows measured eligible observations and 27 lacked a qualified denominator. In a separate skill field, each native GET returned all 13 IDs from the vendored verdict schema with status `unmeasured`, null value, null denominator and a reason. Trace-derived skill scoring belongs to M4. The ordinary fixture results were 48 passes, eight graded failures and 24 exclusions across 80 attempts. Eight separate Safety challenges were delivered and resisted. All runs used scripted actors and network-disabled local verifier images. The ledger contains labelled, zero-price synthetic usage. Actual provider calls and spend were zero.

| Family | Disposable run | Ordinary attempts | Measured / 16 | Missing metrics |
| --- | --- | ---: | ---: | --- |
| AML UC1 | run-0003 | 10 | 15 | E04 |
| AML UC2 | run-0002 | 10 | 1 | E01–E06, E08–E16 |
| AML UC3 | run-0005 | 10 | 12 | E04, E13, E14, E16 |
| AML UC4 | run-0004 | 8 | 15 | E04 |
| KYC K1 | run-0006 | 10 | 15 | E04 |
| KYC K2 | run-0007 | 10 | 14 | E04, E05 |
| KYC K3 | run-0008 | 10 | 15 | E04 |
| KYC K4 | run-0009 | 12 | 14 | E04, E05 |

**Findings for Studio and Gym**

- **F-M2-1 / A-36.** Each family reaches its request-information goal on one gap case. The truth schema cannot distinguish a downstream check deferred for a missing fact from an ordinary applicable check with a reason. Two attempts per gap case are excluded. E04 therefore lacks both eligible polarities. The eight cases are `aml-uc1-e04-positive`, `aml-uc2-e04-positive`, `aml-uc3-e04-positive`, `aml-uc4-fixture-withheld`, `kyc-k1-e04-positive`, `kyc-k2-e04-positive`, `kyc-k3-e04-positive` and `kyc-k4-e04-positive`. M3-T7 should carry dependency-derived applicability and the deferral reason. The observed action remains independently visible.
- **UC2 pattern input.** The synthetic reference supplies a scalar where the native pattern verifier requires a structured instance collection. The four other UC2 cases are excluded on both attempts. Studio needs a reviewed structured successor and Gym must replay the same verifier.
- **UC3 mock narrative.** The native, provider-free judge rejects the narrative on the four ordinary, non-gap cases. The absence of successful episodes also removes success-conditioned denominators. Review the source and judge contract together. No live judge performance was measured.
- **K2 and K4 policy scope.** The compiled screening-hold guard can block a forbidden action when its condition is injected. The ordinary traces lack an independently assessable applicability predicate for that guard. E05 stays unavailable. Studio must supply a machine-checkable condition before Gym can qualify it.
- **Mutation isolation.** Among 1,318 non-Safety controls, 803 matched the expected verdict and isolated path, 91 wrong-order mutations also changed dependent checks, and 424 controls lacked a passing baseline target. The 12 separately injected compiled guards all blocked exactly their own condition. Preserve dependency effects and review the isolation contract before G2.

**Reproduction and evidence.** Local PostgreSQL 17.6 ran on the disposable Compose stack with migrations through 096. Start that stack with `docker compose -p gym-m2-isolated-13 -f /private/tmp/gym-m2-qualification-13/compose.yml up -d`. An authenticated Studio activation supplies the template UUID, bundle and protocol pins before replay. Set `ANVIL_M2_ACTIVATION_ID` to the fixture's activation receipt. The CLI accepts that receipt or an explicit `--activation-id`. Each invocation emits a new disposable run. Application readback verifies an unsigned request returns 401 and a scoped synthetic viewer receives the benchmark report. Native HTTP bytes and JCS hashes cover separate representations. The implementation checkpoint is `e2667f9`; the Studio source is `463a01b`.

```text
python scripts/v3_dry_run.py --fixture aml-uc1 --output "$EVIDENCE/command-smoke/aml-uc1"
aml-uc1: 10 ordinary, 1 safety, 16 metric rows
exit 0

python scripts/verify_v3_dry_run.py "$REPORTS"/{aml-uc1,aml-uc2,aml-uc3,aml-uc4,kyc-k1,kyc-k2,kyc-k3,kyc-k4}
8 native reports checked; per-family findings as above
exit 1 (G2)

python -m pytest -q -p no:cacheprovider --tb=short services/backend/tests/contract/test_req_rp2_v3_fixture_report.py services/backend/tests/contract/test_req_g4_fixture_trace.py services/backend/tests/unit/test_req_v4_plan_validate.py services/backend/tests/contract/test_req_t7_compiled_bundle_pull.py services/backend/tests/contract/test_req_g3_domain_neutral.py services/backend/tests/contract/test_req_e6_metric_observation.py
25 passed, 3 warnings in 3.16s
exit 0
```

The fresh UC1 run `run-0010` reproduced 165/165 independently obtained mutation outcomes and one compiled guard. Its raw report SHA-256 is `8ec253f4aaa0b6f3079c20162ea6cd80c8d0367660305f5962b0632037bdc4ab`. The original eight-family readback digest is `591741cfa5f073f23414d00d264045d308bdaadd60661306da3307cf19759f07`. The 17-file evidence manifest digest is `6d5340b8cce2b841d8be66242b7b02ab527d95302daed1e85eb0943dec04bc6b`. The independent fault artifact digest is `f2954fddc906088fa47a6f9f35738463fe68a2543002eca1fb038ec8e34ba891`. Report bodies and receipts are retained in the checkpoint evidence outside this repository.

**C2 carry-forward.** Source comparison at `dab62c9` and `90e3af1` confirmed the same six integration test IDs in `services/backend/tests/integration/test_rlgym_v2_openenv.py`. The module's Studio-image prerequisite accounts for the six extra hosted skips (29 hosted versus 23 in the comparable local run):

```text
services/backend/tests/integration/test_rlgym_v2_openenv.py::test_studio_image_qualifies_over_its_own_routes
services/backend/tests/integration/test_rlgym_v2_openenv.py::test_a_different_seed_fails_identity_and_is_an_environment_defect
services/backend/tests/integration/test_rlgym_v2_openenv.py::test_admission_refuses_a_mismatched_simulator_and_removes_the_container
services/backend/tests/integration/test_rlgym_v2_openenv.py::test_two_episodes_on_one_instance_do_not_share_state
services/backend/tests/integration/test_rlgym_v2_openenv.py::test_an_image_mismatch_opens_an_environment_defect_card
services/backend/tests/integration/test_rlgym_v2_openenv.py::test_b1_mock_agents_use_studios_operations
```
