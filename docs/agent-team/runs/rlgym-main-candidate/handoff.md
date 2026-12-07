# RL Gym local check-in candidate

## Gate 1 · baseline

The read-only `git ls-remote --symref origin HEAD` check returned
`refs/heads/codex/anvil-modern-workspace` at
`8ddbf5493aed03bdc18eb6aa64f61a10e85c927f`. This matches the local tracking
ref. The proposed starting point for `main` is that exact default tip.

The default tip is the merge base and is 0 commits ahead and 332 behind the
current Gym release. A fast-forward would therefore import all 332 commits.
The tree comparison adds 547 files and modifies 18. The default has no
`anvil/rlgym` backend or Gym UI component subtree and ends at SQL migration
038. The release includes Gym migrations 039 through 094 and uses API,
frontend, local runtime, fixture and plugin integration. A direct copy of
the Scheduler and report changes to the default tip would lack those
dependencies.

## Gate 2 · source and scope

The complete deployed source is locally inspectable at
`7de05353f3b9029a7d775f994315fd28c6333950`, tree
`e429cabea7da8670a99cfbe23a0edf87e801d48c`. The reviewed increment starts
at `36894811afa040f4733af95f5df650f95f7fd529` and contains three direct
commits: `0783b6e` (Scheduler), `b55c41a` (skills and trajectories), and
`7de0535` (authenticated reporting attachments). That increment touches
33 paths and introduces no migration. The isolated candidate retains the
whole reviewed source and adds the watchdog check-in and this handoff.

The onebuild comparison found two identical tracked product files
(`Episode.tsx` and `benchmark_pdf.py`) and three identical untracked
reporting modules (`step5_evidence.py`, `step_evidence.py`, and
`step_evidence_import.py`). `BenchmarkReport.tsx`, `benchmark.py`, and
`reporting_receipts.py` differ because the release includes the trusted
attachment path and production scope guards. The working rubric-run test,
older notes, untracked experiments, generated reports and receipts stay
in onebuild. No backup files were copied into the candidate.

The tracked watchdog policy covers the operator/workspace, suite and
frozen manifest, exact case order, model and live approval, limits,
Safety assignments, episode count, one launch, and API process/lock
ownership. Its inputs come from an operator-owned trusted read snapshot.
The role split and admission flow remain application-owned. The source
does not embed a real plan, credentials, database connector, output,
or process restart procedure. The serving watchdog and its process control
were operationally verified during the earlier run. This check-in qualifies
only the extracted policy and does not switch the serving watchdog.

## Gate 3 · provider-free verification

- Focused pytest passed 55 tests for the watchdog, ordered Scheduler,
  benchmark reporting, private receipt loading and Step 3 P2P evidence.
  The initial collection stopped because the isolated checkout lacked
  `ANVIL_ENV`; rerunning with explicit local test settings passed.
  Ruff and Git whitespace checks passed.
- The fresh disposable PostgreSQL Scheduler check passed authenticated
  suite-detail and case-set readbacks in native and signed order. Each
  mode checked 32 ordinary and four Safety queue positions over two
  lanes and two repeats. Two requeues preserved the original episode
  and planned attempt. Provider calls and ledger rows both stayed zero.
- The separate fresh PostgreSQL reporting check attached four verifier
  receipts and three step rows, retained the official CF2 failure, and
  returned unavailable for missing evidence. Both cross-workspace
  attempts returned HTTP 403. PDF SHA-256
  `4ec1938e455cdf701f372383e7456a649de7e7faf43ffc9f0762741f7a529798`
  and zero ledger delta were verified. The PDF remains temporary.
- The repository scanner flagged three credential-shaped synthetic
  values in unchanged upstream tests. Their test expressions and
  identity with the deployed tree were verified without recording the
  strings here. The scan is a current-tree check. A complete audit of
  historical Git objects remains part of any expanded main review.

Reproduce the fixture checks with `scripts/verify-uc1-scheduler-queue.sh`
and `scripts/verify-uc1-reporting-attachment.sh`, using the locked backend
Python and the existing pinned Studio prerequisite or a temporary PDF
destination respectively. The unit test files are
`test_rlgym_launch_watchdog.py`, `test_rlgym_ordered_scheduler.py`,
`test_rlgym_benchmark_reporting_unit.py`, `test_rlgym_reporting_receipts.py`
and `test_rlgym_step_evidence_p2p.py`. Neither live dispatch nor a new
browser or frontend build was exercised.

## Owner decision for integration

Keep the isolated candidate available for source review. Before moving
`main` past the verified default tip, review the 329 older commits and
their cross-cutting Gym v2 dependencies, or authorize an independently
qualified reduced port. The three-commit increment assumes the complete
Gym v2 baseline. The deployed commit is the release target for inspection.
No remote, existing branch, deployment or benchmark was changed.
