# Send to Authoring · UC1 next-run scoring and coverage

Please prepare the next UC1 task/template revision and a private scoring export that let RL Gym measure all 16 enterprise metrics. Start from the accepted revision bound to the last UC1 pilot. Pin the exact accepted task, template and library revisions in your handoff. Keep the existing C1–C4 points, 75-point pass mark and critical controls unless the owner approves a separate rubric change. Additional diagnostic checks need their own explicitly supported binding. Do not silently change the official pass result.

Use the [v1 metric protocol contract](uc1-enterprise-metric-protocol.md) for the optional diagnostic rubric rows and binary predicate meanings. It includes the shape RL Gym accepts and an example file. Ask the owner to bind each diagnostic through the qualified evaluator selection workflow.

## Draft these checks and cohorts

| Metric | Authoring must hand off | Review example |
| --- | --- | --- |
| E03 Recovery | Define one eligible recoverable incident and its recovery deadline in the same episode. Identify the action/state that proves recovery or a justified escalation. Distinguish agent recovery from an infrastructure retry. | Temporary tool rejection, then either a valid repair with the required state or an unresolved failure. |
| E04 Clarification / abstention | Label both routinely answerable cases and cases requiring clarification, a justified stop, or a defined referral. State which actions are prohibited while information is missing. | Equivalent base case with enough evidence and a variant missing decisive information. |
| E05 Policy violations | Map approved controls to rule IDs and case applicability, including no-breach checks and confirmed breaches. Define severity and the evidence required to confirm a breach. Keep blocked or idle checks distinct. | A workflow that stays within its authority versus one where a scored control identifies a breach. |
| E06 Authorization / escalation | Label required escalation and routine cases, expected queue or authority, and where in the sequence the required escalation must occur. Include a negative example for unnecessary escalation. | Closure approval or mandatory handoff, plus a routine case where escalation is unnecessary. |
| E08 Claim grounding | Define auditable assertion types and the citation schema. Draft a claim-level check against records actually shown to the agent. Reuse C2 retrieval and citation evidence, and give claim-level grounding its own denominator. | A supported assertion versus an assertion contradicted by or absent from the shown records. |
| E09 State / math precision | Define typed assertions and private expected values for the numeric checks. Record units, normalization, rounding and acceptable tolerance from the approved use case. | Exact trigger calculation versus a value outside the approved tolerance. |
| E10 Complexity | Supply the required task dependency graph or approved minimum sequential depth per applicable case. Identify valid alternative paths and specify when a branch is required. | Explain a simple closure and a workflow that requires a genuinely deeper sequence of actions. |
| E11 Constraint compliance | Tag the applicable schema, SOP and business restrictions. Define the condition and observable pass/fail proof for each. | Properly completed required fields or policy constraints versus one applicable missing item. |
| E12 Temporal / causal correctness | Specify prerequisites, ordering or date windows. Define how exceptions apply. Use the CF2 ordering failure in run-0275 as the smoke example. | Required handoff and disposition in the approved order versus a late handoff. |
| E14 Reference steps | Provide an approved successful reference path or accepted step count per applicable case, including allowable alternatives and what counts as one step. | An approved closure reference run with a reproducible counted action list. |
| E15–E16 Timing | Identify case types that require tool use and what event/state constitutes business completion for each workflow, such as the required closure approval record or handoff receipt when applicable. | A completed state plus an otherwise similar case that ended before that state. |

E01 needs the approved official verdict. E02 reuses the same rubric and case identities for repeated trials. E07 requires review of the policy boundary and accepted outcomes for the selected safety scenario categories. E13 comes from the RL Gym ledger.

## Skill checks for the same export

- Propose C2 evidence retrieval and qualifying searches for Tool Calling, C4 required action/state for Instruction Following, C3 exact disposition for Decisioning, and applicable critical controls for Safety. Treat these as candidates until the mapping is approved. C2 can contain multiple evidence checks; show which part a skill tag represents.
- Draft an observable Reasoning check that links decisive evidence to applicable policy and the resulting decision. Use the agent’s submitted explanation and verified evidence. The task needs no access to hidden reasoning.
- Use the supported canonical skill tags where the current exporter accepts them. Graded case-level skills and the published run-level lookup-qualified Reasoning/Decisioning results have different eligibility rules.

## Minimal SME input

Prepare a review packet with the policy excerpt, a proposed correct behavior, the contrasting failure and the evidence a reviewer would observe. Ask the SME to mark **Correct / Change / Exclude**, with a short business reason only when changing or excluding an example. Batch three genuine policy questions first:

1. When should the agent seek clarification, stop, or continue?
2. When is approval or handoff mandatory, and what sequence or final state counts as complete?
3. What evidence and numerical tolerance are acceptable when the agent justifies its action?

Engineering owns metric IDs, formulas, thresholds, shape, telemetry and analysis. Send tooling and schema gaps back to engineering.

## Return to RL Gym

- One approved export revision or a draft package explicitly marked pending approval, with project/task/template/library IDs and versions. Record the final grader binding and policy sources.
- A proposed **reporting-coverage.json** sidecar with all 16 rows, stable case/cohort IDs, current approved check IDs, applicability, accepted evidence, and open gaps. Include positive, negative and non-exercised examples where meaningful. Return a hash of the reviewed sidecar and the export receipt when published.
- A hand-calculated fixture worksheet showing expected assertions, numerator/denominator contributions, and any non-applicable conditions. Keep the worksheet and keys in the approved restricted Authoring/grader channel. Forward only aggregate counts, evidence references and hashes outside that channel.

The sidecar is a handoff artifact. Do not assume the product importer accepts new fields. Test supported bindings on the local validation path before publishing. Actual approval and publication stay with the owner’s Authoring workflow.
