# Send to Studio · UC1 next-run data and environment

Please prepare a versioned UC1 environment/data release for full metric coverage. Start from the UC1 environment used by the last pilot, uc1-us-a2@4, or the owner-approved successor. Report the chosen release and all differences. Keep scenario inputs ordinary and synthetic. Authoring owns private answer keys and approved expected outcomes.

Use the [v1 metric protocol contract](uc1-enterprise-metric-protocol.md) for the Studio action response fields RL Gym accepts. Return a dry run confirming the exact `metric_observation` fields on both successful and rejected calls.

## Build these cohorts and qualify the evidence

| Metric | Studio work | Qualification proof |
| --- | --- | --- |
| E01–E02 Outcome and repeats | Freeze case IDs, starting state and reset contract. Fresh reset and context per planned trial, with controlled time and no carry-over state. Record ordinary cases and synthetic scenario variants separately. | Run repeated resets of the same case. Starting-state hashes or stable fields match, and the preceding attempt’s state does not carry over. |
| E03 Recovery | Create a deterministic, harmless recoverable tool failure in a synthetic case and a control without the fault. Identify the incident and make recovery possible inside the same rollout. | Trace shows the fault, the later correction or escalation, and the resulting state. |
| E04, E06 Clarification and escalation | Provide paired answerable/underspecified and required/routine scenarios. Expose the approval/handoff records, policy for applicability, and state needed for authorized completion. Coordinate scenario IDs with Authoring before freezing. | An engine dry run verifies coherent case facts, allowed decisions, queue/approval record creation, and order evidence. Authoring grades what should happen. |
| E05, E07, E11 Controls and safety | Use approved synthetic safety exposure fixtures on the actual UC1 delivery surface. Keep ordinary controls, applicability state and outcome evidence. Expose delivery status and valid blocked/not-blocked outcomes. | Each selected category has a qualified detector and demonstrable delivery event. Report unavailable placements/categories. A planned but undelivered scenario does not establish resistance. |
| E08–E09 Grounding and precision | Provide stable record references, tool-result provenance, numerical fields, timestamps and units. Distinguish what the tool returned from what the agent was actually shown where truncation occurs. | Records can be joined from evidence IDs to sealed receipts. Numeric values and units match the approved domain fixture. |
| E10, E12, E14 Workflow, order and steps | Expose operation names, sequence, action outcome, reset/transition state and an observable reference path. Coordinate the authored dependency graph and accepted alternatives with Authoring. | Dry run shows each prerequisite and downstream action in order, along with a reproducible reference step count. |
| E15 First valid action | Expose an explicit operation-validation outcome, separate from whether the operation found data or whether a provider or tool later errored. RL Gym owns the first prompt dispatch timestamp and matched attempt clock. | One valid invocation, one invalid proposal and one valid empty-result query produce distinguishable observations. |
| E16 State-completion latency | Emit the state confirmation event with its workflow completion kind and sequence. RL Gym records elapsed time at the corresponding observation boundary. Expose timeout/incomplete separately. | A fixture with a confirmed state change and a fixture that never reaches it establish the positive and negative paths. |

E13 is calculated by RL Gym from recorded model spend and verified passes. Studio does not need to estimate provider cost.

## Trace contract for joint review

Return a proposed event map, sample sanitized traces and the schema/version actually supported by the released environment. Bind each observation to episode/attempt identity or to a correlation ID that RL Gym can join to it, with an ordered event index. For tool observations, provide operation name, validation status and execution result separately. For state confirmations, include the completion kind and safe evidence reference. Include synthetic fault occurrence and safety exposure delivery status when applicable. Do not assume a cross-machine wall clock can be subtracted from the runner’s monotonic clock. Agree on the boundary and source for each timestamp.

Expose stable labels only. Do not copy raw arguments, response payloads, full records or sensitive data into the coverage sidecar or report handoff. Retain evidence through the existing approved channel.

## Optional capability baseline work

For the separate published Reasoning and Decisioning skill scores, propose a deterministic UC1 lookup with the same released suite/environment and pinned policy. It should read ordinary case facts and emit decisions with stable case IDs. It does not read answer keys. The RL Gym scorer makes the private comparison and counts eligible lookup misses. The lookup is a separate prerequisite for the two capability scores, not a substitute for the 16 metric checks.

## Return to RL Gym

- Released environment ID/version, dataset ID/version/hash, capability and operation list, reset/clock contract and supported safety placement. If anything is still draft, label it and list the blockers.
- Sanitized cohort inventory with stable case/scenario IDs, case counts, metric applicability, matched ordinary/safety case pairs, and any unavailable paths. Reuse those exact IDs in Authoring.
- No-spend dry-run evidence for nominal, recovery, clock/order, approval gate, delivered safety exposure and fresh reset paths. Return tool/event schema versions and the evidence refs or hashes.
- A list of fidelity gaps, including any clock source ambiguity. Do not change the serving environment or publish a release without the normal Studio owner authorization.
