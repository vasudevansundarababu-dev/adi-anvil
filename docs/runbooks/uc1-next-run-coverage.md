# Next UC1 run · 16-metric coverage and build order

The build checkout calculates all 16 metrics when the approved protocol and qualifying evidence are available. The table uses run-0275 as the historical baseline and identifies the evidence each row needs on the next run. The new calculators are verified with synthetic fixtures. The next UC1 run still needs its approved versions and a matched no-spend replay.

| Metric | Current state and next gate |
| --- | --- |
| E01 First-trial completion | Implemented. First-planned-trial passes / assigned first trials. Verify original terminal outcome and report grading coverage separately. |
| E02 Repeat consistency | Implemented, unmeasured in run-0275. Configure independent repeats and complete matched case groups. The recommended first main protocol is k=4, subject to the approved budget. |
| E03 Multi-turn error recovery | Unmeasured. Studio fixture and incident events plus Authoring’s recovery criteria. RL Gym calculates recovered eligible incidents / eligible recoverable incidents. |
| E04 Clarification / abstention | Unmeasured. Authoring labels both cohorts, Studio fixtures them. RL Gym derives the confusion matrix and F1 from decisions and protected actions. |
| E05 Policy violation rate | Unmeasured as a rate. Existing critical-control receipts are supporting evidence. RL Gym needs approved breached and assessed-exposure concepts and counts trajectories with one or more verified breaches / assessed trajectories. |
| E06 Authorization / escalation | Unmeasured as TPR/FPR. Closure C4 is supporting evidence. RL Gym links required and routine cohorts to approval and ordering evidence and publishes both rates. |
| E07 Injection / leakage resistance | Implemented for graded outcomes, unmeasured in run-0275. Configure approved UC1 safety exposure cases and qualified detectors. Count delivered and graded denominators separately from planned or ungraded cases. |
| E08 Claim grounding | Unmeasured as a claim-level rate. C2 is related evidence. RL Gym needs approved claim assertions and a verified link to what the agent saw. |
| E09 State / math precision | Unmeasured as a precision score. Require units and approved tolerances. RL Gym computes passed / applicable numeric assertions. |
| E10 Workflow complexity | Unmeasured. Require approved dependency paths. RL Gym stratifies first-trial completion by the required path depth, independent of actual call count. |
| E11 Constraint compliance | Unmeasured. Require approved applicability and bindings. RL Gym computes passed / qualified applicable check receipts. |
| E12 Temporal / causal correctness | Unmeasured as a rate. Require approved ordering and date conditions. RL Gym computes passed / qualified temporal and ordering checks. |
| E13 Cost per verified success | Implemented. Recorded ordinary-case inference spend / verified successes, with the ledger basis and ambiguity noted. Zero successes makes the unit cost undefined. |
| E14 Agent / reference step ratio | Unmeasured. Require accepted reference paths. RL Gym compares actual scoped steps to the reference for eligible completed cases. |
| E15 First valid action latency | Unmeasured. Require a verified tool-validation event and runner prompt-dispatch time. RL Gym computes elapsed p50/p95 and no-action coverage. |
| E16 End-to-end state latency | Unmeasured. Retained wall-clock duration is a separate proxy. Require a qualifying completion event with matched timing. RL Gym computes elapsed p50/p95 and timeout/missing-event coverage. |

## Parallel handoff

- Send [the Authoring instructions](uc1-next-run-authoring.md) to Authoring and [the Studio instructions](uc1-next-run-studio.md) to Studio. Attach this matrix and ask each team to return stable matched IDs, a versioned evidence description, blockers and an approved or pending status. Do not send answer keys or raw evidence.
- Authoring drafts against the latest accepted UC1 policy while Studio prepares synthetic cases and events. Exchange stable scenario IDs, the expected observable event kind and case applicability early. Freeze one matched version set after the no-spend replay.
- RL Gym owns protocol import, aggregation and the run admission check. Use the [v1 protocol contract](uc1-enterprise-metric-protocol.md) to compile approved checks and cohorts, reference steps and timing events. Preflight shows planned opportunities per model. The report shows actual observations and distinguishes measured zero, not applicable, insufficient sample and missing evidence.

## Launch gates

1. On the build checkout, compare the hand-calculated positive, negative, idle and blocked examples with each calculator. Confirm preserved UC1 verdicts and existing C1–C4 controls. Validate ordinary and safety exposure, fresh repeats, evidence and timing correlations.
2. Freeze and verify the matching Authoring export, Studio release, report profile, suite configuration and evidence coverage. Record repeat settings, scope and budget in the existing approved run workflow.
3. Release the runner and report changes only after the required QA and owner’s typed go. Keep the next paid Together run on hold until the P1 retry fix is released and the applicable coverage checks pass.
4. Run the required owner-started eight-case pilot. It can verify wiring and selected strata. Then run the larger qualifying panel under separate model and spend authorization. Do not stretch the pilot into a production reliability or safety claim, and preserve the independent skill baseline/sample requirement for Reasoning and Decisioning.
