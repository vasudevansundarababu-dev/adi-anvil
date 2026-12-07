# RL Gym reporting build planner

Approved for local implementation by the owner on 5 December 2026. Build checkout forge-v2-rlgym-onebuild, based on df11673. Target is the latest [UC1 HTML mock](../../../../output/uc1-run-0275-mock-report.html) and its 23-page PDF. Existing scoring, role, approval and spend rules apply.

## Requirements

| ID | Approved direction and proposed behavior |
| --- | --- |
| REP-10 | Every report-ready run gets the first 11 sections of the mock by default. The standard PDF has 11 pages, with no case appendix. Preserve this layout by using bounded summaries and linked evidence when a table would spill. |
| REP-11 | Show the 16 enterprise metrics for every run. Use measured values and denominators when present. Label unmeasured, not applicable, insufficient sample, or unavailable evidence explicitly. Charts show only measured values or indicate missing coverage. The simulated mock values stay in the mock. |
| REP-12 | Offer **Include detailed case analysis**. With details selected, the default scope is **Failed cases only**. Provide **All cases** as a deliberate choice. Show the selected case count before rendering. |
| REP-13 | The HTML **Case analysis** view supports multi-model filtering, outcome filtering, search, and grading-skill/threshold filters. Filtering happens before pagination. Drill into a model’s episode and attempt without loading the other cases’ traces. |
| REP-14 | Understand targeted search, for example, “DeepSeek failed below 50% on Tool Calling” or “Kimi below 50% on Multi-Step Reasoning.” Resolve the request into visible, editable filters. Keep free-text search for identifiers, labels and safe case metadata. |
| REP-15 | Make the report correct for historical runs. Reconcile terminal outcomes and redact portable evidence. A historical stored score on an errored attempt stays auditable while being excluded from verified grading and skill overlays. |
| REP-16 | Treat a 1,000-case run as a supported report workload. Keep typical report sizes bounded. Offer the full appendix explicitly, with progress and cancellation for large jobs. |

## Default 11 pages

| Page | Content |
| --- | --- |
| 1 | Executive summary. Assigned, passed, graded failures, runtime outcomes, verified grading coverage and run limitations. |
| 2 | Visual scorecard with all 16 enterprise metrics, labeled units and coverage. |
| 3 | Intrinsic capability profile. Render the spider chart when sufficient approved model-probe data exists. Otherwise show model/feature coverage. |
| 4 | Model-to-agent mapping. Show which model/configuration ran each harness, along with paired lift and capability-versus-reliability evidence when available. |
| 5 | Failure attribution. Show verified cause categories and unknown causes. Keep system/runtime problems separate from capability causes. |
| 6 | Repeat reliability and trajectory survival. Show repeated-trial outcomes only for eligible cohorts and distinguish missing trajectories and early completion. |
| 7 | Scaffold gain and governance risk. Show paired harness outcomes, policy controls and adversarial coverage with their own denominators. |
| 8 | Cost, latency and workflow slices. Show available data, scope and confidence. A frontier requires comparable configurations and data. |
| 9 | Report guide and measurement coverage, based on the sample-report cross-check page. Provide definitions and evidence links instead of reproducing the mock’s illustrative numbers. |
| 10 | Exact 16-metric results table. Include model value or status, numerator/denominator or n, unit and measurement notes. |
| 11 | Rubric and observed skill results. Show criterion and skill counts, applicable denominators, and a link to case analysis. |

The owner selected automatic generation of the 11-page PDF for each reportable finished pass. The scoring transaction queues it and a separate report runner renders it. Detailed exports use an independent queue entry and remain opt-in.

## Case appendix and search

The unchecked export option produces the standard 11 pages. With details selected:

- **Failed cases only** includes individual unsuccessful model episodes with a rubric failure, provider refusal or terminal runtime failure. Keep those outcomes separately labeled. A passed episode from another model on the same case stays out of the default export. Cancelled, skipped and other ungraded episodes remain distinct and can be selected in HTML.
- **All cases** includes all model episodes from the frozen cohort, with their terminal outcome or missing-evidence reason. Show the anticipated count and allow cancellation of large export jobs.
- A detail entry shows model and version, case/task revision and planned trial, official verdict, observed actions and submitted decision where safe, tool name/count/status, criterion or critical-control verdicts, and evidence links. Retained partial and superseded traces appear with their own attempt status and do not become graded outcomes.

