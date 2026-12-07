---
name: run-rlgym-benchmark
description: Configure, launch, monitor, and report an ADI RL Gym benchmark using reviewed model versions, Live Approvals, an owner-approved budget, parallel lanes, and Pilot, Selected cases, or Full dataset scope. Use when the owner asks to configure or run an AML UC1 benchmark or compare and email its report.
---

# Run an RL Gym benchmark

Use RL Gym for model setup, Live Approvals, suite selection, admission, execution, and the final report. Follow [the Gym contract](references/gym.md) and use [the guarded runner](scripts/gym_run.py) where its API is available.

1. Resolve the exact project, promoted environment, approved export and saved suite. Read the model catalogue. Resolve each requested family to an exact provider, model ID, and compatible version. Treat DeepSeek, Qwen, and Kimi as family names until those IDs are clear. Reuse existing exact configuration when possible.
2. Ask for the **maximum total USD budget** for this invocation. Also ask for **Pilot**, **Selected cases** (which IDs or cohort), or **Full eligible dataset** if the request leaves scope open. Default this workflow to Trust & Safety off and one run with one lane per model. Ask for the email recipient when delivery is requested and the destination is unknown.
3. Use the genuine workspace Admin session for model creation and Live Approvals. Use a distinct human Admin to start the run. Reuse current approvals when all reviewed terms match. Confirm any new approval's model, exact pricing basis, caps, expiry, provider and use before recording it. Create model versions with the live test disabled. Show the plan, case and episode counts, limits, projected spend and exact hard cap. Wait for explicit approval of that plan and budget before a paid launch. A request to configure alone ends at the approved configuration or launch review.
4. Inspect and use Gym admission, then launch once on the approved plan. Confirm the frozen manifest and each model lane. Monitor that exact run and its real scoring pass through completion. If authentication expires, resume by run ID after a fresh sign-in. Reconcile ambiguous launch responses using the original plan, run name and idempotency key.
5. Export Gym's finalized standard full report and compare the models on the same cases and attempts. Cover pass rates and denominators, critical failures, runtime and provider errors, latency, spend and cost per successful case where available. State coverage gaps. Email the analysis and verified report PDF through the connected mail tool after the user authorizes the destination and attachments. Keep protected grader data and raw credentials out of reports and messages.

Example invocation

> Configure a benchmark run for AML UC1 with DeepSeek, Qwen and Kimi in parallel. Ask me for the budget and dataset scope. Keep Trust & Safety off. After completion, compare the results and email me the full report and analysis.
