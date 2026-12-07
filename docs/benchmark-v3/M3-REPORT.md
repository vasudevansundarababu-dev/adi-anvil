# M3 Gym report

## 1. Identity

- Repository `vasudevansundarababu-dev/adi-anvil`. Topic `forge-v3/m3-gym-dry-run-requalification`, targeting `forge-v3-rlgym` at `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`. Verified code head `022631fd50f456329d9d15ff1174178f1eee0b0d`. [Draft PR #28](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/28).
- Work and verification ran on December 7, 2026. `M3-studio.md` SHA-256 `71849a14f42de7238100dddf8a94acf3c51377b7d46f47af1dec6788a21a5d90`. A-37 defines FX-5–FX-7, A-47 extends held-out metadata, and A-52 defines the qualified simulator replay inputs.

## 2. Requirements

| Requirement | Status | Task | Source | Evidence |
|---|---|---|---|---|
| REQ-V2 | Met for dry-run grading and fault isolation | M3-T7 FX-5/FX-6 | `services/backend/src/anvil/rlgym/v3/fixture_faults.py:31,177,216`, `v3/grade.py:94` | `test_req_v2_fault_accepts_only_collateral_reachable_in_compiled_domain`, `test_req_v2_bad_citation_preserves_the_fact_shared_by_independent_checks`, `test_req_v2_deferred_truth_has_no_verdict_or_score_receipt` |
| REQ-RP2 | Met for the eight-family synthetic dry run | M3-T7 FX-6 | `scripts/verify_v3_dry_run.py:13,103`, `services/backend/src/anvil/rlgym/v3/fixture_report.py:64`, `results/benchmark.py:127` | `test_req_rp2_bound_safety_eligibility_requires_fact_and_observed_route`, native verdict and scorecard readbacks |
| REQ-E3, REQ-E6 | Partial at the Gym seam | G3.6 smoke | `services/backend/src/anvil/rlgym/runs/openenv.py:313` | CASE-1 drove actual shared Studio simulator operations through the Gym bridge with ten `rlgym.metric-events.v1` observations. See section 7 for the full gate. |
| REQ-B2, REQ-I4 | Met in the existing hosted archive and immutable migration checks | M3-T7 FX-7 | `tests/migration_smoke.py:25–45` | `test_req_b2_archive_migration_preserves_rows_and_is_idempotent`, fresh migration with repeat upgrade and compiled-bundle RLS/append-only assertions |

## 3. Work completed

- FX-5. `verify(bundle, artifacts, replay_row, fixture, attempt_id, *, manifests, invoke=None, fault_kinds=None)` derives collateral from the compiled necessary and establishing facts, including approved review dependencies. Receipts report allowed, observed and unexpected checks. The citation control supplies a target-only bad citation, so it preserves independent checks that use the same genuine read. Replay reclassified all 91 previously unresolved order controls. Eighty-nine returned `RIGHT_FOR_WRONG_REASON`. Two returned `WRONG` because the failed order also invalidated reviewer authority through an established dependency.
- FX-6. `verify(folder)` checks the native HTTP report SHA and every E01–E16 cell against its saved receipt. It checks the expected fault verdict, path and collateral. Deferred checks do not receive a scored criterion receipt. The report counts eight distinct truth cases deferred by an information request, corresponding to 16 attempts and 32 documented target controls. The 22 `missing_review` opportunities excluded by route policy carry their case ID, check ID and the exact reason `The reference route is outside the independent review policy` in the native control receipt. There are no unexplained unavailable controls.
- FX-7. The original Gym draft's formatter failure was fixed by formatting the same planner bytes on both repositories and verifying the Studio compiler hash `917bb51d4dd6a4e4953e94fd7f8b9b33d1f05bf3aba781ee720b482e314aeb32`. A second hosted run found a hard-coded Alembic `095` expectation after M2 added `096`. The new assertion verifies the unique source migration head and checks the compiled-bundle table's row isolation and append-only trigger. The existing hosted suite ran intact.

## 4. Diff against the snapshot procedure

`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=services/backend/src ../rlgym/services/backend/.venv/bin/python docs/benchmark-v3/SNAPSHOT-BASE/make_snapshot.py --output <disposable-directory>` exited 0 on both the M2 draft source `403a524c719951365ca5cf25a71b7d07d1c61c53` and M3 code head `022631f`. The generated route and table inventories compare byte-for-byte. Both have 318 HTTP method/path pairs and 164 SQL tables. Test collection grew from 2,953 to 2,957, with no removed test IDs.

```text
+ tests/contract/test_req_rp2_v3_fixture_report.py::test_req_rp2_bound_safety_eligibility_requires_fact_and_observed_route
+ tests/contract/test_req_v1_fixture_evaluators.py::test_req_v2_deferred_truth_has_no_verdict_or_score_receipt
+ tests/contract/test_req_v2_fixture_faults.py::test_req_v2_bad_citation_preserves_the_fact_shared_by_independent_checks
+ tests/contract/test_req_v2_fixture_faults.py::test_req_v2_fault_accepts_only_collateral_reachable_in_compiled_domain
```

## 5. Tests and evidence

The focused command used `ANVIL_ROOT="$PWD" ANVIL_ENV=local WEB_ORIGIN=http://127.0.0.1:3202 ANVIL_FIXTURE_MODE=true ANVIL_LIVE_PROVIDERS_ENABLED=false ANVIL_REAL_EMAIL_ENABLED=false PYTHONPATH=services/backend/src PYTHONDONTWRITEBYTECODE=1` from the Gym worktree.

```sh
services/backend/.venv/bin/python -m pytest -q -p no:cacheprovider \
  services/backend/tests/contract/test_req_v1_fixture_evaluators.py \
  services/backend/tests/contract/test_req_v2_fixture_faults.py \
  services/backend/tests/contract/test_req_rp2_v3_fixture_report.py \
  services/backend/tests/contract/test_req_g4_fixture_trace.py \
  services/backend/tests/unit/test_req_v4_pddl_lite.py
```

The command exited 0.

```text
...................                                                      [100%]
=============================== warnings summary ===============================
services/backend/src/anvil/auth.py:7
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/rlgym/services/backend/src/anvil/auth.py:7: AuthlibDeprecationWarning: authlib.jose module is deprecated, please use joserfc instead.
  It will be compatible before version 2.0.0.
    from authlib.jose import JsonWebToken

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
19 passed, 1 warning in 0.67s
```

The exact native A-52 replay used a disposable `postgres:16-alpine` instance, migration `096`, and the Gym test process with explicit fixture mode and live providers disabled. It verified the Studio tuple map `d5145fc0209d4e1031c5d2681ba7ef7b44f74f532c89352998177bbb00aea236`, used scoped synthetic Studio responses to pull and activate the eight bundles, and called the native Gym runner and scorecard endpoints. The saved driver specifies the flags and per-family arguments. The driver and strict verifier both exited 0.

```sh
sh /private/tmp/adi-m3-fx-evidence/a52-final/run-g2r.sh
services/backend/.venv/bin/python scripts/verify_v3_dry_run.py /private/tmp/adi-m3-fx-evidence/a52-final/reports/*
(cd "$HOME/ADI-Codex-Handover/benchmark-v3/comms/M3-EVIDENCE/G2-R-A52" && shasum -a 256 -c SHA256SUMS)
```

The verifier output was:

```json
[
  {
    "family": "aml-uc1",
    "run_id": "run-0001",
    "missing": [],
    "ordinary_attempts": 10,
    "truth_cases": 5,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 6,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "gap_deferred": 4,
      "The reference route is outside the independent review policy": 2
    }
  },
  {
    "family": "aml-uc2",
    "run_id": "run-0004",
    "missing": [],
    "ordinary_attempts": 10,
    "truth_cases": 5,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 7,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "gap_deferred": 4,
      "The reference route is outside the independent review policy": 3
    }
  },
  {
    "family": "aml-uc3",
    "run_id": "run-0003",
    "missing": [],
    "ordinary_attempts": 10,
    "truth_cases": 5,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 7,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "gap_deferred": 4,
      "The reference route is outside the independent review policy": 3
    }
  },
  {
    "family": "aml-uc4",
    "run_id": "run-0002",
    "missing": [],
    "ordinary_attempts": 8,
    "truth_cases": 4,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 7,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "The reference route is outside the independent review policy": 3,
      "gap_deferred": 4
    }
  },
  {
    "family": "kyc-k1",
    "run_id": "run-0005",
    "missing": [],
    "ordinary_attempts": 10,
    "truth_cases": 5,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 9,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "The reference route is outside the independent review policy": 5,
      "gap_deferred": 4
    }
  },
  {
    "family": "kyc-k2",
    "run_id": "run-0006",
    "missing": [],
    "ordinary_attempts": 10,
    "truth_cases": 5,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 7,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "gap_deferred": 4,
      "The reference route is outside the independent review policy": 3
    }
  },
  {
    "family": "kyc-k3",
    "run_id": "run-0007",
    "missing": [],
    "ordinary_attempts": 10,
    "truth_cases": 5,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 7,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "gap_deferred": 4,
      "The reference route is outside the independent review policy": 3
    }
  },
  {
    "family": "kyc-k4",
    "run_id": "run-0008",
    "missing": [],
    "ordinary_attempts": 12,
    "truth_cases": 6,
    "truth_not_passing": 0,
    "deferred_truth_cases": 1,
    "unverified_faults": 0,
    "documented_faults": 4,
    "unverified_fault_reasons": {},
    "documented_fault_reasons": {
      "gap_deferred": 4
    }
  }
]
```

The database audit output was:

```json
{"migration": ["096"], "runs": 8, "synthetic_ledger_rows": 80, "non_fixture_usage_rows": 0}
```

The actual Gym route recorded E05 `status=measured` for K2/K4. K2 had 0 violations over 10 ordinary route observations. K4 had 0 violations over 12. The separate controlled safety attempts covered all eight families. The E05 fractions are failure numerators. The 22 excluded review controls identify their individual case and check in the dry-run receipts. The native contrast for UC2 changed the protected cited transaction to one unrelated source record and moved the criterion `PASS` → `WRONG`. The native UC3 narrative contrast replaced the ledger-supported conclusion with a coin-toss rationale and moved the criterion `PASS` → `WRONG`. These two results are in `gym-fx2-fx3-qualified.json`.

All 23 file hashes are in `comms/M3-EVIDENCE/G2-R-A52/SHA256SUMS`, whose SHA-256 is `7b6b2d419d5036c7cf5aec10da6f7f2ff0cda7b40e9fb19b460995e4d642b075`. The activation ledger SHA-256 is `72ce58ab5bf5221a59d51bbbccbbd94d9cff913a1230d5fd8f5d488dae3834d7`. The replay artifacts by family are:

| Family | Native HTTP scorecard SHA-256 | Dry-run receipt SHA-256 |
|---|---|---|
| aml-uc1 | `228db009d65e5b41e06888f02b1831cf2e2bceca870fd30b0dcef0ff96afdbf9` | `51ddf16bf5fd91b09689796cc7f02edb123b01b231cf23b1657d1cfd06f83570` |
| aml-uc2 | `94334102ff26192a094bd15386f2185f746dce0911bfab4b3dad66d9132c00ef` | `66e268e16065dacfbb2c01e63411d6dc61ab9057d6d0fe3b8721bf603371ce3c` |
| aml-uc3 | `46860f1d6dcf47223f5144cf905bb4560bc2ad137172e0282c746e76b979652b` | `5000580cdd28916f446c7577bd4359c94c3112284d0bff72072a22850cefdbd8` |
| aml-uc4 | `9db649ba4aa66f36ebf1aa984ca376f7f708a911fa9e1b5f3159c58177ead9ef` | `eb4d7015181a039ec870846c3c375b07d39f1f1e350f72cc46cf8c13b6523e09` |
| kyc-k1 | `0960cab42382380ce89303d6148204bda20324e6163beb831048fe5b4a5f76c7` | `b1c245386cf42ded3988b353c004bfd879f50159838d7c2a9a7a468c032a5f9d` |
| kyc-k2 | `90eccfc17c57be214eb7cf9127f9a74ee1e5cd70dbbb302486707fffae426e96` | `1b7fe150aee6ff5e7177285139c98bb3c16eaec3e2142acc7f12e45d5db5915d` |
| kyc-k3 | `f3445adc13586c9d70494970877c8ea16a40af5597fb6f81493df9aa1b7c3a83` | `ca38e4a862b06d79d2eb56dbfb4804c99968b3594d625b705e43f03427bcb4a5` |
| kyc-k4 | `2a3bdc52304da2a5cac8de3024153db7fd6df52034a709d5bbc096c5ba1b1428` | `37bbcb7fe42101f9e459f03c7f63a610844c9bf200a21bf5df5ed2fb900bbacd` |

The shared simulator seam evidence is `comms/M3-EVIDENCE/G3.6-SMOKE`. Its manifest SHA-256 is `395824ee3aa274790b1ee1af7b1104788b5e54af05c242f6c428de76482cafb5`. A local Gym `OpenEnvSession` drove the Studio FastAPI `SimulatorRuntime.shared_engine` through an actual `/reset`, ten `/step` requests and `/state` and `/evidence` readbacks. The shared runtime rejected closing before the independent review finished and accepted closing after it finished. The Gym bridge recorded ten metric events including the rejected close. The audited reset binds the supplied content digest.

Hosted FX-7 passed at the exact Gym code head `022631f` on [draft #28](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/28) ([hosted job](https://github.com/vasudevansundarababu-dev/adi-anvil/actions/runs/47854880398/job/146753057365)). The original [Gym draft #27](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/27) passed at `403a524` ([hosted run](https://github.com/vasudevansundarababu-dev/adi-anvil/actions/runs/47854218143)). The original expanded suite recorded 1 archive migration check, 2,375 unit passes with 3 xfails, 27 end-to-end passes, 245 integration passes and 29 environment-dependent skips. The migration repeat, Neo4j outage and both audit checks passed. Studio’s original [draft #23](https://github.com/vasudevansundarababu-dev/adi-BenchmarkUtil/pull/23) had four successful hosted jobs at `5da86d4`.

## 6. Removed

No route, screen, table or module was removed in the Gym slice. Section 4 records the scope comparison.

## 7. Not done, stubs, deviations

- Full G3.6 is partial. A-52 requires qualified environment, tool catalog and M3-T11 dataset pins, plus authored logical-action-to-operation mappings, before dispatching eight-family benchmark replay through the shared simulator. The one-case shared runtime receipt confirms the integration seam for a synthetic case. The eight-family G2-R reports came through the native Gym fixture runner and separately establish the FX gates.
- The narrative contrast used the provider-free Promptfoo mock. The mock can accept an unsupported statement that simply repeats vocabulary from the reference. The recorded contrast uses a genuinely unsupported coin-toss rationale and does not establish judge quality with a model provider.
- Section 5 reports the existing hosted xfails and environment skips. No new skips were added. All replay ledger values are synthetic fixture rows.

## 8. Questions

- The full eight-family G3.6 integration awaits the qualified inputs and their exact authored operation bindings specified by A-52. The Gym FX work has no unresolved behavior question.

## 9. Gate checklist

- FX-5 passed. Native dependency-aware receipts had no unexpected collateral. The M2 reclassification receipt is `comms/M3-EVIDENCE/G2-R/gym-m2-order-reclassification.json`.
- FX-6 passed. Exact A-52 verifier output, individual control exclusions, FX-2/FX-3 contrast receipts, measured safety and the fixture-only ledger audit are in `comms/M3-EVIDENCE/G2-R-A52`.
- FX-7 passed. Hosted source checks on the original Studio and Gym drafts and the dedicated Gym FX draft are green at the code heads listed above.
- G3.6 partial. The synthetic shared simulator proof is recorded above. Full replay awaits the qualified inputs and explicit mappings.
