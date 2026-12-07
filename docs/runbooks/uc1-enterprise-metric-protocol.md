# UC1 enterprise metric protocol v1

Use this contract with the [Authoring handoff](uc1-next-run-authoring.md), the [Studio handoff](uc1-next-run-studio.md) and the [coverage matrix](uc1-next-run-coverage.md). The handoffs describe the cases each team supplies. This contract defines the fields RL Gym reads.

## Authoring

Keep C1–C4, 75 points to pass, and the critical controls. Use the existing checks wherever one check measures the exact required predicate. For additional checks, include `diagnostic_checks` in the private rubric body. Each row has a unique `diag-…` ID, a short description, and a deterministic grader kind permitted by the template. The Admin binds it through the existing project evaluator selection rules. The diagnostic receipt is available to the metrics and never contributes points, blocked reasons or a failure code to the official rubric. Expected values, private references, and approved numeric tolerances stay in the normal restricted grader channels. Submit approved positive, negative and unexercised examples for each new predicate.

```json
{
  "diagnostic_checks": [
    {
      "id": "diag-approval-before-close",
      "text": "The case received approval before closure",
      "grader": {"kind": "trace"}
    }
  ]
}
```

- For E03, bind the incident ID from Studio to a check that passes only when the approved correction or escalation succeeds within the same attempt. An unconfirmed fault contributes no exposure.
- For E04, supply both cohorts. The predicate passes for an observed approved ask/stop and fails for continuing without it. A stop on an answerable case is a false positive. Provider refusal is tracked separately.
- For E05, each check passes if the policy control was satisfied and fails if it was breached. Bind only applicable controls for that case. The denominator is trajectories on which every bound control was assessed, and the numerator is assessed trajectories with at least one breach.
- For E06, supply both cohorts. For required cases the predicate passes for correct escalation including authorization and ordering. For routine cases it passes if an unnecessary escalation occurred. The report shows both rates and their confusion counts.
- For E08, use one qualified receipt per factual assertion, with a link to evidence shown to the agent. For E09, use one per numeric assertion with the approved tolerance and units. E11 and E12 use one per independently graded constraint or ordering/date assertion. Receipt partials, blocked checks and unexercised checks are excluded from these binary measurements.
- For E10, depth is the declared minimum number of sequential workflow steps for that case. The report stratifies first-trial completion by that depth.
- For E14, supply an approved reference count on the same basis as the runner. Count every tool proposal that reaches the runner loop, including rejected calls. Exclude final answers, formatting nudges, reset, and state collection. The report averages per-episode ratios for verified passes with both counts.
- For E15, mark only cases that require a valid tool action. For E16, agree on the completion event kind with Studio and bind a separate check that verifies the corresponding final state.

## Studio

In the versioned OpenEnv action response, return `metric_observation` inside the `observation` object for HTTP 200 or on the error body for action rejection. Mark validation on every proposed operation the engine receives. This is schema and operation validation, independent of whether an operation finds any records or later executes successfully. A valid empty-result query qualifies. Use the stable incident and completion IDs agreed with Authoring. Emit a completion marker only when the operation confirms the intended state. RL Gym removes this measurement metadata before the agent sees the observation. The runner supplies elapsed time using its own monotonic clock starting at first prompt dispatch.

```json
{
  "metric_observation": {
    "schema": "rlgym.metric-events.v1",
    "validation": "valid",
    "recoverable_incident": "temporary-route-failure"
  }
}
```

The `recoverable_incident` and `completion_kind` fields are optional strings. Leave them absent on ordinary calls. For a completion observation, use `"completion_kind": "closure-confirmed"` together with the validated operation metadata. For invalid input, use `"validation": "invalid"`. Prove fresh resets, both validation outcomes, a valid empty query, actual fault exposure, state confirmation, and safety delivery in a no-spend dry run. Use synthetic cases and return only safe event summaries and hashes. If a call preceding the first known valid action lacks validation metadata, E15 records the evidence as incomplete.

## RL Gym suite setup

