# M2 RL Gym verification

Topic `automation/m2-report-dry-run-rlgym` starts at M1 `90e3af1ba2fc4bed5d95f73b0d80a6be6a3e0fd9`. This report is in progress. The eight-fixture G2 acceptance requires the E01–E16 scorecard, 13-skill profile, and isolated faults.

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
