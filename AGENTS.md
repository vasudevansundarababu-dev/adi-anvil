# ADI Anvil build instructions

- This is an independent repository. Work only here; do not change Praxis, Enterprise or ADI-Core-Frontier. Preserve unrelated edits.
- Read README.md, BUILD-DECISIONS.json, docs/build/01-OVERNIGHT-BUILD-SPEC.md, docs/build/02-REPOSITORY-STRUCTURE.md and docs/build/03-EXECUTION-RUNBOOK.md before implementing. Read the relevant product/API/Sales Kit specifications before each milestone.
- This handoff is documentation until the user launches CODEX-OVERNIGHT-PROMPT.md. A pending answer does not grant permission. Local coding can use explicit safe defaults; missing paid-call authority blocks live dispatch, not unrelated local work.
- Product: ADI Anvil — Frontier Evaluation & Diagnostics Platform. User-approved Next.js/React/TypeScript/Tailwind, Python FastAPI, LangGraph, PostgreSQL, Neo4j and local Keycloak. Record changed choices instead of silently replacing them.
- PostgreSQL owns CRUD, scores, approvals, audit and durable checkpoints. Neo4j is a rebuildable evidence projection; LangGraph orchestrates runs. No learned TTM/TNG editor, optimizer, Tinker/H100 jobs or Enterprise runtime.
- Build and verify the complete local diagnostic slice, not only an HTML demo or phase 0–1. Use the dependency-ordered milestones; never claim unavailable functionality is implemented.
- Auth, role/project isolation, rights, immutable version binding, hidden-reference isolation and spending gates cannot be weakened to meet a time target. Local identity seeds are distinct identities, not a production role switcher.
- Synthetic fixtures and real executions are separately labeled. Predetermined fixture answers never count as model performance. Do not read expected answers from candidate invocation or train on them.
- Live calls require user-approved exact provider/model/budget, locally supplied secrets, reviewed data rights and the application's existing distinct-Admin activation/run controls. No automatic SDK inference retries after ambiguous dispatch. No auto-approval of live actions by switching seeded accounts.
- For the new build (owner, 12 Dec): draft pull requests into `automation/v3-build` under the owner's name are allowed, with `[skip ci]`; nothing into `main`, no merge. Otherwise: No GitHub creation/push, cloud deployment, real email, Notion update, sibling credentials, global installs, destructive resets or volume deletion. Local Git checkpoints are allowed after launch; do not fabricate a Git identity if absent.
- Use apply_patch for source edits. Lock dependencies independently; no sibling packages or copied node_modules. Never commit secrets, raw logs, private data or local credentials.
- After each milestone run relevant tests, repair regressions, update BUILD-STATUS.md and record evidence. Resume from that file after interruption; do not restart the repository.
- Do not spawn subagents or new user tasks unless explicitly authorized. One writer is the default.
- Stop on completion, a genuine authority/environment blocker with no safe independent work, or the approved work-window end. Leave a candid morning report with passed/failed/blocked/not-run tests, exact commands and remaining work. Never mark a blocked live smoke test as passed.

## Product principles (approved by the owner, 12 Dec 2026)

Read `docs/PRINCIPLES.md` before any design or code change. It holds 24 principles, each with a
one-line test, and it is the same in the Studio, Authoring and RL Gym repositories.

- Check every design, change request, skill and code change against every principle before it is
  shown to the owner or opened as a pull request.
- End each design or pull request description with a short "Principles check": each principle it
  touches, and how it complies.
- If a change conflicts with a principle, stop and say which one. Do not propose or build around
  it, and do not decide it yourself. Only the owner changes the list.

The ones most often at stake in code:
- The template carries no data, and nothing in its compiled form changes when cases are added.
- Studio does not plan and does not solve cases; the model makes its own plan for every case.
- Bank content (SOPs, rules, policies, queues, time zone) belongs to the project, not the template.
- Tools live in the environment; a new tool is a new environment version, never a template change.
- The suite ties project, task, environment, dataset and scoring profile; the RL Gym does not check
  dataset hashes in the template, and nothing about scoring is chosen in the template.
- Nothing is written for one template, project, task or person: no use-case names or constants.
- Automation acts as the person, on the same screens; no service or automation account does a
  person's step.
- Code check-in: until GCP deployment is enabled, no browser checks run on GitHub. Before a push or
  pull request, read the workflows on the target branch; if a browser job would start, mark the
  commit to skip checks or stop and ask.

## Tests (owner, 1 Jan 2027)

- Only K1 and the templates being authored now (K2) are current. Tests for older templates and environments are
  retired to `services/backend/tests_legacy/`: kept, but not run, not counted and not repaired. Do not add tests there
  or fix one there unless the owner asks.
- Each task: run the core suite (`scripts/core-regression.sh`) plus the test files for the area you changed, and
  report both.
- Before a merge batch: the current full suite (`python -m pytest -q tests` in `services/backend`), never
  `tests_legacy`.
- A new test for the current flow goes in `services/backend/tests/`. Add it to
  `services/backend/tests/CORE-REGRESSION.txt` when it covers a flow area the list does not yet cover.
- `TEST-AUDIT.md` lists every test file's class and the known failures on head.