| Control | Proposed semantics |
| --- | --- |
| Model | Select one or more model versions in the run. Match by frozen ID/version. |
| Outcome | All, Passed, Failed (rubric), Provider refusal, Runtime error, Cancelled, Ungraded, and Unsuccessful as a combined view. |
| Grading skill | Select an approved, mapped observed skill. Offer the names found in the run, with supported aliases such as Tool Calling, Tool Use, Multi-Step Reasoning and Reasoning. |
| Score | Choose overall rubric score or a named skill score. Support below, at or below, above, and at or above. Missing and non-applicable scores never satisfy a numeric threshold. Show their coverage separately. |
| Search | Parse supported combinations locally and show the interpretation as editable filters. Text outside the supported patterns searches case ID, task ID, model label and allowlisted case tags. Require clarification in the UI if a name matches multiple model versions or a requested skill has no approved mapping. Do not use a model to interpret the query. |
| Pagination and links | Return one page at a time with stable ordering and total matches. Preserve filters in the URL. Fetch an episode’s detailed trace only when selected. |

**Example:** “DeepSeek failed below 50% on Tool Calling” becomes **Model: DeepSeek · Outcome: Failed (rubric) · Skill: Tool Calling · Score: <50%**. The comparable case-level skill score is the mean of eligible, frozen criterion fractions for that episode, with its supporting check count. It is separate from the cohort-level capability score and an intrinsic probe. Historical run-0275 lacks approved UC1 skill tags, so it cannot legitimately produce Tool Calling or Reasoning threshold matches. This preserves the existing lookup and minimum-case rules for published run-level capability results.

## Dependency-ordered build

| Order | Work and scoped files | Acceptance evidence |
| --- | --- | --- |
| B1 · Canonical report projection | RL Gym backend results/report.py, a new shared benchmark metric projection, and focused test fixtures. Reuse the finished pass, frozen manifest, approved skill mappings, ledger and safety outcomes. | All runs expose the same 16 metric IDs. Run-0275 shows DeepSeek 6/8 and Kimi 1/8 assigned, with three Kimi episodes terminal graded and the retained zero excluded. Historical scores stay intact. |
| B2 · Case search and trace detail | Results routes plus a workspace-scoped case projection. Filter by model/outcome/skill/score and constrain trace reads to the selected episode. Keep scope, role and portable evidence redaction. | Both example searches resolve to visible filters. No approved skill check yields an explicit unavailable reason. Pagination counts and model/version isolation hold on a synthetic 1,000-case cohort. |
| B3 · HTML report | RL Gym Report.tsx and a focused case-analysis component. Render the 11-section navigation, metric visuals, coverage states, search, filters and drilldowns. | Filters compose and persist through navigation. Browser smoke verifies keyboard and mobile use, strict <50% behavior, and retry detail. |
| B4 · PDF summary and optional detail job | Results PDF, revisions, routes and export UI. Reuse the offline renderer and immutable artifact hashes. Store summary and appendix scopes as distinct revisions without replacing historical artifacts. | Default PDF has 11 pages. Failure detail excludes passing sibling episodes. All Cases requires an explicit choice. Web, PDF and case counts reconcile on the same pinned pass. Large jobs give progress and can cancel. |
| B5 · Qualification and release | Disposable PostgreSQL regression, mocked run, web build, report rendering smoke, and release QA. Coordinate the existing P1 runner fix with the release plan. | Validate 1,000 synthetic cases, 11-page report, both appendix scopes, query/no-data examples, PDF permissions, and historical report integrity. Use typed owner go for serving deployment, then the usual health, protected digest, suite hash and smoke checks. |

Authoring or Studio changes required to collect a metric remain tracked in the [16-metric execution plan](uc1-16-metric-execution-plan.md). This build can expose those dependencies and report available measurements. It cannot derive a missing label, probe study or baseline from the exported mock.

## Verification and decisions

- Backend: services/backend/.venv/bin/python -m pytest services/backend/tests/unit -q. Run relevant E-017 and E-021 tests against a disposable migrated database, with no paid traffic.
- Web: pnpm --filter @anvil/web check, production build, and isolated browser smoke. Render the standard and detailed PDFs and verify page count and representative cases.
- **Failed cases only** means unsuccessful attempted model episodes as defined above. The default standard PDF is automatic. The search interprets supported patterns locally and exposes its interpretation.
- The owner approved this local build scope. Deployment and paid runs have separate approval requirements.
