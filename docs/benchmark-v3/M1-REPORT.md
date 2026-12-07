# M1 report — rlgym (M1-T0 checkpoint)

## 1. Identity

- Target branch `forge-v3-rlgym`, remote base and verified head `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`, local topic `codex/m1-foundation-rlgym`. No milestone PR yet.
- Session 2026-12-06 Central / 2026-12-07 UTC. Brief `M1-foundation-contracts.md` SHA-256 `d31b9b290a6c729ef1316584611a48baa9a630b029d98cbcc0c03ab00787a3c4`.
- Baseline pull-request workflows: `.github/workflows/local-fixture.yml`.

## 2. Requirements

| REQ id | Status | Task | Evidence or test |
|---|---|---|---|
| REQ-B1 | partial | M1-T0 | Target ref verified on GitHub. Draft PR and complete trace pending. |
| REQ-B2 | met | M1-T3 | 53 provider-free archive checks including PostgreSQL migration and stored reports. |
| REQ-B4 | not done | pending | No qualifying test run. |
| REQ-B5 | not done | pending | No qualifying test run. |
| REQ-G3 | met | M1-T7 | Domain check of new core paths and a case/line negative-control test. |
| REQ-T1 | not done | pending | No qualifying test run. |
| REQ-T2 | not done | pending | No qualifying test run. |
| REQ-T3 | not done | pending | No qualifying test run. |
| REQ-P2 | not done | pending | No qualifying test run. |
| REQ-E5 | not done | pending | No qualifying test run. |
| REQ-I1 | not done | pending | No qualifying test run. |
| REQ-I2 | not done | pending | No qualifying test run. |
| REQ-I3 | not done | pending | No qualifying test run. |
| REQ-I4 | not done | pending | No qualifying test run. |
| REQ-O3 | not done | pending | No qualifying test run. |

## 3. What was built, per task

M1-T0 created the requested branch exactly at the freshly fetched main commit. Anvil PR #24 read back as `MERGED` into `main` at `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`. Studio is the future canonical schema and untouched skill-baseline location.

M1-T2 initialized TRACE, QUESTIONS, REMOVED and CORE-PATHS. The trace records
the requirements assigned to this milestone without claiming passing tests.

M1-T3 added the project archive marker, existing API mutation guards, stored
report-tab reads and an Archived choice in the project status filter. Archive
state comes from the project only. The core guard runs after workspace
authorization and before idempotent response lookup. Registry reselection
does not mutate an archived project. Migration 095 was tested locally only.

### Archive mutation inventory

Paths below are relative to `/api/v1/workspaces/{ws}`.

| Scope | Existing methods and paths refused on archived data |
| --- | --- |
| Project | POST `projects/{pid}/exports`, `/grader-drafts`, `/suites`; PUT `projects/{pid}/evaluator-rules/{criterion}`; POST `rule-overrides`, `rule-overrides/{oid}/decision`, `rule-overrides/{oid}/remove`; POST `inbox-items` with a project or suite |
| Suite and imported task | POST `suites/{suite_id}/drafts`; PATCH and DELETE `suite-versions/{sv}`; POST beneath that suite version for `bulletin-blind-run`, `edge-variants`, `edge-variants/{tag}/recipe`, `lookup-run`, `more-data`, `probe-invents-run`, `reference-run`, `save`, `suggestions/{kind}`, `ts/approve`, `ts/generate`, `ts/review`; POST `task-imports/{tid}/reference-confirmation` |
| Run and report | POST `runs`; POST beneath `runs/{run_id}` for `cancel`, `draft-rescore`, `report/jobs`, `report/jobs/{job_id}/cancel`, `report/pdf`, `rescore`, `sme-review-batches`, `verification`; POST `comparisons`, `packages`, and run-scoped `actions` |
| Episode and review | POST `episodes/{episode_id}/inbox-items`; PUT `episodes/{episode_id}/diagnosis`, `episodes/{episode_id}/suspected-cause`; POST `grader-drafts/{draft_id}/propose`, `grader-promotions/{promotion_id}/decide`, `sme-review-batches/{batch_id}/decisions`, `sme-review-items/{item_id}/grader-fix`, `sme-review-items/{item_id}/validation-run` |

The read-only admission check and existing GET routes keep their methods and
paths. Archived report tabs return their stored view and digest. If no report
was saved, the response explicitly marks it unavailable. Archived PDF downloads
continue to verify the stored bytes. Comparison persistence outside archive
enforcement was outside M1 and was not changed.

