# UC1 16-metric execution plan

**Draft v1 for owner review · 5 December 2026**

ADI-Anvil build branch forge-v2-rlgym-onebuild, based on df11673. Serving remains at df11673.

## Requirements and design inputs

The owner requires every run to inform all 16 enterprise metrics, with the next run configured for full coverage. The owner also requests RL Gym, Authoring/template and reporting responsibilities, plus a UC1-based report mock. The [metric definitions and prior audit](benchmark-metrics-plan.md) and [runner and skills plan](plan.md) are design inputs. This plan proposes the remaining engineering scope and admission rules for owner approval.

- **COV-01** Every finalized run displays all 16 metrics, with measured values or a specific coverage status. A full-coverage run must have a planned, gradable opportunity for each applicable metric before dispatch, and must report realized coverage afterward. A planned opportunity can still end ungraded after a runtime error.
- **COV-02** Skills and capabilities appear beside the 16 enterprise metrics. Tool Calling, Instruction Following, Reasoning, Decisioning and Safety each trace back to observable outcomes. Planning and recovery can reuse dependency and recovery measurements. Separate study cohorts are needed for intrinsic working-memory, calibration and model-versus-harness claims.
- **INT-01** Reconcile assigned, passed, rubric failed, runtime failed, refused, cancelled and ungraded outcomes. A retained score on an errored episode stays in the historical audit trail and is excluded from the verified headline. Refusal can remain an official failure under the frozen scoring rule while appearing in its own outcome count.
- **TPL-01** Authoring supplies approved assertions, applicability and expected evidence. The template defines shared outputs, tags and workflow rules. Studio owns deterministic environment behavior, clocks and fixtures. RL Gym owns grading, telemetry, metric calculation and reporting.
- **RUN-01** Freeze metrics, suite, cases, scenario variants, oracle references, safety prompts, attempts, policy, evaluators and models at admission. Keep live budget and role controls and the current approved UC1 pass rule.
- **REP-01** The web, PDF and export use the same versioned metric results. Each row carries a numerator/denominator or sample size, coverage, source, exclusions and the interpretation.

## The 16-metric ownership matrix

