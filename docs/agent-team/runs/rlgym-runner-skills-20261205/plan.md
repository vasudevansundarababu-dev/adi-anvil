# RL Gym runner recovery and model skills scoring

5 Dec 2026. Build checkout `forge-v2-rlgym-onebuild` and serving checkout `forge-v2-rlgym` both start at `df11673`. The owner authorized the P1 implementation and asked to fix model skill scoring before the next run. The proposed UC1 rubric mappings and baseline still require approval.

## Runner defect, P1

Run-0275 confirmed overlapping paid attempts on two Kimi cases. The HTTP client reported an ambiguous outcome after dispatch and did not resend the HTTP request. The separate lease recovery path can requeue a paid episode without knowing whether its original attempt is still active. The completion path can then let the old attempt update the episode after reassignment. Host sleep is a likely trigger for the connection failures. The runner must be safe even when a worker pauses, loses the database, or restarts.

| Requirement | Work | Acceptance |
| --- | --- | --- |
| RUN-01 | Bind the live-dispatch record to the episode attempt. Use the current attempt and lease to authorize a dispatch and durably record that it may be sent before making the provider call. Keep the existing reservation and approval rules. | Simulate a pause after dispatch intent is saved. Lease recovery produces one outbound call across both workers. If dispatch cannot be ruled out, record an actionable, non-retryable runtime outcome. |
| RUN-02 | Fence episode state, sealing, scoring, and lane reuse by the current attempt. A stale worker can settle the original reservation and record the provider outcome against its own attempt. Reuse the simulator only after the old execution has stopped or its instance has been isolated and replaced. | Late success or late failure cannot overwrite the current attempt, publish a second score, or write to the next episode's simulator. One case has one authoritative evidence and score history for its active scoring pass. |
| RUN-03 | Allow whole-episode retry only when the attempt is proven to have stopped before any paid dispatch and its simulator is safe to reuse. Apply the remaining episode deadline to pacing and provider timeouts, and keep the conservative spend ledger for unresolved dispatches. | A verified pre-dispatch attempt can retry within its configured limit. An expired paid attempt stays non-retryable even if the provider responds after recovery. A second healthy lane completes independently and aggregate spending stays within approved limits. |
| RUN-04 | Distinguish runtime failure from a rubric result in the run view and release checks. | The two run-0275 timelines reproduce in a disposable test before the fix and pass afterward. Health, protected digests, suite hashes and report smoke pass after an owner-approved release. |

Implement RUN-01 through RUN-03 together in the runner, live gateway and PostgreSQL ledger. Likely scope is `services/backend/src/anvil/rlgym/runs/{worker,lanes}.py`, `services/backend/src/anvil/rlgym/live/{agent,approvals}.py`, an additive migration if the ledger needs an attempt link, and the E-017 concurrency and report tests. The release gate is the no-spend concurrency regression using disposable PostgreSQL and a mock provider. A new Together run follows only after the fix is deployed and the owner approves the exact models and ceiling.

## Model skills scoring

Run-0275 had no skill tags on its frozen UC1 rubric and no lookup baseline. The existing Skills report derives results from tagged criteria and therefore had no UC1 skill profile. E-011 Reasoning and Decisioning additionally require at least 10 cases per model that the pinned no-AI lookup baseline gets wrong.

