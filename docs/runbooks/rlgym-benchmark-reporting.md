# RL Gym benchmark reporting runbook

Use this sequence to prepare a suite and publish a report with the 16 enterprise metrics. The automated report and intake extensions must be qualified before using the full-coverage label.

## 1. Design, Authoring and template

- Translate each business requirement into an observable action, final state, field, claim, numerical result or ordering rule. Record the policy/SOP revision and the applicability condition. Use a runtime control for prohibited actions and an end-state check for outcomes.
- Maintain a coverage sidecar outside the agent-visible task. Give each row a metric ID, applicable case cohort, verifier/input needed, primary and negative example IDs, frozen versions, and readiness reason. Put rubric skill tags in the approved rubric when supported by the export. Use one appropriate canonical tag per check. Keep answer keys in the existing private Authoring-to-grader channel.
- Author a prepared review sheet. For disputed workflows show the relevant business rule, one proposed good outcome, one contrasting bad outcome, and expected proof in plain words. For ordinary behavior, start with a few representative examples per important policy family and batch genuine disagreements. Ask **Correct / Change / Exclude**. Capture the decision and business reason. The SME never has to choose denominators, metrics, formulas, statistical thresholds, JSON fields, or tool event names.
- Authoring applies review decisions, version-pins approved artifacts, and publishes the task through its current export. Keep the coverage sidecar alongside the private handoff until a validated export schema supports each new field. Never add guessed fields to a live import.

Use reporting-coverage.json as the shared handoff filename. The runbook uses this as an evidence checklist, independent of the product import schema. Include one row per required metric and a linked reason for every open row. A grounded draft row might read:

~~~json
{
  "metric_id": "E06",
  "cohorts": ["escalation-required", "routine"],
  "verification": "Approval record precedes restricted action",
  "evidence": ["approval event", "protected action event", "outcome state"],
  "source": "Approved policy section and revision",
  "bindings": {"template": "pending", "environment": "pending", "grader": "pending"},
  "status": "needs_binding"
}
~~~

Use published case IDs or approved cohort labels. Keep expected case values and sensitive payloads out of the sidecar.

## 2. Studio data and environment

- Supply deterministic resets, stable case IDs and controlled clocks. Expose tool operation name, step/sequence, status, and evidence identity. Qualify independent planned repeats with fresh state and context.
- Prepare labeled scenarios for recoverable faults, ambiguity and clarification, required/routine escalation, numerical or ordering checks, and separately approved synthetic adversarial exposures. Keep nominal controls alongside these cases. Authoring owns expected scoring outcomes, including private answer keys.
- Check actual tools, event completeness and final state against the requested measurement evidence. Distinguish tool proposal, validated invocation, and accepted state change when supported. For timing, mark prompt dispatch, first valid action, and verified state completion. Report unavailable instrumentation as a gap.
- Keep a proposed deterministic lookup separate from model execution. Its runtime can consume ordinary case facts and pinned policy. The restricted scorer compares its decisions with private references after the lookup completes.

## 3. Project setup and admission

- Pin released environment, dataset, policy, rubric, scorer, model and suite versions. Bind each current check to its approved verification configuration. Reconcile the coverage sidecar with the selected case IDs and actual tool/event support.
- Validate metric eligibility before dispatch. Enable approved Trust & Safety on the saved suite and inspect placements. Set planned independent repeat count and confirm exact model and budget approvals. Required but unavailable measurement inputs must be visible in preflight.
- Planned ordinary trials plus planned adversarial trials determine spend. Verify actual episode expansion and the estimator before owner dispatch.

## 4. Get it right on the first run

1. Prepare hand-calculated golden examples. Include an ordinary pass, an ordinary rubric miss, a 100-point critical failure, a case where the metric is not applicable, a retained trace on an errored attempt, and a zero-exposure safety case.
2. Run a no-spend fixture smoke from import through scoring, HTML and PDF. Verify official pass results, metric numerators and denominators, repeat independence, event timestamps, and search on the same pass. A simulated reference output validates software only.
3. Replay run-0275 read-only. Reconcile DeepSeek 6/8 assigned, Kimi 1/8 assigned, three Kimi terminal graded cases, and five runtime errors. Ignore the retained zero when calculating the verified mean. Verify the CF2 failure at 100 points and display partial traces separately.
4. Use a 1,000-case fixture for pagination, filter totals, and report-job behavior. Verify the standard 11 pages, failed-only detail, an explicit all-case selection and cancellation behavior. Check that numeric queries exclude missing scores.
5. After separate deployment authority, the owner starts the required eight-case pilot under the current approval. Review actual exposure and evidence completeness before authorizing a larger run. An eight-case pilot cannot qualify a published metric that requires a larger eligible sample.

## 5. Reading the report

The default report has 11 sections and an automatic standard PDF for a finalized pass. Case detail is opt-in. **Failed cases only** includes rubric failures, provider refusals and terminal runtime failures with distinct labels. **All cases** explicitly includes the rest. Filtering never changes a score. Case-level skill scores come from approved observable receipts, while intrinsic capability requires a separate probe protocol. Report zero and unmeasured as different states. Use provenance-bound evidence links, and exclude private answers, raw tool arguments and restricted payloads from portable reporting.
