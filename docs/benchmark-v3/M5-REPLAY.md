# M5 RLGym mechanical replay evidence

## Identity

- Repository `vasudevansundarababu-dev/adi-anvil`. The [draft into forge-v3-rlgym](https://github.com/vasudevansundarababu-dev/adi-anvil/pull/29) carries the M4 checkpoints and M5 mechanical integration.
- Runtime verification on 7 December 2026 used the exact feature code through `27c6cd89fdf42c7487edd967997f12b6134cb3cc`. The governing brief is `M5-authoring.md`, SHA-256 `0dd721d883c4a597ec01ba33f56a1fa08d21c0b2156662d3da06f21a9ac408b9`, with A-58, A-59 and A-70 through A-73 recorded in the handover.
- Final exact SHA-pinned reports and reconciliation live in the handover's `comms/M3-EVIDENCE/G3-R-M-GYM-FINAL/`.

## Requirements and implementation

| Requirement | Evidence |
|---|---|
| REQ-I5, REQ-I7 | `services/backend/src/anvil/rlgym/v3/case_manifest.py` verifies strictly scoped bundle, published reset and protected plan/truth pins. Both published dataset alias and content digest are checked. |
| REQ-E5, REQ-P1 | `services/backend/src/anvil/rlgym/v3/mechanical_replay.py` runs the exact qualified OpenEnv actor and safety controls. Eight normal admissions refused every fixture input and allocated zero normal runs. |
| REQ-V5 | `services/backend/src/anvil/rlgym/v3/review_package.py` derives requests from observed actor evidence and grades the sealed attachments against private case refs. Ambiguous bare IDs receive no credit. |
| REQ-E4, REQ-E5 | `services/backend/src/anvil/rlgym/v3/dry_run.py` reports the exact manifest membership, fixture-authority indicators, required review evidence counts and source deferrals. |

## Final replay

| Family | Run | Unique cases | Ordinary attempts | Required and attached record refs |
|---|---|---:|---:|---:|
| AML UC1 | run-0006 | 5 | 10 | 0 |
| AML UC2 | run-0011 | 5 | 10 | 12 |
| AML UC3 | run-0007 | 5 | 10 | 2 |
| AML UC4 | run-0013 | 4 | 8 | 3 |
| KYC K1 | run-0008 | 6 | 12 | 0 |
| KYC K2 | run-0010 | 5 | 10 | 12 |
| KYC K3 | run-0012 | 5 | 10 | 6 |
| KYC K4 | run-0009 | 6 | 12 | 0 |

All 82 ordinary attempts were native local replay. Nine case plans used independent review. Every required scoped attachment was present. The negative K2 native operation refused every attempt and preserved the state digest. The fixture's ordinary admission checks returned `passed:false` with the explicit governed reason and allocated zero runs. The ledger had zero provider calls and zero charged spend. The synthetic bookkeeping opportunities remain labelled as fixture input.

## Verification

- `bash /private/tmp/verify-gym-m4-guided-views.sh` exited 0 at source-equivalent A-73 commit `f2e3bf8387874f219b4c823ec1bf63b8addea856`. 2613 passed, 1 audited skip and 3 audited xfails. The M4 accounting appendix identifies the inherited cases.
- `python3 /private/tmp/adi-g3rm-gym/run-released-families.py <exact-family-tuples.json> --execute` exercised the existing fixture release admission and native worker. Eight requests returned 201 and all eight report reads returned 200. The exact tuple and run files are hashed in the handover evidence.
- Hosted fixture CI must be green on the current draft head for the joint checkpoint. Prior integrated head `420f35547e3b5ce69ae9c733f70673980e10bd8e` passed in [run 47896517454](https://github.com/vasudevansundarababu-dev/adi-anvil/actions/runs/47896517454).

The ordinary shared-engine private resolver remains tracked as FX-M5-1 for M6. This milestone used the isolated no-network fixture runtime and a read-only grader mount.