M1-T7 added the required case-insensitive domain check for CORE-PATHS.
It names violations by file and line. The current scope is the sole new
Gym core source path created during T3.

## 4. Diff against SNAPSHOT-BASE

M1-T1 generated the baseline from the module-level FastAPI app and checked it byte-for-byte
in a second run. No routes were added or removed. Baseline migration range ends at 094.

| File | Count | SHA-256 |
|---|---:|---|
| SNAPSHOT-BASE/routes.json | 318 method/path pairs | af62c636226d193e99d24d96a68e0dc968ae73861dc8fdb1c6bd40a8c7c09f0b |
| SNAPSHOT-BASE/tables.txt | 163 table names | e3a2cfb7953cb5485bc959495db4c4e22d231fed77f8391283f37a492fb093ee |
| SNAPSHOT-BASE/tests.txt | 2762 backend pytest IDs | 80b4f09cfdf557701cdcd8f3c7f145d7076ae4b8685a8197c0201fb98f54148e |

Studio schema source: `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`,
`services/backend/src/anvil/rlgym/enterprise_metrics.py:169`, `Profile.model_json_schema()`.

## 5. Tests run (exact)

Product tests run during T0/T1: **0**. Collection ran with fixture-only configuration,
without app lifespan or network. Collecting all suites together first exited 2 inside
pytest with 11 duplicate module-name collection errors. Separate collection processes
closed all 11. The final artifact comparison exited 0:

```text
$ "$runtime/venv/bin/ruff" check --isolated docs/benchmark-v3/SNAPSHOT-BASE/make_snapshot.py
All checks passed!
$ "$runtime/venv/bin/python" -BI docs/benchmark-v3/SNAPSHOT-BASE/make_snapshot.py --output "$runtime/recheck"
/Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/rlgym/services/backend/src/anvil/auth.py:7: AuthlibDeprecationWarning: authlib.jose module is deprecated, please use joserfc instead.
It will be compatible before version 2.0.0.
  from authlib.jose import JsonWebToken
318 HTTP method/path pairs
163 SQL table names
2762 pytest test IDs collected, zero executed
$ diff -u docs/benchmark-v3/SNAPSHOT-BASE/routes.json "$runtime/recheck/routes.json"
$ diff -u docs/benchmark-v3/SNAPSHOT-BASE/tables.txt "$runtime/recheck/tables.txt"
$ diff -u docs/benchmark-v3/SNAPSHOT-BASE/tests.txt "$runtime/recheck/tests.txt"
```

Read-only T0 branch commands exited 0.

T2 file and whitespace verification exited 0 (no product test invoked):

```text
$ for file in TRACE.md QUESTIONS.md REMOVED.md CORE-PATHS.txt; do test -f "docs/benchmark-v3/$file" || exit; done
$ git diff --cached --check
```

T3 commands and exact output appear in [the T3 test receipt](M1-T3-TESTS.md).
The T7 combined selection is in [the T7 test receipt](M1-T7-TESTS.md).

```text
$ git fetch origin
From https://github.com/vasudevansundarababu-dev/adi-anvil
 * [new branch]      dependabot/docker_compose/infra/local/neo4j-5.26.34-community -> origin/dependabot/docker_compose/infra/local/neo4j-5.26.34-community
   8ddbf54..dab62c9  main       -> origin/main
$ git branch forge-v3-rlgym "$(git rev-parse origin/main)"
$ git push --set-upstream origin refs/heads/forge-v3-rlgym:refs/heads/forge-v3-rlgym
 * [new branch]      forge-v3-rlgym -> forge-v3-rlgym
branch 'forge-v3-rlgym' set up to track 'origin/forge-v3-rlgym'.
$ git ls-remote --heads origin refs/heads/forge-v3-rlgym
dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7	refs/heads/forge-v3-rlgym
$ gh api repos/vasudevansundarababu-dev/adi-anvil/compare/7de05353f3b9029a7d775f994315fd28c6333950...main --jq .status
ahead
```

## 6. Removed

None.

## 7. Not done, stubs, deviations

M1-T1 to M1-T8 and the unattended skill snapshot remain pending the assumptions review. No live product calls, deployment, paid runs, or merge. Existing tracked `.env.example` is a filename-only observation; gate G1 item 8 is unresolved.

## 8. Questions

Q-1 through Q-7 are in shared comms and summarized in `M1-ASSUMPTIONS.md`.

## 9. Gate checklist

Target branch and source ancestry verified. Snapshot, contracts, fixtures, archive, route parity, core lint, requirement tests, and literal tracked-name gate remain pending.