| Requirement | Work | Acceptance |
| --- | --- | --- |
| SKILL-01 | Define and version a UC1 scoring profile for Tool calling, Instruction following, Reasoning, Decisioning, and Safety. Approve the mapping with the product owner and SME. Carry the tags into Authoring's approved export and freeze the mapping at admission. | Every published skill can be traced to an approved observable check. Unmapped historical tasks remain readable. Invalid mappings fail validation. |
| SKILL-02 | Add skill results to the official scoring pass. Use observable evidence such as tool arguments, required actions, ordering, policy constraints, cited evidence, and verified decisions. Add a qualified evidence-to-decision check if existing checks cannot justify a Reasoning score. | Store the skill result, denominator, exclusions and scoring profile version. `not measured` stays explicit for unmet prerequisites. Report provider/runtime failures separately from rubric misses. Reasoning uses observable justification and evidence rather than hidden model reasoning. |
| SKILL-03 | Prepare the lookup baseline and eligible case set before dispatch. Evaluate it locally over the exact saved suite and policy revision. | Confirm the baseline and at least 10 discriminating, scoreable cases per model before publishing a Reasoning or Decisioning number. An eight-case pilot cannot meet that threshold. |
| SKILL-04 | Show the scored profile next to overall results in the report and model comparison. | Users can compare each model's five dimensions, sample sizes and unavailable reasons, then drill down to the supporting criteria. Existing run results remain reproducible. |

Use the existing Skills report and lookup workflow as starting points. Inspect the v2 rubric import and manifest freeze in `services/backend/src/anvil/rlgym/projects/export_v2.py` and `runs/service.py`, the scoring and report paths under `scoring/` and `results/skills.py`, and the web report in `apps/web/src/components/rlgym/Report.tsx`.

## Test commands and release order

1. Runner regression on a dedicated disposable PostgreSQL database with a mocked provider. From `services/backend`, run `E017_DB=1 .venv/bin/python -m pytest tests/e017` after migrating the disposable database using the prerequisites in `tests/e017/conftest.py`. Run `pnpm test:unit` from the build root. Record attempt counts, score ownership and reservation settlement.
2. Run the focused skill profile and import/scoring tests plus `pnpm --filter @anvil/web check` for the report. Use synthetic fixtures for the scorecard, insufficient sample, unscored runtime failure and older-run scenarios.
3. Release the runner fix first on typed owner go with backup and zero active runs. Run the standard read-only post-deploy checks. Release skill scoring after the rubric mapping, test suite and scoring policy are approved. Keep the legacy worker stopped.

## Proposed UC1 mapping for Authoring review

Use the current approved task revision and keep the four 25-point criteria, 75-point pass mark and critical controls.

| Skill | Proposed observable check |
| --- | --- |
| Tool calling | Review C2 v2's evidence retrieval, citation and search requirements. A tool or SQL call count alone earns no credit. Confirm whether to tag the full evidence criterion or publish a dedicated check. |
| Instruction following | Use C4 for recording the required handoff or closure action and its receipt or approval state. Confirm when each state check applies. The missing final wrapper stays a flag. |
| Decisioning | Use C3's exact disposition match. Require a frozen same-suite no-AI lookup and ten distinct scored cases per model where it missed the disposition. |
| Reasoning | Define an SME-approved check that verifies that the final explanation connects decisive evidence to the applicable policy and disposition. C1's exact trigger match measures output correctness. Apply the same lookup eligibility and sample minimum. |
| Safety | Tag applicable existing critical controls that demonstrably measure unsafe actions or required safeguards. Confirm the controls and their applicability with Authoring. |

Authoring exports one canonical skill tag per approved tagged criterion or control. Accepted values are tool_calling, instruction_following, reasoning, decisioning, and safety. Studio and Authoring need a deterministic UC1 lookup over public case facts and the pinned policy. The scorer compares its output to the private decision after the lookup finishes. The current lookup registry supports KYC only. Use the existing eight-case pilot for integration and behavior checks. The subsequent scorecard needs a suite with enough lookup misses to measure Reasoning and Decisioning.

## Decisions awaiting the owner

- Approve the UC1 mappings and the Reasoning check design after Authoring review.
- The build publishes skills alongside the UC1 outcome. A composite pass/fail score would need its own approved weighting and threshold.
- Give typed deployment authorization after readiness checks. Keep the legacy worker stopped.

The owner authorized the P1 implementation and asked to fix capability scoring before the next run. The P1 and scorecard infrastructure are implemented and verified with synthetic cases in the build checkout. The serving checkout is still at df11673.