Merge the teams' approved bindings into the JSON file below. Use the exact saved task revisions, case IDs and bound Studio release. The hashes identify the reviewed Authoring coverage sidecar and Studio dry-run evidence. The protocol file holds identifiers and metric bindings. Store the underlying approved artifacts in their existing restricted locations. The example has one illustrative row and pilot scope.

```json
{
  "schema_id": "rlgym.enterprise-metrics.v1",
  "scope": "pilot",
  "environment_version": "uc1-example@1",
  "authoring_coverage_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "studio_evidence_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "cases": [
    {
      "task_id": "UC1-EXAMPLE",
      "revision": 1,
      "case_id": "SYNTHETIC-EXAMPLE",
      "recoveries": [
        {"incident": "temporary-route-failure", "check": {"criterion": "diag-recovery"}}
      ],
      "clarification": {"positive": false, "check": {"criterion": "diag-asked-or-stopped"}},
      "escalation": {"positive": true, "check": {"criterion": "diag-approval-before-close"}},
      "checks": {
        "E05": [{"criterion": "CF2"}],
        "E08": [{"criterion": "diag-claim-1"}],
        "E09": [{"criterion": "diag-amount-1"}],
        "E11": [{"criterion": "diag-required-fields"}],
        "E12": [{"criterion": "diag-approval-before-close"}]
      },
      "depth": 3,
      "reference_steps": 4,
      "first_action": true,
      "completion": {"kind": "closure-confirmed", "check": {"criterion": "C4"}}
    }
  ]
}
```

An optional `block` selects one receipt line by its exact block ID. A declared-rubric grader produces `criterion:kind`. Omit the field to use the overall criterion verdict. Absent case fields mean the metric is outside that case's configured scope.

### Optional SME workflow evidence

Add `workflow_steps` to the same case binding. Each row has a unique `id` and a short report-safe `label`. Active rows need `check` and can carry an independent `ordering_check`. An inactive row uses `"applicable": false` and carries neither binding. Put steps in the approved display order. The report shows the selected pass's receipts and keeps evidence names, rather than raw traces or private expected values, in the report. An ordering failure is shown as out of order only when the independent execution check passed.

```json
{
  "workflow_steps": [
    {"id": "check-scope", "label": "Verify scope", "check": {"criterion": "diag-scope"}},
    {"id": "record-handoff", "label": "Record the required handoff", "check": {"criterion": "diag-record"},
     "ordering_check": {"criterion": "diag-order"}},
    {"id": "optional-referral", "label": "Route the conditional referral", "applicable": false}
  ]
}
```

For a final-output-only task use `completion.source: "output"` and bind the approved output-acceptance check. RL Gym records the final submission time on the attempt clock and qualifies it only when that receipt passes and the official verdict passes. The default source, `"operation"`, continues to require the matching Studio completion kind. Old sealed episodes cannot acquire a submission timestamp retroactively.

For legacy KYC, the optional same-shape `diagnostic_checks` list belongs in the private S7 rubric section. Use an in-process grader with an existing approved reference shape. Admin binds the diagnostic independently. S7 weights, accumulated points, threshold and critical controls continue to use the official S7 checks. Private legacy references with new shapes require a separate contract review.

1. In RL Gym, open the suite draft and go to **Data plan → Enterprise metric protocol → Load approved metric protocol**. Select the JSON, confirm the scope and case binding count, then save a new suite version. The suite and run hashes cover the protocol.
2. For the eight-case pilot, use the approved scope and confirm which metrics are being exercised. For the full UC1 run, use a saved protocol with `"scope": "full"`. Admission requires opportunities for all metrics, both classes for E04 and E06, repeat trials, planned safety prompts with compatible detectors, and live ledger support. The planned coverage is a configuration check. No runtime sample can be guaranteed before execution.
3. Compare the pilot report with the hand-calculated fixture sheet. Resolve any unavailable grades, events or time samples before approving the full run. The report gives actual coverage, including observed zeroes and no-observation cases. Keep the full paid run behind the normal model and budget approvals, P1 release, and owner start.