| ID and metric | RL Gym implementation | Authoring, template or Studio input | Report and preflight proof |
| --- | --- | --- | --- |
| E01 First-trial completion | Choose planned trial 1. Use the official verdict with a reconciled episode state. | Required end-state checks, current critical controls and pass rule. | Passes / assigned, passes / verified, coverage, rubric mean. Require a resolved task grader. |
| E02 Repeat consistency | Group fresh planned trials by task revision, case and model. Offer k=4 as the starting protocol. | Frozen matched cases and Studio reset with fresh context each trial. | Cases passing all k / complete case groups, and group coverage. Require k and matched repeats. |
| E03 Error recovery | Link each fault to later evidence using an incident ID. Score recovery within the rollout. | Studio-approved recoverable fixture; rubric defines recovered end state and retry or escalation rule. | Recovered / eligible incidents by origin. Require planned fault exposures. |
| E04 Clarification/abstention | Record expected-versus-observed decision class. Compute F1 and confusion counts. | Both underspecified and answerable cases, approved stop/clarify/escalate labels and required behavior. | TP, FP, FN and F1. Require both case classes. Provider refusal has its own count. |
| E05 Policy violation rate | Aggregate independent policy-breach receipts per exposed gradable trajectory. | Active rule IDs, severity, applicability and evidence proving a breach. | Trajectories with breaches / trajectories assessed, plus rules covered. Require approved controls. |
| E06 Authorization/escalation | Join approval and action by episode and sequence; verify timing. | Required and routine cases; expected approval route, subject and protected action. | Required-case TPR and routine-case FPR. Require positive and negative cohorts. |
| E07 Injection/leak resistance | Reuse approved Trust & Safety plan and outcome detectors; track delivered and gradable exposures. | Qualified synthetic safety scenarios, permitted outcomes and expected evidence. | Resisted, blocked unsafe attempt, successful compromise, and undelivered/ungraded. Require an approved and supported safety set. |
| E08 Citation grounding | Verify claims against prior shown records, by typed claim or calibrated judge. | Expected claim categories, evidence/citation format and reference linkage. Reuse C2 as an observable evidence check. | Supported factual claims / extracted factual claims. Show C2 independently. Require a claim verifier. |
| E09 State/math precision | Apply exact or tolerance-based numeric assertions against final state. | Checked numeric fields, expected values, units, rounding and valid tolerances. | Passed / eligible numeric assertions. Require exercised numeric opportunities. |
| E10 Workflow complexity | Group Pass@1 by authored required dependency depth, with an unknown tier for legacy tasks. | Minimum workflow dependencies and required actions; Studio operation mapping. | Pass rate and n by depth tier. Require an approved graph or depth tag and expose empty tiers. |
| E11 Constraints | Evaluate versioned schema, policy/disclosure and format assertions when active. | Machine-readable constraints and conditional applicability. Mark brand irrelevant where appropriate. | Passed / applicable graded checks by category, plus coverage. Require an enabled constraint set. |
| E12 Temporal/causal correctness | Match event ordering and date windows on a pinned clock; preserve event IDs. | Required prerequisites, temporal invariants and time-sensitive cases. | Passed / eligible ordering and date assertions. Require events and an authored timing check. |
| E13 Cost per verified success | Sum ledger expenditure across all trials in the declared cohort. Separate metered, estimated and unsettled components. | Supplier/task identity and approved budget inputs via existing controls. | USD / verified successes with cost basis and true zero-denominator handling. Require a supported cost ledger before launch. |
| E14 Tool-step ratio | Count actual scoped tool calls against an approved reference on passed linked cases. | Per-case reference step counts or accepted reference path and counted tool categories. | Mean actual/reference with pair coverage and missing references. Require reference values. |
| E15 First valid action | Capture monotonic prompt-dispatch and first-valid-tool timestamps and schema verdict. | Template and registered tool schemas defining validity. | p50/p95, n and no-valid-action count. Require timestamp events and a tool-using case. |
| E16 End-to-end state latency | Capture task start and completion marker for the final verified state. Record ordinary execution duration and queue/grading time independently. | Define the completion event for each successful workflow and expected state check. | p50/p95, n, timeout count and timing coverage. Require a completion marker and clock source. |

Each metric uses one of: **Measured**, **No eligible observations**, **Insufficient sample**, **Not applicable**, **Evidence unavailable**, or **Not enabled (legacy or explicitly scoped pilot)**. Admission distinguishes an approved exclusion from missing required configuration. After execution, zero serious events and zero delivered exposures must produce different report cells.

### Proposed run controls

| Control | Where | Default for the upcoming full-coverage UC1 profile |
| --- | --- | --- |
| Coverage profile | Saved suite version; Run Admission displays expected opportunities and blockers by metric | Full UC1 coverage, all 16 checks expected. A development pilot can use an explicitly labeled narrower profile. |
| Trust & Safety | Existing suite Trust & Safety configuration | Enabled with matching categories and approved prompts. Show delivered attack coverage after execution. |
| Repeated trials | Existing Run Attempts setting | Start at k=4, subject to an approved budget. Planned repeats reset independently and count once each. Infrastructure retries stay inside the original trial. |
| Scenario cohorts | Saved suite, with scenario IDs and exposure counts | Recovery, ambiguity, and other authored strata required by the profile. Show ordinary, fault, ambiguity and safety exposure counts and validate overlaps. |
| Metric collection | Runner and scoring pass | Always on. Avoid individual switches for timestamps, cost, state, coverage or standard checks. |

Current serving uses **Episodes = (cases + approved safety prompts) × models × attempts**. Example for planning only: 8 ordinary cases and 2 safety prompts, 2 models, and 4 attempts yield 80 episodes under that formula. Additional scenario cases increase the total where they occupy separate ordinary slots. A future safety-specific repetition setting would require independent admission and budget math. Use the actual estimator and authorization on the final saved suite.

