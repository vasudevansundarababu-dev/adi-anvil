# UC1 E11 citation-opportunity gate

The owner approved a bounded local build and provider-free tests through Authoring coordination. Serving remains at `f58f9d9` until a separate deployment decision. Evaluator registration, task resubmission, export and pilot admission are held.

## Contract

Authoring uses its existing protocol case shape and binds `checks.E11: [{"criterion":"CF3","block":"CF3:evidence"}]` on the approved applicable case. No Authoring or Studio schema change is needed. Gym freezes an internal `e11_citation_opportunity` policy with schema `rlgym.e11-citation-opportunity.v1` and exact case identities when the bound official grader matches the approved known-ID predicate. Runs frozen before the policy and other E11 predicates retain their existing measurement semantics.

The receipt assessment requires the same Studio attempt/reset, the sealed tool count and final transcript line, and the model-facing provenance. A live trace uses complete recorded tool turns. A controlled mock uses the actual reply projection sent to the fixture policy. A subject counts if its delivery was recorded and its ID resolves to the pinned case subject. The receipt records only whether E11 can assess the official outcome. CF3's official verdict, points and critical status stay the same.

| Same-attempt evidence | Contribution |
| --- | --- |
| Complete, assessed known citation | 1/1 |
| Complete, assessed unknown citation with an established opportunity | 0/1 |
| Complete trace with no opportunity or an empty citation list | 0/0, unexercised |
| Missing, truncated, stale, conflicting, or otherwise incomplete provenance | 0/0, missing/incomplete |

## Verification and release gate

The provider-free scorecard regression covers approval scope and task revision, normal manifest freeze, official CF3 pass/fail, direct subject, rendered live observation, controlled mock alias handling, missing tool turns, stale reset, a cut reply, a raw ID absent from the shown reply, no opportunity, empty citations, absent receipt metadata, measured zero, and historical report compatibility. Production-shaped receipt writes are intercepted in the focused test. The E-021 integration suite uses a fresh disposable PostgreSQL instance through the current migrations.

- `ANVIL_LIVE_PROVIDERS_ENABLED=false services/backend/.venv/bin/python -m pytest -q --tb=short services/backend/tests/unit` passed 2,303 tests with three expected failures.
- `E021_DB=1 ANVIL_LIVE_PROVIDERS_ENABLED=false services/backend/.venv/bin/python -m pytest -q --tb=short services/backend/tests/e021` passed 90 tests on disposable PostgreSQL 17.6 through migration 094.
- Ruff on the changed Python files and `git diff --check` passed.

Before the pilot, qualify the exact approved Authoring binding against the released UC1 panel, verify its report denominators in the no-spend replay, and get separate authorization to deploy and start. E09's Studio S7 validator mismatch remains independent of this change.
