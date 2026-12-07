---
name: automate-benchmark-setup
description: Prepare a pinned eight-case ADI benchmark pilot across Studio, Authoring, and RL Gym. Use when Coordinator requests one-command setup, genuine Admin Publish, evaluator qualification, candidate revision handoff, automatic Re-export, or provider-free pilot readiness.
metadata:
  owner: Coordinator
---

# Automate benchmark setup

Coordinator owns the reviewed job manifest, scoped authorization and readiness handoff. Use [the runner](scripts/setup.py) and [the platform contract](references/platform.md). Reuse exact existing releases, approvals, qualifications and export receipts. For API-first staff setup on an existing published Authoring template, use `--project-setup-only`. Begin with the genuine internal staff session and verify the project access receipt before apply. For verified E14, use the [E14 staff contract](references/platform.md#verified-e14-reference) and inspect the current coverage first.

1. Assemble a private job manifest from platform readbacks and reviewed evidence. Keep session values in the process environment. Run without `--apply` to discover the first pending action.
2. Run with `--apply` when the pinned actions are authorized. The runner starts or resumes the pinned Studio release and uses the genuine signed-in Authoring Admin's normal Publish route when the release reaches that gate. It verifies the exact published proposal, activation, environment, setup sections, script cache and evaluator qualifications.
3. Send an approved task back only under the reviewed revision guard. The candidate edits and submits in Authoring. Use the recorded approval or supply the exact reviewed decision under a genuine Admin session. For the Gym rubric, use the Admin's existing version pins.
4. Re-export the exact approved revision and reuse Gym's prepared pilot suite. Use the approved provider-disabled replay adapter or supply a reviewed exact-input receipt from the isolated Gym workspace. Reconcile sealed results against the restricted worksheet before suite save. Legacy `own_cases.case_ids` suites verify the approved case membership and report Gym's native readback order. For a suite that explicitly sets `own_cases.ordered_case_ids`, require the signed sequence in Gym's case-set readback and replay, and verify Gym's sequence digest. Use the approved E01–E16 dispositions in both modes.
5. Return the safe readiness receipt or the first blocker. Resume under the same job key after readback. Keep paid dispatch and full-benchmark admission outside this workflow.
