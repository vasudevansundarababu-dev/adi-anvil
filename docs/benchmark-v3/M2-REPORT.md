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