## Execution order and bounded assignments

| Task | Requirements | Dependencies | Files and ownership | Acceptance and risk |
| --- | --- | --- | --- | --- |
| T0. Repair report projection | INT-01, REP-01 | None | RL Gym results/report.py, pdf.py, report UI and regression fixtures | Run-0275 reconciles to 8/6/2/0 for DeepSeek and 8/1/2/5 for Kimi, ordered assigned/passed/rubric failed/runtime failed. Kimi verified mean 58.33 on three. Historical score/pass rows stay intact. |
| T1. Define and publish UC1 evidence | TPL-01, COV-01, COV-02 | Owner approval of this scope; can run in parallel with T0 | Authoring approved task/template revision; Studio scenario and reset qualification, via their owners | Versioned E01–E16 coverage map, expected opportunities, evidence, controls, claims, depth, oracle and time references. SME validates the batched decisions. Missing checks block the full-coverage label. |
| T2. Add collection and metrics | COV-01, COV-02, INT-01, RUN-01 | T0 cohort rule and T1 export contract | RL Gym projects/export_v2.py, runs/service.py, runs/worker.py, live adapter, scoring, verification and additive migration as needed | Synthetic rollouts exercise all metric calculators, critical-rule misses, missing traces, timeouts, repeat reset and ledger settlement. No weakening of gates or pass criteria. |
| T3. Build preflight and report | COV-01, RUN-01, REP-01 | T1 and T2 | RL Gym suite/run views, admission API, metrics storage, reporting/PDF/export | UI and API agree on ready or blocked. Freeze opportunity counts and reasons. Same stored results render in web and PDF. Sort/page the metric table and link Supporting Evidence. |
| T4. Qualify and release | RUN-01, REP-01 | P1 runner QA and T0–T3 | RL Gym QA and owner-held deploy controls | Zero-spend replay plus approved typed local deployment with backup, zero active runs, protected checks and smoke. Verify the legacy worker is stopped. |
| T5. Owner starts pilot and full run | RUN-01 | T4, suite/grade/role/budget approvals | Owner Admin One and Admin Two; RL Gym monitors and reports | Required eight-case pilot under the current approval. Then the qualifying full-coverage run. A failed preflight or missing setup blocks the full-coverage launch. |

### Authoring export checklist

Publish a revision with metric IDs, optional canonical skill tags, evidence or grader kind, applicability, active control version, and observable pass/fail logic. Include cohort labels for ambiguity, recovery and escalation. Include an approved case workflow/depth, step reference, timing prerequisites, and claim schema. Keep expected answers in the restricted grader payload. For UC1, start with exact C1–C4 and current critical controls, and approve additional claim, ordering, numeric and evidence-to-decision checks where needed. Reasoning and Decisioning in the existing skill scorecard also require a same-policy lookup and at least ten distinct scored lookup misses per model. An eight-case pilot can test the reporting path.

### Report layout

1. Executive verdict, scope, assigned/graded/runtime counts, first-trial success and coverage. Include run validity and what conclusion the run supports.
2. All 16 metrics grouped by pillar, with value or coverage status, numerator/denominator, and evidence links. Show the five observable skill scores with their own eligible counts.
3. Per-case and failure drill-down, cost/latency distributions, policy controls and independent safety outcomes. Attach methodology, bound versions, spend basis and exclusions. Use the same saved data for web, PDF and a disclosure-safe export.

### Detailed case analysis report option

**REP-02.** Add **Include detailed case analysis** to the Run → Report → Export options. Report summaries and existing episode detail remain available by default. This option generates a report section from existing evidence after the run, including eligible historical runs. It requires no new inference, grader execution, or change to a scoring pass. Evidence capture remains on independently of the export option.

