# Run efficiency reporting for new runs

Approved 5 December 2026. Source is Claude's handover `rlgym-run-efficiency-metrics.md`. The owner approved the written plan and local deployment after verification. The feature applies to newly started runs. Base is RL Gym `c4ecc69`. The new section is part of the existing report.

## 1. Make recorded usage unambiguous

- In `live/gateway.py` and `live/approvals.py`, preserve per-field provider usage availability for input, output, cache read and cache write in new call records. The old numeric columns currently use zero for absent values. Use additive metadata if needed. Retain existing costs, admission and retry behavior.
- Define input consistently with provider billing semantics. If a provider folds cache metadata into input, document how the normalized input and cache counts relate. Preserve billed thinking in output when the provider includes it. Never infer unknown token counts from estimated cost.
- Attribute replies and infrastructure overhead to the frozen run, model, episode, and attempt where evidence supports it. Separate known-zero unsent retries from ambiguous calls. Include the ledger's recorded ambiguous cost with its estimate label, and report unknown usage or retry attribution separately. Keep adjudication and other non-agent charges separate when reconciling whole-run spend.

## 2. Project efficiency once from durable evidence

- Build a shared, disclosure-safe projection from the append-only call ledger, frozen run assignment, and sealed trace/timing evidence. Use one entry per assigned episode. Count returned model replies, tool calls and errors, wall time, and model/tool time when those timers are available. Show measured denominators and known subtotals with partial coverage. A mock has zero provider spend and no provider token usage.
- Under the selected scoring pass, show per-model counts, cost per scored case, and cost per official pass. With no passes, show `No passes`. Use median and p90 for tokens, turns and tools across all, passed and failed cohorts. Give refusal and runtime-error treatment explicitly. Show output-token share and retry/error overhead from the available amounts. Preserve all raw execution figures on re-score.
- Freeze the efficiency schema for newly started run manifests. Expose the efficiency section from that marker forward. Earlier runs, stored report artifacts and the 16-metric scorecard are outside this change.

## 3. Add the existing report entry points

- Add **Cost and effort** to Run → Report and the PDF economics page while preserving the standard 11 pages. Render per-episode details on the episode page and the equivalent columns in same-suite run comparison when the data exists. Render the tokenization note beside the token columns and use the existing pagination, search and help patterns.
- Add the versioned efficiency projection to the results/export package. Emit only approved identifiers, figures, units, coverage and denominators. Keep raw responses, prompts, grading reasons and private references outside the new projection.

## 4. Acceptance before release

- Use offline fixtures for returned usage, explicit zero, missing usage, provider cache behavior, refused replies, recoverable connection retries and ambiguous cost. Hand-check episode and model totals and reconciliation to the run ledger. Verify incomplete usage and zero-pass display, mock behavior, deterministic re-rendering and re-score invariants.
- Check pagination/search and report, episode, comparison, package and PDF surfaces. Verify an old run and its saved exports remain unchanged. Use backend tests with providers disabled, disposable database checks, web typecheck/build and 11-page PDF verification.
- Qualify and deploy the feature before the next authorized UC1 run if it is required there. The existing matched all-16 UC1 evidence and per-model readiness gates still apply.
