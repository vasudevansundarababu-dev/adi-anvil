# M1 report — rlgym (M1-T0 checkpoint)

## 1. Identity

- Target branch `forge-v3-rlgym`, remote base and verified head `dab62c9fc8c8baa2b4fdb457c0184358e2c4b2a7`, local topic `codex/m1-foundation-rlgym`. No milestone PR yet.
- Session 2026-12-06 Central / 2026-12-07 UTC. Brief `M1-foundation-contracts.md` SHA-256 `d31b9b290a6c729ef1316584611a48baa9a630b029d98cbcc0c03ab00787a3c4`.
- Baseline pull-request workflows: `.github/workflows/local-fixture.yml`.

## 2. Requirements

| REQ id | Status | Task | Evidence or test |
|---|---|---|---|
| REQ-B1 | partial | M1-T0 | Target ref verified on GitHub. Draft PR and complete trace pending. |
| REQ-B2 | not done | pending | No qualifying test run. |
| REQ-B4 | not done | pending | No qualifying test run. |
| REQ-B5 | not done | pending | No qualifying test run. |
| REQ-G3 | not done | pending | No qualifying test run. |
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

## 4. Diff against SNAPSHOT-BASE

M1-T1 has not started. No product source changes.

## 5. Tests run (exact)

Product tests run: **0**. Read-only baseline and branch commands exited 0.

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