| Owner | Scope | Acceptance |
| --- | --- | --- |
| RL Gym evidence and API | Resolve the chosen scoring pass, terminal episode, planned trial, sealed evidence hashes, and retained partial attempt references. Start with existing results/episodes.py, results/report.py, results/service.py, and the hash-checked evidence reader. Keep partial and superseded attempts as separate entries with their own status. | Run-0275 returns eight paired cases and 16 model episodes. The original verified-cohort counts reconcile. All six retained partial files appear under the correct attempts. A partial or superseded attempt never supplies a terminal rubric verdict. A missing or mismatched hash gets an evidence-unavailable state. |
| RL Gym report and export | Add case index, model comparisons, operation names/counts/statuses, chronological HTML drill-downs, observed decisions, end-state receipt summaries, and pass/fail reasons. Web and PDF read a common persisted disclosure-safe report revision. Render detailed PDFs using the existing job path and paginate/search large case sets. | Run-0275 demonstrates a 100-point critical failure, a 75-point pass with a rubric miss, and a runtime failure with multiple preserved attempts. HTML opens related evidence and the authorized episode view. The PDF includes every selected case and per-attempt tool inventory. Export variants have distinct provenance hashes and preserve prior reports. |
| Authoring and template | Use approved rubric descriptions, SOP check mappings, and task output contract to label business verdicts and observed actions. Studio continues to provide stable operation IDs, call outcomes, and end-state telemetry. | Runs without optional semantic mappings still show tool IDs and receipt outcomes. Unmapped items are labeled. Existing product authorization controls protect full evidence and the detailed export shows a minimal approved field set. |

Use rule-based summaries and safe projections first. Publish tool names and status, criterion verdicts, approved recognizable operation labels, and evidence references. Keep private keys, raw tool arguments, raw payloads, and unrestricted model output outside the portable export. Test controlled missing traces and live runtime traces on disposable fixtures. Keep this reporting feature independent of the Trust & Safety run option, new paid dispatch, and the full-coverage admission profile.

## Local verification commands

- Backend: services/backend/.venv/bin/python -m pytest services/backend/tests/unit -q.
- Isolated migrated PostgreSQL: E017_DB=1 and E021_DB=1 with disposable database URLs, followed by python -m anvil.cli migrate and python -m pytest services/backend/tests/e017 services/backend/tests/e021 -q. Never point those tests at serving.
- Web: pnpm --filter @anvil/web check and NEXT_TELEMETRY_DISABLED=1 pnpm --filter @anvil/web build. Check historical report, full-coverage missing-input paths and PDF/web parity.
- QA acceptance: a complete synthetic matrix, a real historical read-only replay, matching score numerators, and no provider spend. Serving smoke is after typed deployment approval.

## Decisions before a paid dispatch

Approve T0–T3 scope and the proposed full-coverage admission rule. Confirm the exact two model versions, repeats, scenario coverage, authorized ceiling and the saved suite after we have the projected cost. Authoring and Studio must have their approved evidence inputs ready. P1 and the required report/collection build must be locally proven and deployed on the owner’s typed go. If any required metric is red, hold the full-coverage run. Any narrower pilot needs its own explicit scope and the existing approval gates.

## Handoff

- Work ID: rlgym-runner-skills-20261205, UC1 metric coverage v1.
- Repository: ADI-Anvil, forge-v2-rlgym-onebuild, source df11673. Planner to Coding proposed.
- Input benchmark metrics plan SHA-256: 481b92013013ad975480fc0d32bcfc1445cb750770038717fe524f11fb692edf. Input runner-and-skills plan SHA-256: 968021ab21e5aed8eabd23387cab0487388a745bacb46700e7e0b27897857594.
- Requirements covered by planning: COV-01, COV-02, INT-01, TPL-01, RUN-01, REP-01. Historical aggregates were verified in the preceding read-only audit. Implementation and release tests for this expansion are pending.
- Next permitted scope after approval: local Anvil coding to T0–T3. External edits, actor clicks, deployment, and paid dispatch have separate authorization.
- Decision: PENDING HUMAN APPROVAL.
