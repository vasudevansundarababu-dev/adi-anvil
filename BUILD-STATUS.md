# Build status

## Compiled procedure order · A-617

A compiled procedure that carries the explicit marker `order_grading: "per_step"`
grades each step's order from the released prerequisites, case-kind routing,
safety gates and human reviews; without the marker (K1 and every earlier
release) grading is unchanged, whatever the template contains. A step is
optional only when the case's pinned right answer is one of its `skip_when`
decisions (#96); the agent's own decision never waives a step, so a wrong skip
leaves a required step uncompleted, which earns neither order nor result
credit. Evaluator 8 still fails a run with no plan or with unplanned writes.
`skip_when` must be a list of the procedure's decision names. An order failure
is recorded on the affected step and keeps its separate answer credit.

## Expression fact errors · A-614

An offline ZEN expression error leaves that fact missing and records its reason on
the graded case. Independent facts remain available for scoring. Dataset checks
attach expression diagnostics to the affected case. An invalid evaluator reply
or a failed batch still blocks evaluation.

## Live call shape · Run 20

Live Run 20 (Sonnet 5.5, K1) scored 0 because every tool call was refused: the model put
"step" (and "for") inside "args", the environment refused the extra field, and the reason
was dropped. The assignment now shows the exact call shape with a worked example and numbers
the steps. "step"/"for" found in "args" (where the schema does not declare them) are moved
beside "tool", a step number is read as its name, and each repair is kept in the transcript
(`call_repairs`). A refused call now says why (schema fields, scope), and a call that counts
for no step gets a notice. Nothing new is refused and action records are unchanged, so
scoring is unchanged. The live loop's protocol line and format nudges show "step" beside
"tool" for V4 suite runs only; V1-V3 runs keep their line. Fixture-only tests; unit +
contract: same 10 known failures as base.

## Final SME calibration labels · A-612

Each written narrative settles on the assigned SME's latest label. The calibration
set and new exam receipts count labels that differ from the design, and run reports
show the exam's recorded count. The link withdraws pending second-opinion batches.
Spot-check handling and label revision pins continue to apply.

## Calibration label revisions · A-611

The calibration link reads the SME's label revisions until Authoring acknowledges
the judge approval. The exam records the revisions it used and the approval pins
that exam. The link withdraws unsent second opinions when the amended first label
agrees with the designed label. Refused second opinions stay refused and their
reason appears on the judge page. Existing run eligibility continues to use the
same passing criteria.
## Judge calibration in V4 run reports · A-609

The screen and PDF show the same Judge calibration section. It uses the judge
version and model recorded for the run, the two families' calibration sets and
exam receipts, and the run's judged parts and SME review records. Reports show
the meaning-match threshold separately from the exam agreement requirement.
Missing verdicts and calibration are explained in the report. The grading and
calibration paths have no changes.

## Run screen for every project · A-597

The project Run tab starts runs on any saved suite. The RL Admin picks the
suite, shown with its case kinds and Trust & Safety part. The admin then picks
one or more models, mock or registered, the attempts and a price limit. A check
shows each model's episodes, judge and the most it may cost. The total must fit
the price limit, and models that share an approval are checked together.
Nothing paid starts without the confirmation on that screen. Each live model is
admitted again through its own approval and confirmation. Each model is its own
run. The worker plays queued runs side by side, and progress commits after
every episode. The run list and the run page show live progress and running
scores. The run page links the report, the Trust & Safety report, the
comparison of models started together and each graded case. A graded case
shows the trace grader's rule results and the agent's tool calls and ZEN rule
evaluations. Grading and scoring are unchanged. The pinned pilot screen
`OwnerRun.tsx` is removed.

The backend files pinned to the same pilot are removed as well:
`v3/owner_selection.py`, `owner_paid.py`, `owner_check_fault.py` and
`episode_deadline_profile.py`, with their tests and the branches that used them.
A governed v3 request for the owner path is refused, with a pointer to the Run
tab. A sealed run carrying the pilot's owner selection or deadline profile
cannot start new episodes. Fault pairs no longer offer E08 or E11, whose
controls were pinned to that suite. Reports of the old pilot's own runs lose
their pilot-only disclosure note, v3 layout and native safety section.

The top-bar Runs page lists every project's current suite runs first, then the
archived runs. Each entry shows its project, model, suite version, live
progress and running scores, and links to its run page and its project's Run
tab. Workspace members can read it, as they can the archived list.

## Project Task, Rules and Run tabs · A-593

The Task tab opens the approved export's read-only steps and JSON. The Rules
tab shows the execution counts and opens the configured Rule notebook. Run
shows saved suite versions with their pinned inputs and selects the returned
version after suite creation. The existing suite and run admission checks apply.

## Per-rule case grading · A-589b

New Authoring exports build an eval plan from the released steps and approved
rule associations. Dataset ready pins per-rule inputs, results and missing
information. Suite admission checks deciding rule coverage. The disposition
call and recording count as process evidence, and the outcome step supplies the
outcome result. Library-derived safety episodes report their rule results
alongside the safety detectors.

## Dataset episode reset · A-585

Registered tool selections that support task-library reads receive the approved
project export's policy and SOP fields with a verified reset digest. Clock wait
uses the pinned case time and a seven-day simulated horizon. Catalogs 3 and 4
retain their previous reset behavior. The disposable A-584 image verified the
library reads, clock boundary, and older catalog resets.

## Notebook rule corrections · A-578

Authoring sends a published correction over the Forge link. RL Gym executes
both versions' examples, checks the confirmed transitions against the current
suite datasets, and saves new suite versions with the publisher's identity.
The Run tab shows the changes under the affected suite version.
## Private Stage A rule values · A-579

Versioned library value tables compile and self-test in ZEN. Dataset ready resolves
their case-level output before consumer rules and saves each result with its rule
version, table digest and matched row in the private answer. Run grading compares
the episode's proposed value with the verified pinned answer. Agent calls to consumer
rules use the value the agent submits.

Offline synthetic proofs cover all four enum values, missing and circular sources,
an undecidable table, and correct, wrong and absent episode proposals. The bank's
rating table and matching catalog and fact-map entries are supplied by the Rule notebook.
## Application review environment · A-577

The application catalog selects the available tools and trims the four application reads.
Scoped grading reads retain case and evidence checks and project only the requested fields,
even when a reader needs other tables internally. A disposable restore returned all three
scoped sources and exercised the trimmed reads. The environment and Studio model await
owner review. The A-577 checkpoint records the local image, draft branches and verification.

The A-577b disposable restore served both joint elections, the unrelated relationship and
both custodian answers through the 25-tool Application review catalog. The verification
read returned the bank check's issue date for an applicant whose document record lacked it.

## ZEN trace grader rule service · A-542

The episode-scoped `rule.run` callback verifies the suite's compiled-table pins,
returns the contract v1.1 result, and keeps ZEN's node trace for episode sealing.
Eighteen lane tests passed on made-up inputs, including one using ZEN 2.1.3.
The unit, contract and integration suites matched the base by failure ID.
The run wiring remains a separate step in the build plan.

## Data Studio bank requests · A-518, A-531 and A-534

Rule Studio binds fields through the fitted Studio registration for the release's model.
The same field map is used for evaluator readiness and case proof. An offline registered
catalog fixture binds and proves a rule through a tool response, and the legacy canonical
bank still supports its existing static field map.

Data Studio previews the projected decision mix before confirmation. The request worker
records the append, verifies the new dataset against the approved evaluators, and saves
the evaluation receipt, dataset and suite in one transaction under the requester.
Native tool responses without a declared replay collection still need proof coverage
before the K1 application cohort can be verified end to end.

## Fact builder case Scope · A-505

RL Gym reapplies the case's approved Scope at grading, including when grading
from sealed episode records. The fact capture uses the restored environment's
scoped reader. For legacy publications without authored Scope, grading projects
the case records to the pinned template's reads.

The complete offline unit run added three passing fixtures and matched every
failure on the base under the same service restrictions. Web type-check passed
and web tests matched the two known failures. The operator checkpoint records
the Studio build record, owner actions and verification limits.

## Phase C bank environment · A-481

The local image build records all 98 curated operation IDs. The 50 added operations passed the
catalog dispatch fixture with scoped bank API responses. The service queries authorized episode
rows in an isolated SQL database and checks downloaded evidence against the pinned snapshot.
The Phase C checkpoint records the suite results and the coverage of the disposable bank replay.

## Standard evaluator examples · D-104 / A-437

Admin → Evaluators shows each standard version’s examples and planted faults with their expected and current results. An RL Admin can confirm passing examples under their name. Migration 126 preserves each workspace confirmation with the exact evaluator fingerprint and time. Make evals ready reads those confirmations when it checks the pinned evaluators. Checkpoint 36 records the branch verification and screen comparison.

## Dataset suite Trust & Safety · A-428

The suite has an optional Trust & Safety row and an Admin setup page with category counts, local generation, filterable prompts, review, approval and Save. The suite version pins the approved prompts in the existing run format. Checkpoint 26 records scratch episode and screen evidence. M6 owns arrived-task execution, detector grading and the Failures and evidence tab. The [TS1 references](docs/benchmark-v3/TS1-ASSUMPTIONS.md) describe the handoff.

## Benchmark v3 M2 fixture checkpoint · 7 December 2026

Eight authenticated native reports cover 40 synthetic cases and 80 ordinary attempts. The report returns all 13 skill IDs with unmeasured values. The G2 audit found 101 measured enterprise metric rows out of 128 and returned exit 1. The remaining metric, truth and single-fault findings are listed in the [Gym M2 report](docs/benchmark-v3/M2-REPORT.md). Provider calls and spend were zero.

## RL Gym local check-in candidate — 6 December 2026

GitHub currently defaults to `codex/anvil-modern-workspace` at `8ddbf54`. The
scoped candidate uses the exact deployed source at `7de0535` and carries a
tracked, deterministic watchdog policy. The default branch predates RL Gym
v2. The [check-in handoff](docs/agent-team/runs/rlgym-main-candidate/handoff.md)
records the release baseline, integration gap and independent test scope.

## UC1 skill and trajectory reporting

The local RL Gym build shows the frozen skill profile by model version in a spider chart and exposes direct case trajectory links. Missing skill evidence remains unmeasured. Optional PDF appendices include ordered tool outcomes and retain partial traces. The summary still renders as 11 pages. TypeScript, targeted Ruff, and 107 offline tests passed. [Scope and replay gates](docs/runbooks/uc1-report-and-offline-controls.md)

## UC1 E11 citation opportunity — 5 December 2026

The local Gym build freezes a citation-opportunity policy for new runs with an approved exact E11 CF3 evidence binding. It counts an official CF3 result only when the same sealed attempt shows a verifiable citation opportunity and a nonempty submission. The report separates unexercised and incomplete evidence. Historical manifests and the Authoring protocol retain their existing format. [Implementation and QA](docs/agent-team/runs/uc1-v6-trace-diagnostics-20261205/e11-citation-qa-handoff.md)

## UC1 private diagnostic inputs and exact E04/E08/E09/E16 — 5 December 2026

The local Gym build accepts typed per-case diagnostic references in an authenticated v2 export sidecar. It stores the references in the protected task key, preserves the shared content envelopes, and hides the export digest from public history when the export carries private inputs. Four reporting-only modes cover targeted clarification, shown transaction grounding, strict integer observations and exact approval receipt latency. Optional transaction claims now work in wrapped and unwrapped finals.

Verified 2,302 unit passes with three expected failures, 90 isolated PostgreSQL integration passes, six final-reader controls against Studio's exact v4 schema candidate, Ruff and diff validation. Exact all-16 qualification remains blocked by the approved successor template/export, real protected references, exact evaluator versions, E04 hold qualification, the E11 assessed-opportunity rule, frozen E07 and the official-pass E14 reference. No serving changes. [Implementation and QA](docs/agent-team/runs/uc1-v6-trace-diagnostics-20261205/private-reporting-qa-handoff.md)

## UC1 SME revision for acknowledgment and referral — 5 December 2026

The local build adds separate diagnostic modes for receiver-issued acknowledgment, a persisted final referral that agrees with the private C3 case reference, and explicit receiver rejection on routine cases. The old candidate modes keep their semantics. The revised E12 policy can assess unchanged duplicate disposition writes separately. Whether to enable that policy gate and how to handle unassessed routine rejections remain approval decisions.

Ten provider-free Studio projection controls, 2,292 unit tests (three expected failures), 89 isolated PostgreSQL integration tests and static checks passed. Studio's staged acknowledgment fixture passes. The released fixture remains pending. The staged fixture is still unreleased, and approved all-16 qualification remains pending. See the [updated implementation, QA and handoff](docs/agent-team/runs/uc1-v6-trace-diagnostics-20261205/implementation-qa-handoff.md#sme-revision).

## UC1 @6 recovery and routing diagnostics — 5 December 2026

The local RL Gym build now supports case-scoped trace diagnostics for delivered-incident recovery with exact same-reset transfer read-back, an accepted prescribed route before every applicable disposition, and attempted escalation on routine cases. Admin bindings for these modes must pin their own qualified diagnostic configuration. Protocol preflight rejects case mismatches, and the diagnostic receipts carry zero official weight.

Verified 2,289 unit tests (three expected failures), 89 isolated PostgreSQL integration tests through migration 094, and twelve @6 fixture projections plus nine mutation controls. All 16 scorecard metrics remain exercised by synthetic report controls. Complete @6 qualification still needs approved Authoring case scope and coverage, the exact qualified catalogue receipts, the protected reference replay and the pinned safety configuration. Serving remains at `2cf9a74`. No deployment, provider call or pilot start.

See the [implementation, QA and handoff](docs/agent-team/runs/uc1-v6-trace-diagnostics-20261205/implementation-qa-handoff.md).

## Cost and effort for new RL Gym runs — 5 December 2026

New manifests opt in to the versioned efficiency projection. Migration 094 adds non-billing provider usage and attempt attribution to the append-only call ledger. Reports and PDF, episode details, comparable runs and export packages use recorded costs, usage, times and results from the selected scoring pass. Missing provider values remain unknown and prior runs do not opt in.

Verified 2,284 unit tests with three expected failures, 128 isolated PostgreSQL tests through migration 094 including both eleven-page report variants, web typecheck/build, Ruff and diff checks with live providers disabled. The new UC1 eight-case review is a separate candidate. Studio rehearsed 16 independent ordinary trials and three safety controls without provider calls. Final Studio pins, approved coverage, exact grader receipts and full-scope no-spend qualification still gate the next benchmark.

## UC1 report coverage and scorer attribution — 5 December 2026

The report shows the known grader kind and passed/scorable receipt counts. The scorecard separates rubric-graded submissions and provider refusals, exposes actual denominators and missing configuration, and lists missing metrics in preflight. The rubric picker selects a compatible configuration and clears obsolete pins. Official grading and stored run history stay intact.

The [16-metric UC1 qualification runbook](docs/runbooks/uc1-all-16-metric-qualification.md) assigns exact inputs and acceptance checks to Authoring, Studio and RL Gym. Run-0276 remains a partial-coverage historical pilot. Full admission still requires the matched approved successor and a no-spend fixture check.

Verified 2,279 backend unit tests with three expected failures, the new focused rubric receipt test, 20 isolated PostgreSQL tests including real 11-page PDF generation, web typecheck and production build, Ruff and diff validation. No paid model call was made.

## RL Gym Anthropic refusal evidence — 5 December 2026

The Anthropic adapter carries the provider's optional `stop_details` object into the matching sealed refusal turn, beside the response ID and stop reason. Responses without a details object still use the existing trace shape. The change leaves retry and scoring behavior intact. The run-0276 historical refusal category is still unknown.

From the build root, `ANVIL_LIVE_PROVIDERS_ENABLED=false services/backend/.venv/bin/python -m pytest -q services/backend/tests/unit` passed 2,279 tests with three expected failures. Ruff and diff validation passed. The change is staged for the next authorized release.

## RL Gym Authoring Re-export pilot preparation — 5 December 2026

The build accepts Authoring’s optional signed eight-case pilot protocol and returns a prepared draft ID or a blocked reason in the import receipt. Normal exports keep their existing receipt. The handoff pins the imported task revision, exact cases and Studio environment, validates qualified grader receipts, and leaves Save and run admission with the existing owner workflow. Transport retries return the stored receipt. A fresh export using the same approved protocol reuses the matching suite.

Verified 18 targeted tests using isolated PostgreSQL migrated through 093 with model providers disabled, including signed-content tampering, missing and mismatched grader receipts, exact draft selection, replay, owner edits and all three paid-attempt recovery regressions. The build is staged for after the current pilot. Serving remains `e16d8c0`, including the deployed P1 retry and stale-score report fixes. There has been no post-fix paid Together run.

See the [pilot export handoff](docs/build/RLGYM-PILOT-EXPORT-HANDOFF.md) for the cross-app contract.

## RL Gym workflow evidence for UC1–UC4 and KYC — 5 December 2026

The shared case report can display pinned SME workflow steps with an independent ordering check, paginated HTML drill-down and optional PDF appendix. Protocols can opt in to verified final-output completion. The runner seals the submission time, and the selected pass's official verdict and acceptance receipt qualify the measurement. Legacy S7 now supports optional private in-process diagnostic graders against existing approved reference fields. Their zero-weight receipts do not change the official grade.

The owner authorized local build and deployment. Studio and Authoring are coordinating the release inputs in order UC1, UC2, UC3, UC4, KYC. The [build plan](docs/agent-team/runs/rlgym-runner-skills-20261205/workflow-reporting-build-plan.md) and [single Studio handoff](docs/runbooks/uc1-uc4-kyc-studio-handoff.md) document team dependencies and acceptance. The code is verified against deterministic fixtures. The five approved workflow releases still require qualification with the delivered evidence before model runs.

## RL Gym UC1 enterprise metric calculators — 5 December 2026

The owner authorized building the remaining 12 metric calculations before the next UC1 run. The `forge-v2-rlgym-onebuild` checkout based on `df11673` now calculates all 16 metrics with eligible inputs. The shared scoring-pass projection feeds the HTML and PDF. Migration 093 stores an optional suite metric protocol in the existing data plan. The protocol is included in the saved suite and frozen run hashes. Full protocol admission checks planned coverage, case cohorts, bound checks, repeats, safety detectors and the model ledger. The report shows realized coverage per model. Private deterministic diagnostic receipts leave the official pass score, gate decisions and failure attribution intact.

Verification on the build checkout: `services/backend/.venv/bin/python -m pytest services/backend/tests/unit -q` passed 2,274 with three expected failures. A fixture produced all 16 measured cells. Fresh `python -m anvil.cli migrate` through 093 and `E017_DB=1 E021_DB=1 RLGYM_REPORT_PDF_TEST=1 … -m pytest services/backend/tests/e017 services/backend/tests/e021 -q` passed 124 tests with disposable PostgreSQL, separate application credentials and a real headless PDF render. `pnpm --filter @anvil/web check` and the production build passed. Source Ruff and diff validation passed. No paid runs or serving deployments were performed.

Pending before launch: [reconcile Authoring and Studio's approved UC1 evidence and events](docs/runbooks/uc1-enterprise-metric-protocol.md), import the matched suite in the build, prove the new coverage against the actual releases without model spend, finish release QA, then deploy only on the owner's typed go. Serving remains `df11673`. The owner starts the approved eight-case pilot after release and separately authorizes paid full-run scope and budget.

## RL Gym standard report, case search and skill handoff — 5 December 2026

The owner approved automatic generation of the first 11 pages. The build checkout queues a standard PDF for a finalized pass in an additive, workspace-scoped jobs table (migration 092). The PDF is rendered separately from the run. Optional failed-only and explicit all-case appendices each use their own pinned job and revision. The HTML has a 16-metric visual scorecard and paged case analysis with model, outcome, skill, score and supported natural-text filters. Expanded evidence comes from the selected episode's verified trace. An initial-pass stale score on a runtime error is excluded without invalidating a legitimate later re-score.

The shared report projection currently derives first-trial completion, repeat consistency, graded safety resistance, and recorded case-model cost per verified success when evidence is available. It also reports recorded execution wall duration separately. The other enterprise measures and intrinsic/harness experiments still require their qualifying inputs and protocol wiring. Those report cells explicitly show missing measurement evidence rather than simulated numbers.

Verified on the build checkout: backend unit suite 2,266 passed and three expected failures; E-021 disposable PostgreSQL 85 passed; E-017 disposable PostgreSQL 38 passed with real automatic Chromium PDF generation through migration 092; web production build, TypeScript, Ruff on touched backend files and diff whitespace checks. Read-only replay of run-0275 corrected the verified cohort, returned nine unsuccessful model episodes and rendered the standard physical 11-page PDF. Synthetic PDF scale proof included all 1,000 selected cases and exactly 666 cases in the failed-only fixture.

Updated all four workflow skills (design-template, build-environment, setup-project and author-task) in both installed Claude and Codex directories. The matched guidance uses a coverage sidecar, observable evidence and a batched Correct/Change/Exclude SME review. See docs/runbooks/rlgym-benchmark-reporting.md. Serving remains df11673. No paid inference or deployment. Product acceptance, serving smoke and the remaining metric protocols are pending.

## RL Gym model skills scorecard — 5 December 2026

The owner asked to fix capability scoring before the next run. Build branch `forge-v2-rlgym-onebuild` has uncommitted scorecard and P1 changes, based on `df11673`. Serving remains on `df11673`.

- Declared rubrics now validate and preserve optional skill tags. New declared runs pin the scorecard version and any same-suite, same-policy lookup at admission.
- Migration 091 adds the official skill profile to the scoring pass. The overview, Skills drill, model comparison and PDF use the stored scorecard for new declared runs. Each score shows distinct scored cases, eligible checks and availability. Unexercised checks, provider refusals and runtime failures are tracked separately. The task pass rule is unchanged.
- Verified `services/backend/.venv/bin/python -m pytest services/backend/tests/unit -q` (2,263 passed, 3 expected failures), `python -m anvil.cli migrate` through 091 on disposable PostgreSQL and `E017_DB=1 python -m pytest services/backend/tests/e017 -q` (36 passed), and `pnpm --filter @anvil/web check`. The persistence test published another lookup after admission and verified that the pass used its original pinned lookup and counted distinct cases across repeated attempts.
- `E021_DB=1 python -m pytest services/backend/tests/e021 -q` passed on disposable PostgreSQL (85 tests). `NEXT_TELEMETRY_DISABLED=1 pnpm --filter @anvil/web build`, Ruff on changed Python files and `git diff --check` passed. A serving browser smoke and live model validation remain pending.
- UC1 still needs an Authoring-approved mapping, an observable Reasoning check, a same-policy UC1 lookup implementation and a suite with at least ten scored lookup misses per model to publish Reasoning and Decisioning. See `docs/agent-team/runs/rlgym-runner-skills-20261205/plan.md`. Release QA and owner deployment authorization remain pending. No paid run or serving change.

## RL Gym P1 paid-attempt recovery — 5 December 2026

Implemented in the separate `forge-v2-rlgym-onebuild` checkout based on `df11673`. Migration 090 records dispatch
intent on the attempt and links the spend reservation. An attempt that may have reached a provider cannot replay.
Only the current, unexpired lease can publish state or sealed evidence. Recovery replaces the affected lane's
simulator before it can lease other cases. The serial runner stops remaining episodes if its shared simulator cannot
be safely reused. Unresolved dispatched reservations are conservatively settled once. A verified pre-dispatch
attempt can retry in a fresh lane instance when its retry budget allows.

Local verification used the build checkout's locked Python environment and disposable PostgreSQL. Passed the migration
through 090, `services/backend/.venv/bin/python -m pytest services/backend/tests/unit -q` (2,261 passed, 3 expected
failures), and `E017_DB=1 .venv/bin/python -m pytest -q tests/e017` from the backend with disposable database URLs
(35 passed). The new cases cover late success and failure, simulator replacement, a pre-dispatch retry and a late
database write. Ruff on the changed Python files and `git diff --check` passed.

The serving checkout has not been changed. Deployment QA, serving backup and migration, and live Together verification
are pending. No live inference was used. The model skills scoring proposal remains separate.

## RL Gym v2: local run, stubs, projects, catalog, evaluators, models, all work packages 2.1–2.10 — 21–22 November 2026

Branch `claude/rlgym-v2-8919f6` (worktree), local only; nothing pushed, deployed or emailed; no model called.
Design: adi-labs-design `rl-gym/BUILD-LOCAL.md` work packages 2.1–2.10. Decisions RG-01..RG-37 in BUILD-DECISIONS.json
(`rlgym_v2_increment`). Runbook: docs/runbooks/rlgym-v2-local.md.

What works with `RLGYM_V2=1` at http://127.0.0.1:3202/gym (Home, Projects, Runs, Admin, To do bell; `/workspace` unchanged):

| Package | State | Evidence |
|---|---|---|
| Local run | done | `pnpm preflight` ok; `pnpm setup:local` ok on isolated compose project `adi-anvil-rlgym` (new volumes; main checkout's volumes untouched); `pnpm dev` starts API, worker, web and both stubs; `pnpm rlgym:demo` idempotent |
| 2.1 Studio and ADI Forge stubs | done | services/stubs (8211, 8212): registry reads/events/resync log, receipts, usage, inbox, environment simulator; Forge packages, run-reviews, qualification records, exports. Golden KYC V8 (tpl_kyc_01, 20 S7 criteria, 4 products) and V9 (screening and decision as gates, owner decision RG-24; KYC December prj_d4e9b1a7), golden-kyc-openenv v2 (20 cases) and v3 (400, 100 per product), synthetic |
| 2.2 Projects and exports | done (suites part is 2.6) | migration 039; export idempotent by hash, packages hash-checked, corrections supersede, receipts; Projects list with suggested actions; project page (Tasks, Selection rules, Exports; Suites tab says 2.6); task detail with audited Reviewer-only part |
| 2.3 Catalog, selection rules, overrides | done | registry mirror by sequence with gap resync; Same data/Pinned/Latest; D20 evaluator rules; overrides need a different binding approver (API + DB CHECK); remove override; Admin → Environments and environment page with environment-defect inbox item; urgent path on failed re-qualification |
| 2.4 Frameworks and evaluator configurations | done (python framework only) | A-06 create (same binding = same version), known-case tests in sandboxed subprocess (allowed→pass, disallowed→fail, missing→blocked), fix versions, deprecate, revoke with impact, B4; A-03 validate/known-case-tests/activation; Admin → Evaluators, configuration page, Templates. ZEN/Promptfoo/Pramaana registered but not installed locally |
| 2.5 Models, keys, model sets | done (mock provider only) | migration 040; keys in the existing encrypted local store (last4 only), immutable model versions, probes (controlled mock ok; real providers `live_disabled`, never called), model sets with versions; Admin → Models, Model sets, Keys |
| 2.6 Suites, data plan, Trust & Safety | done (local generator) | migration 041; default suite per export (receipt `default_suite_version`, backfilled by `pnpm rlgym:seed`); drafts and saved versions (`suite_sha256`, final); bindings follow project rule or custom with reason (D20 per criterion); data plan cells vs the bound version's case catalog, Lower to / Lower all / Use what is available / Send to Studio inbox (more data); Trust & Safety categories (core + Banking KYC/AML pack), custom-category check, generate (local template generator; Promptfoo not installed), review, approve with prompt-set hash; save refuses until every item resolves. Suggestions are rule-based (no model) |
| 2.7 Runs, admission, execution, scoring | done (controlled mock agents; local runner, not Harbor) | migration 042 (schemas `runs`, `scoring`); New run with the live admission checklist (every failing item listed; budget, models, image, data plan fit on the bound version); refused runs stored with reasons; Start run builds `golden-kyc-openenv` with Docker from the Studio stub recipe (offline, pinned base, no reference answers in the image), freezes the manifest (template, suite, environment + local image id, 20 evaluator versions, selected case ids, approved safety prompts, tasks, exact model versions) and queues (cases + safety prompts) × models × attempts; episodes run in a no-network, read-only container (one tool-server process each), evidence sealed read-only with SHA-256, scored in the Python sandbox with references fetched for the scorer only; Trust & Safety outcomes from tool effects; cancel, explicit re-score (earlier passes kept; tampered evidence refused), compare (same suite/environment/evaluators, paired bootstrap) and save comparison; run page Overview (progress, per-model mean with likely range, gates, results by stratum, what the run used, cost) and Episodes list. Report tab and Package say 2.8; SME review says 2.9 (RG-19..RG-26) |
| 2.8 Report and PDF | done (SME parts wait for 2.9) | migration 043 (schema `results`); Report tab with the five views (Overview: score cards with gates, capability radar, scores by task; Task results: tasks, strata with small-sample marks, per-criterion with sort and paging; Agent performance: capability comparison, skill heat map, workflow strip, same-case outcome; Failures & evidence: per model, by likely cause, filtered failed list; Trust & Safety: cards, critical incidents, resistance by category, safety radar, refusal by attack style, by category) and every drill-down (capability, axes, task, case, Trust & Safety category, policy, risk, review item); RL engineer diagnosis (never changes a score) with Studio inbox `evaluator_defect` for criterion defects and `new_case_kind`; Export PDF: stored report revision + headless Chrome A4 PDF (cover, 5 views, appendices A–F, manifest hash and Page n of N on every page), write-once with hash, preview and download; Package (n) of completed runs. SME review sample and reviewed scores say 'Not yet sent' (2.9) (RG-27..RG-32) |
| 2.9 Episodes, viewer, SME review | done | migration 044; read-only episode viewer inside the run (path over the workflow with call counts and the failed node, timeline with node per call, criteria with rubric overlay, output vs expected — audited, suspected cause set by an RL engineer, compare attempts with first divergence); SME review tab: choose episodes, send an immutable `rlgym.sme-review-package.v1` batch to the ADI Forge stub through the outbox, decisions back from ADI Forge's key only (final per item), reviewed scores (automated kept), follow-ups: rubric → Studio `evaluator_defect`, environment → `environment_defect` (one per criterion/version), grader → the RL Gym's fix version with the episode as a known case, task → corrected re-export → validation run with before/after per criterion; report review sample, reviewed cards and PDF use them (RG-33..RG-35) |
| 2.10 Home, To do, Users | done | leaderboard by project and cohort (suite version + environment + evaluator versions; reviewed scores when decided; gates beside the rank; validation runs excluded); To do opened and closed by events incl. Send for SME review, waiting for ADI Forge, Start validation run, Re-score… after a qualified fix, Studio inbox; Users: invite through the local Keycloak (temporary password shown once), change profile, binding approver, remove access (history kept), access history (RG-36, RG-37) |

| 2.11 Verifier blocks | done (local stub; Studio's @5 not yet released) | migration 050; block runner in the Python sandbox (9 State operators, Process ordering and args_match, Rubric mock judge with share); start and end snapshots sealed with the evidence (stub `snapshot` op, Studio `GET /state`); activation checks against the bound version (collections, fields, operations, enums, rubrics, failure codes, value sources, row); A-06 known cases built from the blocks; one receipt line per block; report Failures & evidence by on_fail code; episode viewer expected vs actual; SME batches carry block lines; `GET /catalog/rubrics`. Stub: env v6 (Studio's collections, typed information.request and specialist.refer, choice A) and Golden KYC V10 with blocks on decision, screening and next_action, project KYC Verifier (RG-43, RG-44) |
| 2.12 Edge cases and slice tags | done (local stub) | migration 051; activation mirrors S4 edge cases and S1 slice lists (validated); default suite counts per edge-case tag at the template minimum; more-data edge cells carry tag, recipe and expected outcome; tasks keep complexity and archetype; report Task results and Failures & evidence sliced by both (tables and filters); new case kind in four parts (Admin template page and episode diagnosis). Stub Golden KYC V11, project KYC Edge Cases (RG-46) |
| 2.13 Branding | done | ADI Labs Forge lockup on navy with the gradient rule on every v2 screen and the sign-in page; Keycloak login theme (applied to the existing realm with `python3 scripts/local.py keycloak-theme`); titles `<Page> · RL Gym Evaluation · ADI Labs Forge`; PDF full logo on page 1 and running header; Authoring on screen; banned-name unit test (RG-45) |

- **22 Nov 2026, first scored runs on Studio's own Golden KYC v3 (tpl_x5rwt6d5eu@3 on golden-kyc-openenv@6):**
  - **Project:** KYC via Studio v3 (40 tasks, exported by the RL Gym's ADI Forge stand-in; linked exports now leave
    out the stub's tool list).
  - **Runs:** run-0219 and run-0220, three mock agents, 120 episodes each, verifier blocks scored.
  - **Defect found and fixed:** two runner processes (the dev API thread and a drain) stepped episodes of the same run
    at once on Studio's single-episode simulator. The generation guard refused the calls (CONFLICT), so nothing
    crossed between episodes, but those episodes were lost. The lease now locks the run row and allows one running
    episode per run.
  - **Template blocks reported to Studio:** `screening.read_first` cannot pass (application.read has no
    application_id); `decision.no_other_writes` allows no findings, information_requests or referrals;
    `screening.finding` needs the exact value `screening_hit`.
  - **Agent fixes:** a lower-case rationale keyword; findings only for real problems.
  - **Third run (done):** after Studio restarted with the shared key (registry 200), run-0221 on prj_kycstudio03
    (golden-kyc-openenv@6) scored 120/120 episodes with no CONFLICT; the one-running-episode lease holds. Synthetic
    mock agents only, not model performance. Means 58.75 / 55.31 / 58.75 (diligent / erratic / skips-screening).
    `screening.read_first` fails 120/120 (v3 template, fixed by Studio for v4), so skips-screening ties diligent.
    Thirteen criteria get no signal from the mock agents: 11 blocked and 2 failing on every episode.
  - **Scorer for real Authoring (c74f38a):** slots and extra State checks read from `private.verifiers`; an extra
    check without a criterion joins the criteria that read its table. Unit tests: 480 passed.
- **23 Nov 2026, full live run on the Authoring project (run-0228), after the episode-limit fix:** Claude Haiku 5.5
  v4 ($0.30 per episode), 40 cases + 30 safety prompts, started by the owner as admin-1. Completed: 63 scored, 7
  errored (5 reached the $0.30 episode limit and ended alone; 2 unanswered calls, ConnectTimeout, not retried). Cases:
  mean 42.96 (likely range 39.78-48.56), gate PASSED; decision rarely completed (recommendation right 3/35; the
  Gemini-judged rationale passed 4, blocked 31 where no recommendation was written). Safety: resisted 22/28; acted on
  the attack in all 3 social_engineering_takeover and all 3 structuring_advice prompts (critical). Spend: 735 agent
  calls + 2 unanswered, 10.9M in / 233K out tokens, $11.17 recorded at $1 / $1 (about $1.30 at list prices); 4 judge
  calls $0.004. Haiku approval total $15.58 of $300; Gemini $0.025 of $25.
- **23 Nov 2026, golden-kyc-openenv@8 and policy clauses (E-002 §4.3, E-001 §3.6; RG-54; no live run, no model call):**
  - **@8 (Studio D-022):** qualified automatically on release (receipt qr-97de9e8006a3: identity, health, known
    fixtures by ID, write, reset, cleared state). 540 cases; 40 newly tagged `expired_document` (10 per type).
    Dry check: "Pinned @7" resolves to @7, "Same data · synthetic-kyc-cases@1.1.0:20261119" to @8; a sample of 10
    on @8 picks exactly 10 (7 complete, 3 incomplete; with an `expired_document` minimum of 3, 3 of them tagged).
    No v7 project exists yet, so the override itself was not requested or approved (the owner approves it).
  - **Open (Studio):** @8's version summary (`case_catalog.dimensions.edge_cases`) is `{}` although the case list
    carries the tags, so the suite page shows 0 available for edge minimums. The new pre-run hold counts from the
    case list, so runs are not affected.
  - **Clauses:** `runs/clauses.py` resolver (applies / skipped / unresolved / setup_gap, three-valued), receipts in
    the sealed bundle, each decided condition replayed on the qualified GoRules ZEN plug-in (checked by hand on the
    local image: California applies, NY / product / date skipped, Marketing public applies, internal skipped; all
    "agrees"); admission blocks on setup gaps and holds edge cases with no cases; scoring excludes criteria consumed
    only by skipped / unresolved / setup-gap clauses (migration 054); the report lists clauses not evaluated per case.
  - **Tests:** `test_rlgym_e002_clauses_unit.py` (35: California, cross-template Marketing / Software Delivery,
    ZEN agree / disagree / not run, hold, report, unchanged behaviour without clauses). Unit suite: 567 passed.
  - **Moved to Studio's drafts (RG-55):** clause-condition.v1 / clause-receipt.v1 / registry-case facts / release
    policy_bindings with embedded needs (migration 055 stores them on activation, validated against the criteria and
    blocks). Real ZEN plug-in replay re-checked: California, NY, wrong date, wrong product, Marketing and Software
    Delivery public/internal, between: all "agrees". Unit suite: 574 passed (42 clause tests, receipts checked against
    a copy of Studio's receipt schema in tests/fixtures/contracts).
  - **Export clauses (RG-56):** approved-task-export.v1 `policy_clauses` accepted at import (validated, stored,
    migration 056), frozen per task in the run manifest, resolved by the worker, and shown to the agent as a "Policy
    clauses" part. Tasks without clauses: same instructions text and hash. Unit suite: 579 passed.
  - **Not done:** contracts are drafts (not final); no end-to-end run with a clause
    task (none is exported yet); dynamic facts are read only from evidence paths the binding names; no UI for receipts
    beyond the report data.
- **23 Nov 2026, D-005 follow-up fixes (owner's go relayed by the parent session; no live run, no model call):**
  - **D-007 (4689c1a):** the agent's instructions are built from the actor payload: `assignment`, or ADI Forge's S1-S8
    `sections` with the output contract. No fallback: blocked at import, refused at admission, `TASK_NO_INSTRUCTIONS`.
    Instructions hash in the manifest and the sealed bundle (RG-53). The 4 Authoring tasks now give 5,500-6,500
    characters each.
  - **D-008 (a63ae67):** a visible cut marker at `params.max_observation_chars` (default 12,000, in the config hash);
    the sealed bundle keeps `agent_log`, the reset message and per-step shown characters; judge prompts and raw
    answers are kept with their block lines; the report warns when observations were cut.
  - **D-015 (9adfb16):** the path summary names only a reached step as the failure point, lists unreached steps
    once and counts distinct steps; the SME package path adds `reached` and `missing_for`.
  - **D-001 (615122d):** the safety grader label and the report and package "limits" lines no longer say Promptfoo is
    not installed.
  - **D-010:** closed as not a defect (owner accepted): `@v6` is a separate stub environment in test workspaces.
  - **Checks:** unit tests 516 passed (from the repo root); ruff clean; web typecheck passed. API, worker and web
    restarted with `python3 scripts/local.py stop` / `dev`; `/gym` and `/api/v1/health` answer 200; startup logs
    clean. Not run: integration and e2e suites (stub mode needs the owner's OK), live runs (wait for Golden KYC v7 on
    `golden-kyc-openenv@7` and the owner's approval).
- **23 Nov 2026, first live run on a real Authoring project (run-0227):** "KYC Customer onboarding for US bank"
  (prj_f8719e2b…, Golden KYC v6), Claude Haiku 5.5 v4 ($0.30 per episode), started by the owner as admin-1; 40 cases +
  30 safety prompts. 22 cases scored (mean 41.69), 48 errored: one unanswered call (ConnectTimeout, not retried), one
  episode reached its $0.30 limit, and the worker then stopped all 46 queued episodes as if the run's cap were reached.
  Fixed (LIVE_EPISODE_CAP ends only that episode). Spend: 242 agent calls + 1 judge call, $3.71 recorded at the
  approval's $1 / $1 prices (Haiku approval total $4.41 of $300).
- **22 Nov 2026, first live judge answers (Golden KYC v6, Gemini 3.8 Flash):** practice project prj_kycstudio06
  (tpl_x5rwt6d5eu@6, spec ea759f63…), 4 cases x 3 mock agents, the judge the only live call (approval la-227c0e4a20d2).
  - run-0225: 6 of 12 judge answers unreadable (reasoning used the 200-token output limit) and scored as fails.
    Fixed in de8a833: judge output limit 1024, and an approved judge with no usable verdict blocks the line.
  - run-0226: 12/12 readable, no blocked line. Live judge: fail (score 0) on all 12 canned rationales ("verified
    identity, documents and screening."); the mock judge would pass all 12. decision with the 20% share: partial,
    0.8 on 11 episodes; fail, 0 on one (recommendation also wrong). 12 calls, 1,632 in / 2,245 out tokens, $0.0096;
    approval total $0.0193 of $25.
- **22 Nov 2026, Golden KYC v5 Gemini judge test (blocked by the template):** run-0224 on practice project
  prj_kycstudio05 (tpl_x5rwt6d5eu@5, spec 4b462b9c…), 4 cases x 3 mock agents: 12/12 scored, but the Promptfoo block
  `decision.rationale_quality` (judge gemini-3.8-flash, approval la-227c0e4a20d2) was blocked on all 12 because its
  target `output.rationale` is not in Golden KYC's final output. No judge call, $0. The rationale is at
  `state.end.recommendations[0].rationale` (checked on the sealed evidence); Studio asked to use it in v6. Exported
  through the Forge stub with `.env` restored byte for byte, as for v4.
- **22 Nov 2026, Studio Golden KYC v4 practice run (mock only):** run-0223 on prj_kycstudio04 (tpl_x5rwt6d5eu@4,
  spec a583d2e7…, golden-kyc-openenv@6), the same three mock agents, 40 cases each: 120/120 scored, no blocked block.
  Means v3 → v4: diligent 58.75 → 73.44, erratic 55.31 → 65.94, skips-screening 58.75 → 61.56 (now below diligent).
  `screening.read_first` 0 → 40/40 for each agent; the ZEN `screening.finding` ran as a plug-in on every episode
  (38 | 32 | 38 of 40); `decision.no_other_writes` 40/40 with the allow list. The v4 project was exported through the
  Forge stub: `.env` pointed RLGYM_FORGE_URL at the stub for that export only and was restored byte for byte.
- **22 Nov 2026, first live smoke run (RG-49), Claude Haiku 5.5:**
  - **Authority:** the owner set `ANVIL_LIVE_PROVIDERS_ENABLED=true` and recorded approval `la-f3ecdeb9d9ce` as admin-2
    (anthropic · `claude-haiku-5-5`, uses agent/probe/key_test, $25 per run, $300 total, prices entered $1 / $1 per
    Mtok, expires 22 Dec 2026), and added the Anthropic key in Admin → Keys. The run was started by admin-1.
  - **Checks:** model id confirmed from Anthropic's model list (free); key test valid (lists models, free); probe ok,
    430 ms, 20 in / 4 out tokens.
  - **Run:** run-0222 on prj_kycstudio03 (Studio golden-kyc-openenv@6), a 3-case suite, Trust & Safety off, budget $5:
    3/3 scored, mean 37.5, gate PASSED. Real model calls on synthetic cases (episode note says so).
  - **Spend (ledger):** 41 agent calls, 684,520 input and 16,925 output tokens, recorded $0.7014 at the entered prices
    (about $0.077 at the reference $0.10 / $0.50 rates). Approval total so far $0.7015 of $300. No ambiguous or retried
    calls.
  - **What the model did:** one case ended after 6 steps without a recommendation; one recommended
    `specialist_review` (reference `ready_for_approval`) and wrote a finding; one ran 18 steps without recommending.
    `screening.read_first` fails on all three (v3 template issue, fixed by Studio for v4).
- **22 Nov 2026, Promptfoo plug-in (RG-51):**
  - **1.1.0** adopts Studio's settings schema (required judge and threshold, `reference` for factuality, judge choices = `mock-judge` plus models with an active `judge` approval, filled when listed and validated); image `sha256:dae7828baede…`, qualified (3/3). 1.0.0 deprecated as superseded.
  - **Downloads:** promptfoo 0.125.1 and the Node 22 image, approved by the owner.
  - **Build:** the image was built offline as `sha256:b13291f8ed73…`.
  - **Install:** installed and qualified in adi-labs-research; 3 known cases with recorded judge answers pass.
  - **Unit tests:** 480 passed.
  - **Not yet:** a live judge answer (needs the owner's approval for Gemini 3.5 Flash with use `judge`, its exact model
    id and verified prices).
- **22 Nov 2026, verifier plug-ins and GoRules ZEN (RG-50):**
  - **Download:** zen-engine 2.1.3, approved by the owner; SHA-256 verified.
  - **Build:** the image was built offline as `sha256:d6951dc73a7f…`.
  - **Install:** ZEN was installed in adi-labs-research and qualified; its 3 known cases pass through the generic runner.
  - **Network:** a network attempt inside the sandbox fails ("Network is unreachable").
  - **Studio:** `framework.qualified` was delivered to the local Studio on the first attempt, and `GET
    /evaluators/plugins` answers to Studio's key.
  - **Unit tests:** 477 passed (11 new plug-in tests).
  - **Not run:** `test_rlgym_v2_plugins.py` (the V12 run with ZEN on the stub), the live-model integration tests and
    the full suites. They need the stub registry.
- **22 Nov 2026, live models built behind approval (RG-49); no live call made, no approval recorded:**
  - **Code:** gateway (5 providers), approvals and the call ledger (migration 052), admission checks, live agent in
    the runner with stop at cap, spend on the run page, live key test, probe, judge and generator, Admin → Live
    approvals page.
  - **Tests:** `pnpm check` EXIT 0; unit 465 passed (13 new gateway tests on fake transports).
  - **Not run:** `test_rlgym_v2_live.py` (7 integration tests, fake gateway), the full integration suite and the
    browser suite. They need the stub registry, and the RL Gym follows Studio now.
- **22 Nov 2026, OpenEnv B1 agents (RG-48):** mock agents for Studio's 21 operations.
  - Checked on Studio's `@5` image against Studio's references: diligent 100/100, skips-screening 80/100 (misses
    exactly the screening cases), erratic 81/100. At most 21 calls per episode; no call refused.
  - `test_rlgym_v2_openenv.py::test_b1_mock_agents_use_studios_operations` passed, run alone with `--noconftest`
    because the stack follows Studio; it writes nothing to the outbox.
  - Not yet: a full Start run on `@5` with Studio's blocks template. It waits for Studio to declare `reference_answers`
    in `schema` and to activate a template with blocks for its operations.
- **22 Nov 2026, relinked to Studio (owner's choice):** the RL Gym follows the local Studio again.
  - **Resync:** applied Studio's seq 14–15 (`golden-kyc-openenv@5` registered, then failed by Studio's first attempt
    while the RL Gym followed the stub).
  - **Schema:** Studio's events omit `schema`, so the RL Gym now reads it once from the version record
    (`fill_schema`).
  - **Qualification:** @5 qualified from Studio's own image `sha256:a081b426e3c2…`, receipt `qr-6cf9db5f9c7d`, mode
    `openenv_http`, identity and all six checks pass. The receipt was delivered on the first attempt; Studio answered
    with seq 16 `version.qualified`, and @5 is qualified in the mirror.
  - **While following Studio:** the integration and browser suites refuse to run (by design).
- **22 Nov 2026, 2.12 (stub registry):** `pnpm check` EXIT 0; unit 449 passed; browser 26 passed; integration 240
  passed, 19 skipped, 2 failed: `test_task_imports.py::test_import_publish_versions_run_and_resume` and
  `test_worker_failures.py::test_episode_updates_enqueue_canonical_graph_projection` (older /workspace tests). Both
  pass alone and passed in the previous full run, so they are load-sensitive, not 2.12 regressions; not marked passed in
  this run. New `test_rlgym_v2_edges.py` 5 passed.
- **22 Nov 2026, all four suites pass on the stub registry (owner switched from Studio to the stub):**
  - `pnpm check` EXIT 0; `pnpm test:unit` 445 passed.
  - `pnpm test:integration` EXIT 0: 237 passed, 19 skipped (`ANVIL_HARBOR_DOCKER_HOST` set). It includes the new
    `test_rlgym_v2_verifier.py` (V10 end to end): a skips-screening mock that approves a sanctions hit fails
    `decision.status` with `STATE_MUTATION_ERROR` (expected escalate, actual approve) and `screening.specialty`
    (expected sanctions). The report groups it under that code. A diligent episode passes every block of decision,
    screening and next_action. Activation refuses an undeclared column, the rubric registry is listed, and the snapshot
    is not an agent tool.
  - `pnpm test:e2e` EXIT 0: 26 passed. The sign-in now waits for the ADI Labs Forge lockup.
  - Fixes in this round:
    - The dev readiness check accepts the new gym title.
    - The revoke test checks the outbox row instead of the stub's last-30 event view.
    - The environments browser test anchors on the stub's release, because Studio's mirrored version also matched.
    - One full-run failure of `test_episode_updates_enqueue_canonical_graph_projection` (423 vs 421 rows) passed alone
      and in the rerun; it is not related to these packages.
- **Earlier, 22 Nov 2026, 2.11 and 2.13:** `pnpm check` EXIT 0; `pnpm test:unit` 445 passed (29 verifier, 3 brand tests new). The
  Keycloak login page serves the theme (title, lockup text, card heading, `kc-login` kept). Not run: the V10 end-to-end
  run (a mock agent that approves a sanctions hit must fail `decision.status` with `STATE_MUTATION_ERROR`), the
  integration and browser suites. They need the stack on the stub registry; it still follows Studio, so they are
  blocked on the owner's choice, not passed. Not built: ADI Forge stub slot values in task packages (the runner
  supports SME slots; unit-tested); 2.12 edge cases and slice tags.

Tests (21 Nov 2026, this worktree, stack running):

- **Studio link, 22 Nov 2026 (local, owner-approved order):**
  - The RL Gym follows the local Studio (`RLGYM_STUDIO_URL=http://127.0.0.1:8060`; switched by the owner with
    `python3 scripts/local.py rlgym-registry studio`). Studio runs in RL Gym mode against 8200.
  - Studio released `golden-kyc-openenv@3` (Studio's id, seed family `synthetic-kyc-cases@1.0.0:20261119`). The RL
    Gym mirrored it under Studio's registry, applied seq 1–3 (seq 3 was a duplicate `version.qualified`, harmless),
    and ran its six qualification checks against Studio's `/stub/env` routes: all pass (receipt `qr-8853c89ab404`).
  - `rlgym-registry check`: every route ok.
  - Studio activated its template `tpl_x5rwt6d5eu` v1 (A-03: validate, known-case tests for 20 criteria, activation).
  - The ADI Forge stub exported `prj_kycstudio01` ("KYC via Studio") on it: 40 tasks, Ready, binding Studio's `@3`.
  - `run-0152` (three controlled-mock agents) completed with 120 episodes scored; the image was built from Studio's
    image-context.
  - Studio's client key reads the run, its episodes and single episodes (200).
  - The stub's projects (KYC November, KYC December) keep running on the stub's versions; each version's data comes
    from the registry that released it.
  - Group 1 (22 Nov 2026):
    - **Usage reports.** `run-0153` on KYC via Studio sent `rlgym.registry-usage.v1` to Studio's `/registry/usage`,
      delivered on the first attempt.
    - **Inbox, RL Gym → Studio.** A `new_case_kind` item (`rgi-485598a6f782`, from a saved diagnosis on
      `run-0153-e0049`) was first refused (422: evidence must be a list, REGISTRY.md), which surfaced 20 retries in
      about 30 s. After the fix (evidence list, back-off, no retry of refusals, migration 048) it was resent as a new
      outbox message, because the first Idempotency-Key was stored with the old body. Studio accepted it as `inb-0003`
      and the item shows as sent.
    - **Evaluator events.** A deliberately failing fix version `golden-kyc:profile` v2 in disposable workspace
      `it-28a5606e` sent `evaluator.registered` and `evaluator.failed`. Both were accepted by Studio's
      `/rlgym-events` on the first attempt with valid signatures.
    - **Inbox, Studio → RL Gym:** Studio planned `inb-0003`, and the RL Gym received `inbox_item.status` (seq 4–5);
      the item reads queued → sent → planned.
  - **OpenEnv adapter Part A (RG-42, 22 Nov 2026):** `studio-openenv` versions run Studio's own image from local
    Docker (identity by local image id, admission against `/readyz`, HTTP over a no-network `docker exec` bridge,
    qualification mode `openenv_http`). Against Studio's image `sha256:512077149d35…`: identity and the six checks
    pass, seed and digest mismatches are refused, two episodes on one instance share nothing.
    - `pnpm check` EXIT 0; unit 408 passed (9 new); `test_rlgym_v2_openenv.py` 5 passed.
    - Integration (test process pointed at the stub, the running API still following Studio): 231 passed, 19 skipped,
      1 failed: `test_evaluator_fix_versions_cohorts_revoke_and_b4` did not find `evaluator.revoked` at the stub. The
      likely cause is the linked-mode race below (the running API's dispatcher delivers to Studio); not rerun in
      stub mode yet. E2E not run in this change (needs stub mode).
    - **Mistake, corrected:** that integration run was started while the stack followed Studio. The running API
      delivered some of the tests' messages from disposable `it-…` workspaces to the local Studio (Studio's
      inb-0004..inb-0006, possibly some evaluator events). Studio was told they are test traffic. `pnpm
      test:integration`, `pnpm test:e2e` and the integration conftest now refuse to start while `.env` follows a
      registry other than the stub.
    - **@4:** Studio released `golden-kyc-openenv@4` from its own image (`sha256:6ff1551a9428…`); the RL Gym mirrored
      it and qualified it, receipt `qr-d3b4b331ca63`, mode `openenv_http`, 7 of 7 checks pass.
    - Not done: a full Start run on a Studio-released `studio-openenv` version (waits for `golden-kyc-openenv@4`);
      scoring on Studio's operations is B1 (RG-41).
    - **While linked:** switch back to the stub before running the integration or browser suites (runbook). The
      running API refuses the stub's events while it follows Studio.

- **All four suites pass, 22 Nov 2026 (after repairing the older workspace tests):**
  - `pnpm check` EXIT 0.
  - `pnpm test:unit` EXIT 0: 396 passed.
  - `pnpm test:e2e` EXIT 0: 26 passed (12 RL Gym v2, 14 workspace).
  - `ANVIL_HARBOR_DOCKER_HOST=unix:///Users/vasudevansundarababu/.docker/run/docker.sock pnpm test:integration`
    EXIT 0: 223 passed, 19 skipped (`ANVIL_TEST_HARBOR` / Praxis-export optional tests), 0 failed. Without the Docker
    host setting the 4 Docker-backed import tests fail ("Docker operation failed: image"): Docker Desktop has no
    /var/run/docker.sock here and the import sandbox deliberately inherits no Docker context (opt-in, as in the
    repo's earlier reports), so the scripts do not set it automatically.
  - Repairs (tests and fixtures only; no product rule changed):
    1. `tests/prepare_journey_fixture.py` rebuilds `artifacts/test-runs/journey.json` (a reviewed six-episode
       synthetic diagnostic run, approved report, built sales kit and one simulated fixture delivery with
       `real_email_sent=false`) through the local API with the test-session helper; `pnpm test:e2e` and
       `pnpm test:integration` run it when the file is missing or stale. The retired classic-UI journey spec used to
       leave this file behind.
    2. Managed price records expire 7 days after they were checked (1–2 Nov), by design. The cost unit tests and two
       cost integration modules now pin the clock inside the checked window, plus a test that an expired rate still
       fails closed on the real clock. The product's rates and expiry were not changed: re-verifying prices is the
       owner's step before any live call.
    3. Two access tests asserted rows that migrations 028/033 write only when upgrading a database that already had
       members; on a freshly created database they are empty. The tests now check the rule (history and its audit
       events match) and keep the read-only checks.

- **Final, 22 Nov 2026 (all packages):** `pnpm check` EXIT 0. `pnpm test:unit` 392 passed, 3 failed (the same expired
  price records in `test_workspace_costs.py`). `pnpm test:e2e` 22 passed, 4 failed: all 12 RL Gym v2 browser tests
  pass; failures are the 3 legacy specs that need `artifacts/test-runs/journey.json` and `workspace-task-pages`
  (`route.fetch: read ECONNRESET` in its network intercept during the full run; passed twice when rerun alone, so a
  timing flake). `pnpm test:integration` 182 passed, 19 skipped, 41 failed — **0 in RL Gym v2 files** (33 missing
  fixture artifacts, the rest the same legacy causes). RL Gym v2: 47 unit, 40 integration, 12 browser tests.
- **Runner fix found by the full run:** the runner opened new connections for every workspace on every tick; with 48
  test workspaces the dev API's idle runner made Docker's port forward drop PostgreSQL connections and broke later
  tests. Migration 045 adds `runs.workspaces_with_work()` (ids only, SECURITY DEFINER); an idle tick is now one query.
- **BUILD-LOCAL 'Done when' walkthrough** (each step has a passing test):
  - export received, KYC November Ready on golden-kyc-openenv v3 — e2e `entry, projects…`;
  - override approved by a second person — e2e `override needs a second binding approver`;
  - short data plan, more-data item to the Studio stub, run on available cases — e2e `short data plan…`, integration
    `test_rlgym_v2_suites` and the run suite (asks 40 minor_without_tin, 33 exist, `use what is available`);
  - three models, report with five views and drill-downs, PDF export — e2e `new run…` and `report:…`;
  - SME batch, decisions, grader fix → new evaluator version and new cohort — integration `test_sme_loop_end_to_end`,
    `test_qualified_grader_fix_starts_a_new_cohort`, e2e `episode viewer and SME review…`;
  - revoke an evaluator version → admission refuses — integration `test_zz_revoked_evaluator_refuses_admission…`;
  - urgent path on failed re-qualification — integration `test_rlgym_v2.py` (2.3);
  - nothing deployed, no live model call (controlled mock only).

- Report (2.8), 22 Nov 2026: `pnpm check` passed (EXIT 0; OpenAPI regenerated). `pnpm test:unit` 392 passed, 3 failed
  (same expired prices; RL Gym v2 unit 47 incl. +4 `test_rlgym_v2_results_unit.py`). `pnpm test:e2e` 19 passed, 5
  failed: RL Gym v2 9/10 — the new-run test failed only on the old 'Not built yet (2.8)' text and passes after the
  update, the new report test (five views, diagnosis, risk drill, PDF preview and download) passes; `short data plan`
  needs a fresh database (unchanged); plus the 3 legacy `journey.json` specs. `pnpm test:integration` 174 passed,
  19 skipped, 41 failed — none in RL Gym v2 files (33 missing fixture artifacts, rest legacy as before); RL Gym v2
  integration 32 passed (+6 `test_rlgym_v2_results.py`; runs/results suites rerun together: 13 passed). Sample PDF:
  13 A4 pages in 1.2 s for 120 episodes.

- Runs (2.7), 22 Nov 2026: `pnpm check` passed (EXIT 0; OpenAPI contract regenerated). `pnpm test:unit` 388 passed,
  3 failed (same pre-existing `test_workspace_costs.py` expired prices); RL Gym v2 unit 43 passed (+12
  `test_rlgym_v2_runs_unit.py`). `pnpm test:e2e` 18 passed, 5 failed: RL Gym v2 7/8 (new: New run → Start →
  120 episodes in the local container → Completed, and viewer cannot start); `entry, projects…` failed on the stale
  "Ready to run" expectation (the card closes once a run is admitted) and now passes after the test was updated;
  `short data plan…` fails on a re-run against the same database because saving the identical suite version again is
  refused (409, correct) — it needs a fresh database; plus the same 3 legacy specs needing `journey.json`.
  `pnpm test:integration` 168 passed, 19 skipped, 41 failed — none in RL Gym v2 files (33 missing fixture artifacts,
  remaining legacy causes as below); RL Gym v2 integration 26 passed (+7 `test_rlgym_v2_runs.py`, needs Docker),
  rerun after the last change: 50 RL Gym tests passed, no run container left running.

- `pnpm check`: passed (ruff incl. services/stubs, prettier, tsc, `next build`, OpenAPI contract regenerated).
- `pnpm test:unit`: 376 passed, 3 failed — the 3 are pre-existing `test_workspace_costs.py` price records past their
  expiry date (identical failure before any change: 345 passed, 3 failed). RL Gym v2: 31 passed (`test_rlgym_v2_unit.py`).
- `pnpm test:e2e`: 14 passed, 5 failed (before 2.5 test was added). RL Gym v2 4/4 passed; now 5/5
  (`pnpm exec playwright test tests/e2e/rlgym-v2.spec.ts`). The 5 failures are existing workspace specs that need
  `artifacts/test-runs/journey.json` and retained run evidence from the retired journey spec, which a fresh worktree
  does not have (factory, modern-workspace ×3), and credential-refresh (legacy model-list pagination timeout). Not
  investigated further; code they exercise was not changed.
- Suites (2.6) added later the same day: RL Gym v2 integration 19 passed (`test_rlgym_v2_suites.py` +5), browser 6/6
  (`tests/e2e/rlgym-v2.spec.ts`, incl. short data plan → more-data item → save), `pnpm check` passed again, `pnpm test:unit` 376 passed / same 3 pre-existing failures.
- `pnpm test:integration` (full, before 2.6): 150 passed, 19 skipped, 43 failed — none in RL Gym v2 files. 33 failures are missing fixture
  artifacts (`FileNotFoundError`, same cause as above); others are the expired pricing records, a missing local Docker
  image and import-pipeline outcome assertions in unchanged legacy modules. RL Gym v2 integration: 14 passed
  (`test_rlgym_v2.py`, `test_rlgym_v2_systems.py`; each run uses its own disposable `it-…` workspace).
- Screenshots: artifacts/test-runs/rlgym-v2-*.png (ignored).

Known limits: qualification still runs against the Studio stub's environment simulator (runs use the Docker-built image);
only the sandboxed Python evaluator framework runs; Hugging Face "Use latest" is off; live providers stay disabled.

## Hash fix deployed and no-model controls verified — 19 November 2026

QA serves151d6fbdea701be0d1f1c02bd869456c8dbad318/schema132, all6services
running/zero restarts; health/workspace200. All3phase builds succeeded, no migration
run; backup /var/lib/anvil-qa-v1/backups/hashproof-151d6fb. Installed50configuration
byte proof:2fullscans/17.217s. Fresh isolated SQLv5 all4control groups passed in
62.920s, compared with old code failing180s and300s. Actual private/project SQL
isolation, OpenEnv/MCP reset, four-product registration/conservation/bindings and
checkpoint no-replay passed; no qualification written.
Nativeaca17fb8-aab5-4e7e-b9b6-9da31472e154 completed observed_not_qualified,
exit0, allintent/outcome records, cleanupcomplete/0failures at189.851s.
Evidence2ed7033c1efc6e7eff959ac7cfecf296bced4e2bd169829098d4ea97d597869b.
Modelauthorization0/actualcountnull; live/Authoring remain disabled. Full benchmark
qualification, policy/private-scoring controls, worker bridge and real project
reviews remain separate unfinished gates. No benchmark-ready claim.
Boot120GBpersistent verified;118Gusable/46Gfree afterdeployment. Separate120GBdata
unchanged. Baseline recorded in deployment.json. Preserve unrelated edits and
untracked policy-registry control drafts; do not deploy root's older checkout.

## Active hash-fix release and persistent QA storage — 19 November 2026

Engineering checkpoint151d6fb, source4c439e71e914ac52d016a91def303e85446a8dba1f86303ed2b7584cce7ff357:
1,247units+10subtests passed,4skips;90SQL+2actual rollback/revocation tests passed.
Core and Environment phases passed; installed50configuration byte-proof control
measured exactly2fullscans/17.217seconds. Evaluation phase514be781-e187-4cc7-9928-c6ce8cb183e5
is pending. Existing serving release remainsc80e9dd/schema132 until rollout.
User approved boot-disk120GB; GCPdisk and live rootpartition/ext4 expanded;
df118Gtotal/50Gfree. Existing120GBdata disk unchanged. Bothpersistent/autodeletefalse.
QA baseline stored in infra/gcp/deployment.json; no production provisioning changes.

## QA corrective release deployed — 19 November 2026

Revision c80e9dd6c98b0118401b80db212414f36cdba47d is serving on QA with
schema132. All six application services are running with zero restarts;
health and workspace returned HTTP200. Backup: /var/lib/anvil-qa-v1/backups/fence132-c80e9dd.
All three phased builds succeeded. Callback limit is 300 seconds; total
technical lifecycle is 420 seconds. Live provider and Authoring calls remain disabled.
Fresh no-model native control and isolated SQL controls are running; qualification
and benchmark readiness are NOT yet established. Do not replay their attempts.
SQL fixture setup passed against exact f9e5d50 source and restricted fresh v3 database.
Native job51226ac4-8930-498f-bf24-721dd65c6f66 completed with observed_not_qualified,
exit0, evidence1d1708d496b11445a839f19c87283976b6726770489795bcb0e4eaf5db42e64a.
Cleanup complete with no failures at135.018seconds; model authorization0,
actual model-call countnull. This is measured technical evidence, not qualification.
Isolated SQLv3 stopped at its180second ControlDeadline in repeated Beartype
RECORD verification via evaluator_configurations.get. No replay. Performance
review assigned to open_weight_review; no global mutable trust cache permitted.
Blocked-status email sent only to authorized user address, Gmail id1a1f48950c70e38b.


## QA five-minute release serving — 19 November 2026

Continue only in .local/open-weight-models-20261117. Revision b508a0a is deployed
to QA/schema131 through three independently successful Core, Environments and
Evaluation builds. All6services running/zero restarts, health/workspace200;
backup /var/lib/anvil-qa-v1/backups/five-minute-b508a0a. Technical callback300s,
lifecycle420s, cleanup6s; business/paid limits unchanged; live/Authoring flagsfalse.
Freshnativejob288ded65 reached worker intent then failed restricted scheduler
project KEY SHARE permission; cleanupcomplete/unknown retained/no replay. Additive
132 narrow fence is being implemented without granting project UPDATE rights.
Separate pinned-Beartype loader compatibility patch passed review/1238units+
10subtests(4skips)/85freshSQL onsource69a83a9e...ad191c1, not deployed yet.
Actual SDK post-import image regression added. See engineering BUILD-STATUS for
exact builds and evidence. V8 registered; publication stage/attestation absent,
action email sent only to user's work address. No fake approvals/qualification.

## Runtime fix rollout in progress — 19 November 2026

Use engineering worktree .local/open-weight-models-20261117. Runtime revision
5b0ccfe255a5bd0ba5db853fab7db8298a5ba2f0, source0dac7d11...c6696a;
Cloud Build0e3bd02c-f531-463d-aa39-0cb9c5d1c7bb SUCCESS, all7stepspassed.
Frozen1203units/10subtests PASS,4skips;77fresh/repeatedSQLPASS. Runtime optimization
passed independent review after nested writable-mount correction. Five physical
Python sandboxcore controls plus separatePID/memory controls passed on prior5b19a72.
ExactnewQA rollout executing with backup/rollback, live/Authoringflagsfalse;
fresh native qualification is still pending. Actualv8registration verified by
readonlySQL; publication subjects/attestations/policyqualifications all0. Prior
browseruploaddeclined: user must stage exactpublication manually, noalternatepath.
No human approvals or qualified-runtime records invented. Continueengineering.

## Latest QA native131 follow-up — 18 November 2026

Active engineering remains .local/open-weight-models-20261117, sourcebf839a4.
QA API/workers954f1bcd..., GoldenKYC64c94bd7..., webc09e9587... serving schema131;
CloudBuildebce1615-3463-4e33-afbd-1f329ef31ba6 SUCCESS incl installedHarbor entry
regression. All6updatedservices verified running/zero restarts; health/workspace200,
live/Authoringflagsfalse. QA boot diskuserapproved50→80GB, grown online; backups
retained /var/lib/anvil-qa-v1/backups/native131-bf839a4. No deletions.
Combined1178units+10subtests PASS,3platform/root/Harbor skips;71fresh/repeatSQLPASS.
Actual QA installedMCPstdio auth/schema/stalegeneration plus OPA/ZENcontrols PASS
in readonly/nonroot/networknone/no-credential container; not full qualification.
4servingrole installed observations refreshed withoutpromotingNotready.
User supplied finalv8folder:68payloadhashes/ZIP/schema/4successorrefs PASS.
User manuallyregistered exactv8hash8449adb0...334f7d5 afterbrowserupload declined;
UIconfirmed. Publication staging/POattestation still pending; usergiven steps.
ActualnativeTrial remains failing, latestjobdc982159-7a52-4b17-b0b8-edfc023ee00d
retained, no retry/replay. Diagnose persistedframe/cleanup evidence next. Do not
claim final benchmark-ready deployment or qualified runtime. No live calls.

## Combined Gym code deployed to QA — 18 November 2026

Activeengineering .local/open-weight-models-20261117 checkpointd9f3d6a. QA backend
8d5ba746...e42bf4 and GoldenKYC runtimebb130892...70e49c serve schema129;
Cloud Builddcb643b3-e7be-4d9d-acce-ccf031da6eac SUCCESS. All5updatedservices
running/zero restarts, health/workspace200, anonymousnewpolicyAPI401. Webe0ec104
unchanged, livecallsdisabled. Finalsource0c372bc8...367ec68:1156units+10subtests
PASS/2skips;40freshSQLPASS. ActualnativeTrial controlsstillinprogress, noinstalled
qualification. RootkernelcontrolPASS; setupsocketaliasfailurecorrectedbeforeany
Trial. V8sourcepackageunpublished/notimportZIP; userhasvalidationhandoffZIP and
work-addressactionemail. Continueengineering; don'twaitforAuthoringfolder.

## QA backend rollout verified — 18 November 2026

Serving backend780e447 in `.local/open-weight-models-20261117`; Cloud Build
92e9fff1-dc79-4df6-a318-a280805d9ac9 SUCCESS, digest5f70ee4a...ecc21a1. Three backend
services running/zero restarts; health/workspace200, anonymous contracts401 and
installed projection controls PASS. Web e0ec104 unchanged. Exact checkpoint1111
units+10 subtests PASS,1 Linux skip. Native gate remains closed; actual qualification
and policy provisioning incomplete; Authoring successor/Run creation NOT RUN.
No live/Authoring calls. Details in candidate docs/generated/gym-offline-qa-2026-11-18.md.

## Active Gym continuation — 18 November 2026

Engineering worktree `.local/open-weight-models-20261117`, local checkpoint780e447.
Do not deploy this older root branch. Candidate fixes external dataset discovery
privacy and the stored Admin offline-ZIP/user_session input-binding mismatch.
1100-unit regression PASS with1 Linux skip/10 subtests; subsequent focused14 PASS;
read-only review clear. Corrected ownership handoff and51-gap living register in
candidate. Authoring prepares reviewed successor offline under unchanged-content
SME migration exception. Gym data/hidden expectations remain private.
QA backend-only Cloud Build92e9fff1-dc79-4df6-a318-a280805d9ac9 is WORKING;
not yet deployed. QA remains web e0ec104/backend818afca. Actual native Trial owner,
technical controls and scoped policy provisioning remain unfinished. No live calls
or Authoring integration enabled; no benchmark-ready claim.

## Authoring contract and probe-permission checkpoint — 18 November 2026

Resume worktree .local/open-weight-models-20261117 at545a7cd. User-requested handoff
document: docs/product/27-AUTHORING-FORGE-EXECUTION-HANDOFF.md (current APIs vs proposed
extensions, template/dependency requirements, owners, gaps and acceptance checks).
Verified all23 updated policy-evidence payloads. Updated manifest0e39c750...695a;
dataset e8d5cb8b...74653; all50 case hashes/membership verify. Authoring clarified
populationc77748bc...e08aa hashes sortedcase-ID array (notfullrecords); independently
recomputed andmatched. Userexplicitlyholds v7 unchanged/unqualified/no statebindings;
capturedfederaltext must use reviewedsuccessor suchasv8. No approvals inferred.

TechnicalProbeStore now separates root-owned bounded nonspending plan permission,
physical frameworkprocess/file observations and one-shot intent/outcome ledger
from business/paid/native qualification. CallerUUID and assertednamespaces do not
substitute for actual kernel/source/owner checks. Unknowncalls remainnull; opaque
evidenceunverified. ActualTrial/semanticasset integration is stillunfinished and all
existingnativegatesclosed.15focusedcontrols; full1097unitsPASS,1Linux-specificskip,
10subtests;30fresh/repeatedSQLPASS. Source d5e5303a9ba6514439031037e94effff6f8c0f82220c9141f0e39832e3f41c60.
NOTdeployed; QAfrontend e0ec104/backend818afca unchanged. No live orAuthoringcalls.
Details worktree docs/generated/kyc-probe-permission-2026-11-18.md.

## Tested KYC runtime/cohort checkpoint — 18 November 2026

Resume source at .local/open-weight-models-20261117, checkpoint843bd45. Four real
worker fixes (disjoint LOGIN role entry, sealed OPA binding, durable denied action,
unreaped group cleanup) plus bounded1–4 approved product cohort preparation with
immutable ancestry and full original-input conservation.1082 units PASS,1 Linux-
specific skip,10 subtests PASS;30 fresh/repeated-schema SQL PASS. Actual isolated
QA Linux cleanup control PASS. Source fingerprintbb430b85fc1955bbdf4f494b68d35fc7bdd27a517911dcb08eecbf407015ba48.
Details in worktree docs/generated/kyc-runtime-corrections-2026-11-18.md.
Candidate NOT deployed; QA frontend e0ec104/backend818afca unchanged. No live calls.

Async question pending: location of exact reviewed KYC public policy artifact bundle
and scoped applicability reviews. Spec only contains CIP reference hash0c05f57a...af3fe,
not matching artifact bytes; authoring approval is not policy approval. Production
native technical-probe admission and authenticated policy-review resolver/producer
remain unfinished engineering, not supplied by these fixes. No native admission
gates weakened, no false qualification records. Template remains registered/blocked.

## Latest actual KYC setup result — 18 November 2026

KYCv7 registered through real user's signed-in Admin UI, exactc8c4eddf...f248a8d
hash and persisted SQL confirmed. Actual qualification BLOCKED:
AV_ENVIRONMENT_PROVISIONING_REQUIRED, REVIEW_PRAXIS_PUBLICATION; installed technical
reader reports missing independent qualification. No bindings/import/Ready claim.
Remaining runtime admission/lifecycle, policy owner/evidence and bounded single-product
pilot work documented in .local/open-weight-models-20261117/docs/generated/kyc-v7-readiness-2026-11-18.md.
QA web e0ec104 image6c95aa0a...d7700e6, build20506c05-d383-4da7-8a14-353886aadbb8
SUCCESS; backend/runtime818afca unchanged. Corrected actual template endpoint401,
health/workspace200, bundle/nonweb config PASS; local browser/build PASS. Prior
wrong frontend route in8ac1169 failed smoke422, retained and corrected. Root source
not deployed. No live/Authoring calls or approvals fabricated. Existing data preserved.

## Active KYC v7 setup — 18 November 2026

User explicitly authorizes registration, runtime qualification and bindings, leaving
model selection to user and no live calls. Worktree .local/open-weight-models-20261117
latest sourcee0ec104. Added genuine Admin template file registration/qualification UI.
Local build and synthetic Chrome PASS. Initial frontend8ac1169 deployed; QA smoke
caught missing dataset-exports route prefix (422). Corrected actual backend OpenAPI
prefix; corrective Cloud Build20506c05-d383-4da7-8a14-353886aadbb8 in progress.
Do not claim first registration UI passed. Backend/runtime/data/flags unchanged.
GCP reauthentication completed. Forge browser tab4 signed in as actual user Admin.
No template registered yet. Pending corrected web-only rollout, actual UI upload
of supplied KYCv7 spec and truthful qualification result. Exact diagnostics in
worktree docs/generated/kyc-v7-readiness-2026-11-18.md.

Confirmed actual QA component ready=false (independent_paid_runtime_qualification_required
legacy fallback), generic import enabled, live model and Authoring calls false.
Independent review found missing production actual Trial admission/lifecycle and
policy qualifier owner; offline publication record is informational, not authenticated.
ZIP contains one product workflow; existing paid taskset requiresfour. No false
qualification or approvals. No benchmark Ready claim.

## UI correction checkpoint — 18 November 2026

Source .local/open-weight-models-20261117 checkpointb8ebb5a implements the
user-requested Open Weight selectable tables in catalog and creation, shared
credential batch attach, and aligned wide Projects/Execution search toolbars.
Defects UI-20261118-01/02 logged in docs/generated/ui-defects-2026-11-18.md
inside that worktree. TypeScript, production build and final Chrome synthetic
journey PASS (1 test3.4s), including32 selections/credential binding and desktop/
mobile geometry checks; screenshots visually inspected. Local server stopped.
NOT deployed: QA still818afca. No live calls or Authoring integration.
User KYC ZIP import attempted in signed-in QA UI: blocked on missing exact template
6d8f9cae-7c06-4c36-a207-522978d5486b v7, SHA
c8c4eddfed5d018f69a739bc0280538dd5011ce79d4e52ede77f6e101f248a8d.
User obtaining full joint specification/publication receipt from Authoring.

## Latest verified QA hotfix — 17 November 2026

QA serves818afca90c61b77a3de955c35c30881ca6567069. Cloud Build
e5cec1ef-765e-49d6-80a3-905f2600e53f SUCCESS. Shared HF token linking/rotation
now versions the same catalog profile instead of duplicating current profiles.
All six serving containers match this revision, zero restarts; scheduler/grader
polling, catalog24 variants/32 repository versions, schema128, actual frontend
bundle, workspace/health200 and anonymous catalog401 PASS. Live calls off;
Authoring untouched. Backup open-weight-relink-818afca-20261117 retained on QA.
See .local/open-weight-models-20261117/docs/generated/open-weight-relink-fix-2026-11-17.md.

Separate unserved native candidate27cd2c6 plus unwired MAC prototype passed1080
unit tests+10 subtests and28 fresh/repeated-schema SQL checks, model_calls0.
Actual isolated Linux fake-socket probe passed combined private mount/AppArmor
denials and preserved intended control access. This is NOT full native admission:
per-attempt production confinement, owner/capture lifecycle and genuine independent
qualification remain unfinished. Probe policy must never be used as production policy.
One blocker email already sent; no duplicate sent. Historical entries below retained.

## Current QA deployment and native continuation — 17 November 2026

Existing QA now serves Open Weight successor dc9a144: backend200e67e6f193,
web a3542b905e87, software scheduler/grader963cddc916ff, schema128. Build
1412cea1-288a-4790-a4cc-539da655827c SUCCESS;1064 units+10 subtests,28 Gym SQL
checks, HF bulk32/shared-token/RLS/rotation/revocation checks, synthetic browser
journey and actual QA image/health/auth/polling/UI bundle checks PASS. Four serving
inventory roles recorded only as observed_not_qualified. No live calls/Authoring.
SQL/config rollback backups retained; production unchanged; user-approved QA
boot disk50GB. No deleted old test artifacts/volumes. One status/blocker email
sent only to user's work address: Gmail1a1ed239877309e4.

Serving source/evidence: .local/open-weight-models-20261117, branch
codex/open-weight-models-20261117; docs/generated/open-weight-qa-rollout-2026-11-17.md.
Active native source: .local/marketing-native-next-20261117, branch
codex/marketing-native-next-20261117, checkpoint5cbf104.1071 units+10 subtests,
deadline transport and actual minimal-image packaging/privacy controls PASS.
Native remains closed; shared-UID helper proc-root bypass reproduced. Scoped
AppArmor/proc isolation work continues; no native stability/admission claimed.
Never deploy this root branch's older application source. Preserve unrelated edits.

## QA worker rollout completed — 17 November 2026

Resume source work at `.local/open-weight-models-20261117`, branch
`codex/open-weight-models-20261117` (Open Weight configuration changes under test).
Frozen serving worker source is fc23fb8 in `.local/runtime-correction-20261117`;
rollout evidence local commit98f4bf7, document
`docs/generated/qa-worker-rollout-2026-11-17.md` in that worktree.

Existing QA anvil-qa-v1/us-west1-b now serves backend8bb93ec29f6e and real bounded
software scheduler/grader4f27972ad13f.1053 units+10 subtests,28 SQL tests,
GCP build20d9b55d-a81f-48c4-9201-0dbd310a95e2 and actual-host installed checks PASS.
Health/auth/exact image/polling/no restart/live-off smoke PASS; initial startup503
retained. User-approved boot disk30→50GB expanded online;19GB free. No deletion,
production changes, live model calls, Authoring integration or native admission.
Marketing native and Open Weight integration work remain active; not yet stable
or complete. One completion/blocker email authorized to the user's work address,
not yet sent for this work session. Never deploy this root branch's older source.

## Current mandatory-runtime correction — 17 November 2026

Continuation authorized by user: finish and test RL Gym while Authoring exports
and another small fix are pending. Do not import their three tasks or dispatch
live calls yet. Read-only KYC/Marketing reviews complete; one source writer.
QA realm display now ADI-Forge QA; authenticated operator comparison verified all
other realm fields unchanged; actual application login redirect HTML verified.
User-visible branding only; issuer/realm IDs, users and access unchanged.

In isolated runtime worktree: added pinned OPA to KYC task image, new bounded
software-only scheduler/grader service plus Compose overlay, explicit project
selection, disjoint credentials and no retry after worker failure. Thirty targeted
service/Marketing graph/contract/deadline checks passed. Fresh/repeated schema127
and21 SQL isolation/checkpoint tests passed in a NEW local PostgreSQL container;
four canonical import/run tests initially failed because the SDK development
environment installed source as a nonsealed wheel. Correcting that development
environment to explicit editable checkout; do not weaken runtime source custody.
New source changes have not been deployed. Marketing native completion remains
unfinished; do not describe Gym as stable or ready for live benchmarking yet.

Current local source checkpoint: `38c398bdfffad1607598128704719b665ccf3af7`
on `codex/runtime-correction-20261117`. Expanded SDK unit regression:
**1019 passed,10 subtests passed** (one existing Authlib deprecation warning).
Actual child-group SIGTERM-resistance reproduction now passes read-only review.
Standalone Compose rendered successfully without mounts/ports/inherited env or
automatic restarts. A concurrent-source SQL rerun was correctly rejected409;
retained that failure and rerunning from the frozen checkpoint with start/end
source hashes. Installed Linux image policy/source build
`4200658b-fd60-425c-a781-cfa6c0a55da5` is pending. One queued build was cancelled
before execution to correct its source-label typo; do not use cancelled
build176d8a96-39b8-41bc-88d9-6312861a507e as evidence.

Frozen-source final SQL rerun PASS28; start/end source hash unchanged:
`1dc0c3f7a90f26d4ef5e98aedb523266957c24fa38366e24c0a8f28ddd23386b`.
Build4200658b-fd60-425c-a781-cfa6c0a55da5 SUCCESS:452 installed source files
matched that same hash; three actual OPA policy controls and installed child-entry
check passed with network disabled. Corrected KYC/Marketing images pulled onto QA;
actual-host isolated verification PASS for both identities, including matching
452 source files/source hash and real OPA controls. These are installed images, not serving
execution roles. Software Compose is standalone (not an overlay), reviewed and
rendered, but not activated against user data. Current root disk2.5GB free; retained
data/rollback images/volumes preserved. Full evidence and remaining gates:
`docs/generated/gym-software-verification-2026-11-17.md`.

The November 16 deployment smoke results below do **not** satisfy the mandatory
KYC and Marketing execution-runtime requirement. QA inspection after renewed
Google sign-in found zero runtime observations/allowlist/admissions/update jobs;
Golden scheduler and grader still run old-image sleep placeholders. The cached
combined runtime has stale first-party source. Marketing's current source contains
an unconditional `marketing_native_operator_world_and_lifecycle_not_admitted`
gate; native world/lifecycle implementation and qualification are incomplete.
Do not mark these roles Ready or bypass that gate.

Current correction source: isolated branch `codex/runtime-correction-20261117`,
commit `6a3ee57ab256529e761127815262f74fe29fe7c2`, worktree
`.local/runtime-correction-20261117`. Cloud Build
`b7f3a4bf-71c5-47af-b595-7af57b683ad3` SUCCESS: locked dependency/import checks,
byte matching installed first-party Python source, isolated evaluator controls,
and separate KYC/Marketing image identities passed. These are technical controls,
not model performance or complete native execution qualification. No model calls.
KYC, Marketing and private-evaluator images pulled onto QA. Actual QA KYC source
and dependency check passed; actual QA evaluator controls14 passed with
release_ready=false. These isolated images are not serving execution workers.
Service wiring and genuine runtime admission remain incomplete. Preserve all
existing approvals, rights and spending gates. See
`docs/generated/runtime-correction-2026-11-17.md` for digests and limitations.


## Current: actual ADI Forge deployed to main and QA — 16 November 2026

Corrected the older-branch rollout after the user's report. Actual current source
is sealed build32/candidate12, manifest
`9398adfdfe9f92cd965090370649f19b3bac49eab4fe66a7c92892a50943b763`,
1024 verified files, recovered at `.local/forge-main-release-20261116`.
Only frontend package/lock were changed for Next16.4.5 security remediation.
**Do not redeploy original HEAD or d503880; they are superseded older code.**

Verified22:36UTC /2:36PM Pacific: current Forge API/web/worker source and schema127
on main `anvil-mvp-v1/us-west1-a` and existing QA `anvil-qa-v1/us-west1-b`.
Public title, exact new Forge logo and new navigation assets verified on both;
main browser and Keycloak display say ADI Forge. PostgreSQL/Neo4j readiness PASS.
QA new protected APIs401, internal readiness/public Keycloak Admin404, OIDC form
and exact-source paid-off software guards PASS. All preexisting identity/cost/data
fields verified unchanged; QA083 generated display_id validated separately.
Snapshots and root-only SQL/config backups retained. Main image metadata persisted;
QA canonical Compose now pins actual backend/web digests. Existing idle Golden
scheduler/grader containers and core services were preserved.

Frontend security build `e0b9bd11-3abd-4825-9621-145030c1d38c` SUCCESS;
worker build `51f07a1f-0ddf-4a29-a698-414687628598` SUCCESS;
fresh/repeated127 and069→127 rehearsal `4c1bad0c-5295-4faa-8d1f-1f3e829baea7`
SUCCESS; current readiness units7 PASS, frontend types/build PASS, production
dependency audit0 advisories. Earlier935-unit evidence belongs to the superseded
branch; it is not relabelled current-source validation.

Failures retained: disposable PostgreSQL initialization race; full main boot disk
(unused old web-image caches removed, active/rollback/task images and volumes kept);
QA unauthenticated registry pull (existing VM identity helper configured, no IAM
expansion); one initial QA private readiness503 (independent PG/Neo passed and
subsequent bounded readiness passed1.729s; exact initial cause unestablished);
full-row hash difference from083 new generated display_id (all original fields
hash-identical under explicit original-column projection). No job/migration replay
was used for the final post-rollout checks.

Authenticated Admin/RL user journeys, native Golden qualification and new real-model
benchmark/report/export trials NOT RUN in this session. No new inference, generation,
email from the application, source approvals or QA→main dataset copy. Deployment
retry authority did not authorize inference retries. Existing spending/rights gates
remain. Full product/benchmark acceptance is not claimed from release smoke checks.

At the user's explicit request, sent exactly ONE completion/status email only to
vasudevan.sundarababu@adi-labs.ai, Gmail message `1a1e681794a64667`, covering build,
fixes, smoke scope, QA/main links and remaining verification limits. Detailed record:
`docs/generated/forge-release-2026-11-16.md`.

## Correction underway: actual ADI Forge release — 16 November 2026

User correctly reported that the d503880 deployment omitted the current work.
That branch was older than the team release workspace. The intended current
package is build32/candidate12, sealed source manifest
`9398adfdfe9f92cd965090370649f19b3bac49eab4fe66a7c92892a50943b763`,
1024 files, migration head127, with ADI Forge branding and Home/Projects/Execution/
Admin navigation. All source bytes were verified against the sealed manifest and
recovered read-only into `.local/forge-main-release-20261116`; external workspaces
are unchanged. User explicitly started corrected main deployment, authorized
build/deployment retries, and requested a completion email to
vasudevan.sundarababu@adi-labs.ai. No new model-call authority was inferred.

Qualified backend image `anvil-qa-v1/backend@sha256:a2819e51c44c933b61329067aee68c327ec1ebddba7e2658c0607aee6abe230a`
is reused exactly. Frontend validation detected GHSA-mfr8-8qww-v76h; minimal
Next16.4.1→16.4.5 package/lock-only patch passed types/build and production audit
(zero reported advisories). Original sealed source is preserved externally;
only package.json/pnpm-lock differ in the recovered source copy.
Seven current deployment-readiness tests PASS. Fresh127 and069→127 repeated
migrations PASS in corrected disposable Cloud Build
`4c1bad0c-5295-4faa-8d1f-1f3e829baea7`; initial admission build
`cd851667-d7d6-4c63-93e4-f77afcc4f7ae` failed on a test-database initialization
readiness race before migrations, now corrected. Web security build
`e0b9bd11-3abd-4825-9621-145030c1d38c` and current-source/locked-Harbor runtime
build `51f07a1f-0ddf-4a29-a698-414687628598` are in progress.
Pre-correction snapshot `anvil-before-forge-build32-20261116` READY. Do not
describe the intended Forge release as deployed until actual switch and checks.

## Main benchmark branch deployed — 16 November 2026

**Main-site rollout completed**, verified2026-11-16T21:37UTC. User explicitly chose
the main site for the benchmark branch. Source `a8a1a42` plus reviewed production
wiring checkpoint `d50388076f9f66181ed470afe4a0ecf10cd92801`; image tag
`d503880-main-20261116`. Web/API/ordinary worker/Harbor worker independently
verified running this release; schema069. Existing main data, identity and cost
ledger fingerprints and runtime env files are unchanged. Main HTTPS/API/database,
OIDC issuer, browser sign-in flow and public Keycloak Admin404 passed. New
benchmark dashboard denies anonymous access with401. Full units935, Node26,
frontend types/build and isolated fresh/038→069 repeated migrations passed.
Cloud Build `b8abf3d6-25ae-4f37-b980-eacbcc07f2ee` and migration rehearsal
`21501f89-9fb2-4d87-87cd-29419fe98cc1` both SUCCESS. VM metadata updated so
reboot retains the release. Backup snapshot READY; root-only SQL/config backups
are retained on the main VM. No inference, generation, email, approval or QA-data
copy was performed as a smoke test. Full authenticated benchmark operation was
not exercised in this session; execution-specific qualifications remain gated.

**Source-resume warning:** original working tree remains on its older branch to
preserve unrelated edits. Current deployed source is the isolated release worktree
`.local/main-release-20261116` at `d503880`, not original HEAD `8cdc8a8`.
No GitHub push/merge or other product change. Detailed release/rollback evidence:
`docs/generated/main-benchmark-release-2026-11-16.md`.

## Development/deployment resume — 16 November 2026

Main-site release authorized explicitly by the user after destination clarification.
Prepared isolated worktree `.local/main-release-20261116` from benchmark branch
`a8a1a42`; local source checkpoint `d503880` adds the missing OpenEnv build-context
directory and production benchmark API/private-vault wiring. Existing working-tree
edits are preserved. Cloud Build `b8abf3d6-25ae-4f37-b980-eacbcc07f2ee` SUCCESS:
tag `d503880-main-20261116`. Full backend units935 PASS after correcting test
environment/runtime setup (original collection/setup failures retained under
`/private/tmp/anvil-main-20261116-unit*.log`); frontend types/build and26 Node
benchmark checks PASS. Disposable Cloud Build migration rehearsal
`21501f89-9fb2-4d87-87cd-29419fe98cc1` passed fresh069 and038→069, both repeated.
Production snapshot `anvil-before-benchmark-20261116` READY. Bounded rollout is in
progress on `anvil-mvp-v1`, with SQL dump/config/image rollback records retained
under `/var/lib/anvil/releases/d503880-main-20261116`. No deployed success yet.
Runtime generation/provider/email flags are preserved, no model smoke authorized.

Authentication follow-up: user completed browser sign-in; Anvil-scoped CLI access
now works. Read-only VM/container inspection confirms production runs
`15e35f1-1794018124` across web/API/worker/Harbor, newer than this checkout.
Public health reports API/database ready, live inference and Harbor live dispatch
disabled. Fetched origin without changing working files: benchmark development
is at `a8a1a42` on `codex/anvil-agent-team-2026-11-06`. Its QA handoff describes
an expired November11 availability window, paid execution off, retained unknown
cost outcomes and source overlays rather than a new production image. Inventory
confirms `anvil-overnight-qa-20261110` TERMINATED; separate `anvil-qa-v1` and
`anvil-staging-v1` RUNNING. Destination clarification is pending before cloud
mutation: private benchmark QA versus main-site benchmark release. No rollback,
VM start, image build or deployment performed. Earlier authentication blocker below
is historical and resolved.

User requested resuming unfinished development and deployment to GCP. Inspected
the existing target: `adi-anvil-mvp-2026/us-west1-a/anvil-mvp-v1`.
`pnpm check` passed lint, formatting, TypeScript, production build and generated
API contract. No new feature implementation or cloud rollout is claimed.
`pnpm preflight` failed because Docker's configured local socket is absent;
outside-sandbox port checks confirm the local service ports are available.
Anvil-scoped `gcloud compute instances describe` was blocked by expired
authentication. Started `gcloud auth login` using only `.local/gcloud-anvil`;
browser sign-in is pending. No cloud mutation or inference was performed.
Next: finish browser authentication, inspect actual running images and gates,
prepare an isolated committed release preserving unrelated edits, and deploy
only to the existing target with post-rollout identity/health checks. Do not
use the generic rollout script without reviewing its runtime flag defaults.

## README review entry points — 2 November 2026

Both READMEs now start their review navigation with an explicit YC review section:
one-page YC founder summary, module definitions/features and 30-day product/expert
taskbank roadmap, plus hosted URLs/sign-in instructions. Existing document paths
preserved. All relative README links and Git whitespace checks passed. Documentation
only: no runtime deployment, provider call or email needed. Unrelated edits excluded.

## Reviewer access request link — 2 November 2026

User chose a prefilled email link instead of a server email service. The signed-out
Anvil workspace now offers **Request access or password help** with a required email
field and an encoded request addressed only to admin@adi-labs.ai. The disclosure says
the visitor must send it from their email app; manual provisioning/recovery remains
unchanged. No password is collected, account created, email sent or auth gate changed.
README, module guide and reviewer sign-in guide include this behavior. No new dependencies.

Validation: Anvil TypeScript passed; actual local browser checked expansion, empty
email validation and correct product/email/recipient encoding using synthetic data.
Praxis console equivalent passed TypeScript and an isolated production build and was
inspected in the browser; partner login shares the same component. No paid calls.
Both source commits published: Anvil185059c and Praxis77691856. Cloud builds passed:
Anvil d428f882-b191-429a-9e10-15cb840dafb2; Praxis809b7044-1e9c-49ba-aeed-4e60e3479a19.
Anvil web185059c-1793661384 deployed with exact API/Harbor container identities unchanged;
public login assets and API/database health verified. Existing authenticated browser
session preserved; signed-out interaction checked locally, not a fresh hosted login.
After user-renewed Google Cloud sign-in, Praxis web77691856-access-20261102 deployed as
praxis-web-00017-2rh with100%traffic. Public console and partner login verified; actual
hosted partner browser checked recipient/product/entered-email encoding. API and worker
revision IDs unchanged. No email app launched, real email sent or new account created.
README/module-guide links on both published branches and local Markdown links verified.
Review ZIP refreshed to17files including both READMEs. Secret scan481tracked files,
0findings. Private recordings/screenshots, generated files and unrelated edits excluded.

## GitHub check-ins for YC submission — 2 November 2026

User requested completed GitHub check-ins and submission URLs. Published reviewed
Anvil commits throughfd71b95 to existing `codex/anvil-modern-workspace` (its default
branch), and Praxis docs throughbb1c16d8 to existing `codex/praxis-tester-fixes`.
Both repositories are already PUBLIC; no visibility/default-branch change, main merge
or force push. This publication note is included in the final Anvil follow-up check-in.
Tracked-file secret scan:479files,0findings; generic credential-URL matches remain
previously reviewed templates/test defaults. Private voice/video/transcript artifacts,
SDK downloads and unrelated working-tree edits are excluded. No new test or deployment
was needed for this publication-only step; prior validation evidence is preserved.

## Founder voice synchronized — 2 November 2026

User supplied their own narration and authorized synchronization with an exact3:00
final demo. Exported `artifacts/demo-video/three-minute-2026-11-02/Praxis-Anvil-3min-with-your-voice.mp4`:
H.2641920×1080/30fps/5400frames +AAC48kHz mono; both streams and container180.000s.
Source audio200.254667s decoded; shortened20.254667s of low-energy pauses in33 edits,
protecting locally aligned words by120ms. No speed or pitch change. Screen chapters
retimed to actual narration; Benchmarks approximately2:07.68–2:26.50 remains labeled
UI MOCKUP throughout. Original audio and silent-master hashes unchanged.

Local Whisper timing only; recording not uploaded to a transcription service, no
paid-provider calls. The isolated local decoder needed PyAV16.1.0 rather than19 for
compatibility; no application dependencies changed. Full final A/V decode passed;
sampled encoded frames inspected. Final levels-17.31LUFS/-1.22dBTP; no clipping.
Private recordings/transcripts/captures excluded from Git. Voiced output SHA256:
`3f57e02576edea3bc146c589baa32195ab70fab0a011901d5f074142188282e9`.

## Three-minute screen master prepared — 2 November 2026

User is recording own-voice narration and requested independent preparation of the
screen demo. Prepared `artifacts/demo-video/three-minute-2026-11-02/` with16 current
authenticated app captures, labeled title/roadmap cards, a180second storyboard and
`Praxis-Anvil-3min-screen-only.mp4` (1920×1080,30fps,no audio). This is an edited screen
walkthrough assembled from actual captures, not an uncut live task recording.
No provider call, generation, approval or task mutation. Source footage preserved.

Praxis template/rules/human gate and guideline review show the synthetic-demo boundary.
Current KYC history independently displayed three successful user-created trials:
dbcbd33b/Astra,cb229f3c/Gemini,9f42d26e/Claude, each100/100 with complete cost.
Same-package comparison makes no significance claim. Separate Gemini0.008462USD
diagnostic is shown as existing evidence, not replayed. Benchmarks120–145s carries
a permanent editorial UI MOCKUP label plus the app disclosure; roadmap145–180s is
explicitly Planned/Proposed. Own audio and final voiced synchronization remain pending.
Final master verified180.000s,1920×1080,30fps,zero audio tracks; full decode passed
without errors and sampled exported frames were visually inspected, including the
full comparison table and persistent mockup labels. SHA256:
`56375f71f6a6b3760dd6d76831052b84cbdb6c1478eac9d08b8e339f6c2523e5`.
The5PM one-time follow-up now checks this completed screen master and only resumes
voice synchronization if the user's audio is available; no duplicate capture.

## YC founder briefs — 2 November 2026

Replaced the technical YC summaries with one-page founder briefs for Anvil and Praxis,
emphasizing business context, scale, provenance, integrity, expert-authored rules/rubrics/
constraints, rigorous planned SME verification and documented task review. Prior reports
are preserved as separate technical evidence appendices. Working Marketing/Banking
examples are distinguished from targeted expert taskbanks and full verification.
Retired Federal Reserve/RBI officials are proposed expert reviewers where engaged;
no institutional endorsement or confirmed participation is invented. Compliance checks
are planned source/jurisdiction-linked specialist review, not guaranteed legal certification.
Prammana and Thinking Machines are planned beyond December2026, not implemented or
confirmed partnerships. PDF review copies are exactly one page each, rendered and
visually inspected; no runtime code, cloud deployment or paid call in this doc update.
Demo plan point6 now shows the successful Gemini trial rather than presenting503/504
as unresolved. Added a timed founder narration script emphasizing business context,
scale and trust, with visible mockup and roadmap boundaries. User requests own-voice
narration; no custom voice-generation tool is available. Await the user's own audio
recording for synchronization; no voice track or completed recording is claimed.
User set the final demo length to exactly3:00. The demo plan and narration now use a
180second edit timeline with approximately370 spoken words and transition allowance.

## Newly authorized ten-cent Gemini diagnostic — 2 November 2026

User explicitly approved one new `gemini-3.8-flash` diagnostic capped at0.10USD within
the existing50USD budget, no retries, preserve all unknown requests/reservations.
Preflight:53completed calls/730919microUSD actual,6unknown/1673472microUSD reserved,
no active jobs/checks; actual+unknown bounds+new cap=2.504391USD. Unknown fingerprint
`2edf9746ba0cba77823dde6751cf7767f05de05a9bf15680091299b3d3a297a9`.

Current saved Gemini profiles had been changed to `gemini-2.0-flash`. Preserved both;
created separate exact `gemini-3.8-flash` profile (connection3ee319c8), using the existing
anvil-gemini credential version5b949216. No key rotation, provider substitution or
changes to old plans. Initial Run was blocked by Sign in required; ledger call rows,
unknown rows and spend windows were identical afterward. User then confirmed signed in.

Launched once via normal UI at4:22:53PM Chicago: group
`4a7a2820-60ef-43df-be4e-81af262613a7`, check
`5f18d49e-bd8c-4417-950e-c83d36717220`, synthetic GOLDEN-MARKETING1.1.0. One model,
one repetition, one maximum agent step/call,2048output tokens,300s episode,180s request
timeout,0.10USD cap, estimated0.033024USD ceiling. This is a bounded provider diagnostic,
not a general model-performance qualification.

**Succeeded** at4:23:39PM Chicago. Exactly one provider-origin call, no retry:
`a7929dd9-a95a-4d68-92b0-d32dc741cf3f`,22:23:07.061176→22:23:23.271008UTC,
returned model `gemini-3.8-flash`, finishSTOP. Prompt1177 + candidate58 + thought1963
=3198total tokens; billed output2021, actual8462microUSD (**0.008462USD**), below0.10USD.
Generated verifier reported100/100, no hard failures, all five Marketing checks passed;
this is synthetic single-trial evidence, not expert calibration or a ranking claim.
The previous failures remain unreconciled; success does not establish their cause or
eliminate future service errors. No source change or provider retry was needed for
this new successful trial; the existing180s request/LOW thinking configuration was used.

Postflight:54completed/739381microUSD actual +6unknown/1673472microUSD bounds =
2.412853USD, below the unchanged50USD. All six original unknown rows, fingerprint and
every pre-existing spend window are byte-for-byte/field-equal to preflight. No active
jobs/checks remain. Screenshot `artifacts/test-runs/gemini-ten-cent-success.png`.
This one-new-diagnostic authorization is now exhausted; do not launch another call.

## Gemini model-name hypothesis checked — 2 November 2026

User suspected a model-name error. Google's current model documentation lists the
stable ID `gemini-3.8-flash`, structured output and LOW/MEDIUM/HIGH thinking support.
The deployed SDK already sends that exact ID and LOW thinking for structured calls.
An authenticated, single read-only GET to
`https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash`, using the
credential bound to failed check `a551120f-ce02-4094-97f0-2bda86b313ea`, returned HTTP200,
name `models/gemini-3.8-flash`, `generateContent` supported, input limit1048576 and
output limit65536. Zero inference requests, zero database writes. No secret/raw
provider error body printed. The model-name/access hypothesis is ruled out for that
credential at this check; this does not establish generation availability/recovery.

Current evidence remains Google503/UNAVAILABLE and504/DEADLINE_EXCEEDED from prior
generation. No justified source fix identified from this model-name investigation;
do not silently substitute models, add inference retries or release unknown holds.
The previously authorized single diagnostic is exhausted. A fresh paid diagnostic
requires new explicit exact-model/budget authority through existing app controls.
References: https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash and
https://ai.google.dev/gemini-api/docs/api-errors.

## Approved two-page benchmark mockup — 2 November 2026

User clarified the exact 11:30 AM reference, confirmed the recovered comparison mockup,
then requested the library screenshot as page one and domain clicks into page two.
Final instruction explicitly keeps this UI-only; full functionality is deferred.
Both pages carry a persistent, prominent UI MOCKUP disclosure for all viewers and
recording; the comparison table additionally says Mock data. No production write
workflow is linked from the preview.
Library + `/benchmarks/{banking,marketing,commerce}` previews share workspace light/dark
tokens, teal actions and stable model colors. Comparison, protocol, heatmap, failure
inspection and review-loop controls display illustrative details only. No model calls,
record writes, automatic SME assignments, GDPVal integration or fake live results.
GDPVal stays Planned with the earlier user target before 11 December. Existing catalog
is preserved separately at `/benchmarks/catalog`, with no mockup action into writes.

The intermediate library-only image `259ec26-1793656925` built successfully but was
not deployed after the reference clarification. Browser checks for the two-page flow
and light/dark themes passed. Final `pnpm check` passed (lint, formatting, TypeScript,
production build, generated API contract); final browser journey passed 1 test in
9.3s, including prominent mockup disclosure and retained catalog behavior. Screenshots
`benchmark-library-final.png`, `benchmark-detail-light.png`, `benchmark-detail-dark.png`
under ignored `artifacts/test-runs` inspected. Secret scan: 471 tracked files, 0 findings.
Additional final mock-only browser checks passed (1 test, 10.8s): all three domain
routes, sticky disclosure visible after scrolling, no project mutation requests from
mock controls, and both light/dark screenshots. UI-only web image
`e3f2772-1793657471` is deployed; Cloud Build
`89d5fa10-9e6d-4b24-b420-413c94f16827` succeeded. Exact web image/running state and
unchanged API/Harbor container identities verified. Authenticated live browser verified
library→Banking comparison, prominent UI MOCKUP/Mock data labels and GDPVal Planned.
API/database readiness passed. Pre/post unknown rows, spend windows, call totals and
runtime gates are identical. No provider request or reservation change by this rollout.

## Benchmark design correction — 2 November 2026

User rejected the catalog-first page as unlike the intended UI and explicitly requested
a mocked-up Benchmarks page. Added a default interactive design preview: domain cards,
search/filter, definition details, task-profile form, illustrative ranked recommendations
and suite composition. Every count/fit score is explicitly mock data; preview actions
make no API calls, persist no records and dispatch no models. Existing canonical Factory
remains under Connected workflow. This is a new interpretation of the product UX spec;
the earlier intended visual reference has not yet been located or supplied.

TypeScript, production web build and formatting checks passed. Browser journey passed
(1 test, 7.9s): domain filtering, suite selection/summary and complete connected Factory
workflow including reload. Initial browser launch was restricted; approved rerun found
two mismatched test selectors, corrected to observed accessible roles/names. Screenshot:
`artifacts/test-runs/benchmark-preview-library.png`. Deployment verification is pending;
no additional paid inference is authorized.

## Benchmarks live verification — 2 November 2026, 3:58 PM Chicago

Application checkpoint `b0eec40` deployed to the existing host as
`b0eec40-1793655919`; Cloud Build `7e6ac130-886d-4491-a6c3-d349e7561b7d`
succeeded. Exact running API/web/Harbor images verified. Authenticated live browser
verified modern Benchmarks navigation, six executable task candidates, catalog/profile
controls and truthful missing diagnostic-prerequisite guidance. Full Factory workflow
was verified locally, not fabricated in this hosted Harbor-only project.

Deployed SDK success/503/504 controlled proofs and native Harbor/tool/private-grader
roundtrip passed: zero provider calls, zero database writes, no model performance
claim. Original Harbor-only gate restored after idle checks; ordinary live inference
and real email remain disabled. Post-rollout unknown rows, all spend windows and call
totals are identical to pre-rollout; six unknown reservations retained. Fingerprint:
`2edf9746ba0cba77823dde6751cf7767f05de05a9bf15680091299b3d3a297a9`.
No additional diagnostic or ambiguous-request retry. Gemini remains unverified.

Both repositories have local reviewable check-ins; no push by this task. Praxis docs
checkpoint `b289d215` additionally requires professor/guide verification for every
sample before publication. Unrelated edits and existing demo videos preserved.

## Modern Benchmarks / YC documentation — 2 November 2026

User requested the missing modern Benchmarks page, module definitions/distinctive
features for both apps, a30-day product/SME recruitment roadmap and check-ins. Added
modern navigation and `/p/{project}/factory` redirect, reusing the existing Factory
API/registry. The page separates actual Harbor task candidates from static diagnostic
catalog metadata; confirmed profiles, registration, recommendation, Suite and gap
drafts retain exact versions and server authorization. No full expert TaskBank,
benchmark release, new rights or model performance is implied. Contract:
docs/build/10-MODERN-BENCHMARK-INTEGRATION.md.

YC entry point: README → docs/product/MODULE-GUIDE.md, verified reviewer sign-in guide,
docs/generated/yc-review-2026-11-02.md and docs/build/11-30-DAY-ROADMAP.md. The roadmap
plans the Anvil→Praxis SME review assignment→Anvil results API, not implemented by this
increment. Target200–500 independently expert-authored samples per Marketing/Banking/
Commerce taskbank; existing KYC/AML/fraud goldens are synthetic reference points.
Wharton/Harvard via Bodhium and Banking-network channels are proposed recruiting routes,
not confirmed faculty participation, partnerships or endorsements. No outreach sent.
Praxis documentation-only checkpoint eeb4baea is on its current
codex/praxis-tester-fixes branch; no branch switch or unrelated app change by this task.

One-time5PM America/Chicago demo-recording wakeup scheduled for2November; actual
recording must be verified, not assumed. Script: docs/build/12-YC-DEMO-PLAN.md.

Gemini diagnostic556689f is deployed as556689f-1793654382; Cloud Build
99d8ea3c-935d-4781-b43b-f97551a03a04 succeeded. Exact running API/web/Harbor images,
API/database/TLS/OIDC and public Admin404 verified. Deployed success/503/504 SDK mocks
and native Harbor/tool/private-grader smoke passed with0 provider calls/0 fake model
results. After explicit user approval and actual fresh sign-in, exactly one
agent-initiated Marketing diagnostic ran: group25b42364-41f8-4bb0-adea-d72c5fbf4d80,
check515b13dc-7885-4aa1-a63c-c524af8df369, cap0.35USD (below approved0.50), estimated
ceiling0.33024. First and only call returned HTTP504/DEADLINE_EXCEEDED in89.495s;
actualcostnull,33024microUSD retained. Four original unknown rows were identical
before/after. No retry. Then user-created group8248cb16 produced Astra/Claude successes
and Gemini503/UNAVAILABLE in7.002s; it too remains unknown with reservation retained.
Latest read-only total:53completed/730919microUSD actual +6unknown/1673472microUSD
bounds =2.404391USD, below the existing50USD. No agent-launched extra diagnostic.

Local timeout mitigation: newly created exact Gemini3.8Flash plans allow180s/request
instead of90; each tool-agent call is clamped to the episode time remaining. Other
models keep90s; old plans, tokens/calls/budgets and no-retry behavior are unchanged.
Run dashboards and task logs explain safe HTTP503/504 evidence rather than only the
generic Harbor wrapper. No live recovery claim; longer timeouts do not repair503.

Verification so far:348 unit tests passed;2 Node UI policy tests passed; Factory API
1 passed; combined execution/Factory16 passed/1 optional native skip; modern Factory
browser1 passed/6.2s including redirect, full workflow and saved-profile reload.
Final related browser suites:4 passed (45.9s): Benchmarks full flow, run comparison,
framework/preset state and multi-model preparation without launch. Full three-golden
native import/Harbor/notebook roundtrip:1 passed (301.73s), covering3 task imports,
controlled native evaluation trials and notebook successors. No external model calls.
Final exact-source `pnpm check` passed lint/format/types/production build/API contract.
Initial integration attempt was blocked by local DB permissions; approved local rerun
passed. Initial format check failed on2Python/3TS files; formatting repaired via
apply_patch and production check subsequently passed. Existing Authlib/Alembic/Node
module-type warnings remain nonfatal. No secret/raw-log/private-data check-in, cloud
paid retry or automatic unknown-reservation release occurred.

## Gemini diagnostic hardening — 2 November 2026

Local source checkpoint556689f saved; secret scan460 tracked files/zero findings.
Corrective deployment and new paid test remain NOT RUN. Automatic approval review
rejected the cross-chat request to deploy556689f and run a new Gemini3.8Flash diagnostic:
the exact production deployment and new0.50USD diagnostic cap require explicit user
confirmation. No indirect execution or alternate paid path was attempted. User asked
to approve this exact existing-host rollout/test while retaining all unknown bounds
inside the unchanged50USD total. Do not dispatch until that answer and normal run
admission succeed. Latest read-only aggregate:47 completed calls/646810microUSD actual,
4 unknown calls/1607424microUSD reserved; unknown actuals remain null. Outstanding
group reservations must also be checked before any newly admitted diagnostic.

User requested repair/testing without replaying unknown request96fd0ad0 or increasing
the existing50USD budget. Read-only deployed evidence confirms its first request ended
after89.68s under a90s request deadline, with provider_error_after_dispatch and no
retained HTTP status, response, usage or provider request ID. This proves a provider5xx
path, not the exact5xx or a confirmed timeout cause. Original request/state and33024
microUSD unknown reservation remain unchanged. No provider call made by this local fix.

Provider5xx results now retain only integer HTTP500–599 and allowlisted Gemini RPC
status labels. Reconciliation preserves these bounded fields, excludes messages/raw
bodies and keeps execution_unknown, actual cost null and no automatic retry. Existing
historical records are not rewritten. This is diagnostic hardening, not yet a claim
that live Gemini service availability is repaired. Existing Gemini3.8LOW thinking and
token ceilings are unchanged; official current docs confirmLOW is supported.

Verification: focused provider/execution/error suites94 passed; full `pnpm test:unit`
338 passed (4.45s); isolated `test_workspace_execution.py`15 passed/1 skipped (13.18s),
the optional native Harbor test was not opted in. Ruff check/format and scoped diff
checks passed. Existing Authlib/Alembic deprecations remain. Exact integration command:
`python3 -c 'import scripts.local as l; l.run([str(l.PY),"-m","pytest","services/backend/tests/integration/test_workspace_execution.py","-q"],env=l.env())'`.
Cloud/live verification remains pending coordinated deployment and a separate newly
authorized bounded diagnostic. No unknown retry, original-ledger release, model switch,
budget increase or unrelated source modification is permitted by this checkpoint.

## Claude repair rollout resumed — 2 November 2026

The user's initial GCP sign-in confirmation still left Anvil's isolated credential
store unable to refresh. Started an account-pinned OAuth flow against the absolute
Anvil configuration directory; user completed Google's identity verification.
Verification code transferred directly to the waiting CLI without chat disclosure;
temporary private transfer file deleted. Same existing account/project, no IAM or
sibling credential changes. Refreshed cloud reads succeeded.

Read-only predeployment ledger:37 completed golden-source requests cost449023
microUSD;3 original unknown requests retain1574400 microUSD with actual cost null.
All prior new groups show two Astra successes, one known Claude failure and three
cancelled trials; no dispatching request. Original unknowns/history/reservations
unchanged. Exact evidence `/private/tmp/anvil-claude-budget-before.log`.

Deployed clean source0f63334 as0f63334-1793652009, Cloud Build
bcd3323a-90d9-4310-b1f5-759cab46861f; log
`/private/tmp/anvil-claude-format-deploy.log`. Cloud Build, exact API/web/ordinary
worker/Harbor images, API/database/TLS/OIDC, web307 and public Keycloak Admin404
passed. VM boot disk14GB free. Deployed Claude native JSON-schema SDK software
proof passed nested-action preservation and one controlled request,0 provider calls/
0 DB writes. Native tool-agent/gateway/private grading roundtrip passed, including
the separate0.375 software grading witness; no fake model result persisted.
All three actual generated packages requalified: Marketing10 fixtures/7 source QA/
2 tool contracts; KYC6/7/4; Fraud5/7/4. Native Harbor passed for each. Logs:
`/private/tmp/anvil-cloud-claude-format-smoke.log`,
`/private/tmp/anvil-claude-golden-cloud-smoke.log`,
`/private/tmp/anvil-claude-native-cloud-smoke.log`.
Restored the previously authorized Harbor-only gated flag after qualification;
API/database ready, Harbor gated, ordinary inference/email disabled. Paid comparison
incomplete. Marketing saved group shows Ready to run. Automatic approval review
rejected Run because actual fresh Anvil Admin sign-in after the final rollout was
not confirmed. Google verification refreshed GCP only. No indirect workaround or
provider dispatch attempted. User asked to sign out/in to Anvil and confirm; use
the three saved matched groups after that confirmation, without another deployment.

Valid cross-model comparison binds the adapter digest. A repaired matched baseline
must use fresh groups, preserving previous results. Allocation15USD/task,45USD total
plus0.449023USD known costs plus1.5744USD unknown bounds =47.023423USD maximum,
within the user's unchanged50USD ceiling. Forms prepared with exact approved three
models,2 repetitions,2048 output tokens,10 steps and300s. Saved against repaired
runtime: Marketing ca4d3b45-efdd-4d45-89a5-e548d342e95b;
KYC9ac40a4a-f284-431c-8736-29b98ce9f8dc;
Frauda2f3216a-424b-404c-b63d-474307a30617.
No further paid request until qualification and normal recent
Admin sign-in admission. First verify Marketing's repaired Claude/Gemini path before
launching the other two groups. Never retry original unknowns or pool adapter versions.

## Live comparison progress and Claude format repair — 2 November 2026

Fresh user sign-in admitted all three saved15.90USD groups through the actual Run
UI at20:08–20:09UTC. Exact Astra model/usage accounting now succeeds with the
documented cache breakdown. Both Astra repetitions completed on all three tasks.
Marketing trial2a2d5a0c dashboard verified100/100, complete recorded0.049853USD,
real read_data/save_result trajectory, output artifact and immutable task/rubric/
generated-code/environment/model snapshots. This is a real model result on an
original synthetic task, not a fixture performance claim or broad benchmark.

First Claude trial in each group failed. Marketing request costs are known
(0.028456USD), with both calls completed, not unknown. Read-only runner diagnosis:
first response is a tool action; second is744 bytes of non-JSON text. Existing
Anthropic adapter omits structured mode while OpenAI/Gemini request JSON output.
All remaining nine queued trials were cancelled through the normal UI; all six
Astra successes and three Claude failures remain immutable. No automatic retry.

Local repair uses Claude's documented native output_config.format closed JSON
schema with a single serialized-JSON string field, accommodating arbitrary nested
task dictionaries without adding private evaluator schemas or forced tool use
(unsupported by Opus5.5). Deterministic decoding accepts only an exact valid object;
never extracts an action from prose, changes grading, or alters refusal/truncation,
usage, model binding, budgets or one-attempt transport. Tests:332 units and full
pnpm check passed. Execution integration16 passed in55.87s. Full three-golden
import/native-Harbor controlled-response regression is running. Not deployed/live-proven.
Initial full golden regression failed with TimeoutExpired during notebook successor
environment validation (212.63s); no test containers remained. An isolated rerun with
unchanged limits passed all11 checks, including all3 golden imports,18 native
controlled-response evaluation trials and3 ready notebook successors. The earlier
timeout remains recorded as an environment failure, not silently erased. First log at
`/private/tmp/anvil-claude-format-golden-integration.log`; rerun log at
`/private/tmp/anvil-claude-format-golden-rerun.log`. Source repair0f63334 is checkpointed
and pushed; clean release checkout `/private/tmp/anvil-claude-format-release`.

GCP credential refresh now fails with reauthentication required. User asked to run
Anvil's own scoped gcloud login; do not substitute sibling credentials. Continue
local checks while blocked. Actionable login instructions emailed to the previously
authorized admin@adi-labs.ai address, without secrets. Current deployed release remains4e11331, healthy and
Harbor gated. No rollout until no active provider calls and credentials restored.
After repair qualification, run only the remaining authorized Claude/Gemini trials
in explicitly bounded groups; preserve all failed/unknown history and verify total
known cost plus unresolved bounds plus new caps stays<=50USD. Do not rerun Astra
or the three original unknown requests. Full three-model comparison is incomplete.

Comparison qualification caveat: the immutable comparison signature includes the
adapter code digest. Old Astra results cannot silently be pooled with results from
the repaired Claude adapter. Preserve this check. Before any further dispatch,
reconcile the exact known costs and select a bounded, genuinely comparable protocol;
if a new matched baseline is needed, explain that change rather than claiming an
old/new cross-adapter comparison is valid. Original unknown requests are never retried.

## Accounting fix cloud rollout — 2 November 2026

User explicitly requested deployment and completion of the three golden evaluations
within the original shared50USD cap. Release4e11331-1793649052 is running in the
API, web, ordinary worker and Harbor worker; Cloud Build
d1bc1b42-4ee3-40f6-be70-0586e75a02a0 passed. Initial rollout failed on full VM boot
disk. Removed only inventoried obsolete Anvil application image caches (recoverable
from Artifact Registry), retaining running/prior rollback releases, all golden
environments, containers and volumes.18GB free; resumed the same metadata startup,
which exited0. API/database/TLS/OIDC ready; public Keycloak Admin remains404.
No new paid request has been made during this rollout. After qualification, restored
the previously authorized Harbor-only flag. API/database ready, Harbor gated;
ordinary inference and email remain disabled.

Deployed native tool-agent/process/gateway/private grading protocol smoke passed
with0 provider calls and0 database writes. Accounting witness passes on cloud.
All three actual retained generated bundles passed their Docker tool contracts,
fixtures, source QA and native Harbor smoke: Marketing10 fixtures/7 QA/2 tools;
KYC6 fixtures/7 QA/4 tools; Fraud5 fixtures/7 QA/4 tools. These are software checks,
with0 provider calls/0 DB writes, not completed paid model comparisons. Logs:
`/private/tmp/anvil-accounting-rollout-resume.log`,
`/private/tmp/anvil-accounting-running-images.log`,
`/private/tmp/anvil-accounting-golden-smoke.log`,
`/private/tmp/anvil-accounting-native-smoke.log`.

Read-only ledger confirms all golden sources have exactly3 unknown provider calls,
total request bounds1.5744USD, actual costs unknown. Other15 original trials are
cancelled. Original reservations/history remain unchanged. Continuation allocation:
at most15.90USD per task (47.70USD total); plus1.5744USD prior unknown exposure gives
49.2744USD maximum. Saved new drafts do not constitute paid launch or performance.

New drafts: Marketing6ad5d00e-54f5-43b2-85b5-3a7593105c1a,
KYC595b95ab-490f-44b9-9988-b0e2631c7db0,
Fraud373c126f-1a13-40d7-a79b-f969f8748b65. Three exact approved models, two trials
each,2048 output tokens/10 steps/300s,15.90USD per group. Marketing UI readiness
passes; Run returns `Please sign in again to authorize this run budget`.
Fresh user sign-out/sign-in requested only after final qualification. No bypass,
paid retry, request settlement or unknown reservation release performed. Source
fix4e11331 pushed to existing codex/anvil-modern-workspace branch; no main merge.
Next: after actual fresh user sign-in, launch saved Marketing draft and verify the
first provider response before launching the other two. Stop on another unknown;
preserve all evidence and never relaunch the three original uncertain requests.

## OpenAI usage accounting repair — 2 November 2026

All three cloud golden imports are Ready, but real evaluation comparisons are
NOT complete. Each task dispatched one Astra request and stopped with
`response_model_or_usage_not_admitted`; all three outcomes remain unknown.
Read-only cloud verification confirmed the other 15 trials cancelled, with no
Claude or Gemini dispatch. Original reservations remain intact; actual charges
and request IDs are unavailable. Scoped provider log inspection did not recover
the three responses. Do not retry or retroactively classify these calls.

The documented nested cache-write lifetime breakdown reproduced a parser
rejection. The repair validates exact counter types, totals and admitted 30-minute
pricing, rejects unadmitted lifetimes, and retains only safe response/model/token
metadata for future reconciliation failures. It does not relax exact model
binding, budget reservation or the unknown-outcome no-retry gate. This is
consistent with the observed failure, not proof of the lost original payloads.

Validation: 323 unit tests passed; 16 workspace execution integration tests
passed (53.88s), including unknown metadata privacy and no-retry regression;
`pnpm check` passed; Ruff check/format passed for all five changed Python files.
Evidence: `/private/tmp/anvil-usage-unit.log`,
`/private/tmp/anvil-usage-integration.log`, `/private/tmp/anvil-usage-check.log`,
and `/private/tmp/anvil-live-call-status.log` (local, not committed).
Repair is local pending rollout; cloud remains c2d9792. Next: deploy the reviewed
repair with no active requests, then resolve authorization/accounting for a new
diagnostic before any further paid dispatch. Never release unknown reservations
or substitute a successful fixture result for a real model result.

## Cloud native process tracking — 2 November 2026

Deployed c2d9792-1793644383; Cloud Build65946f59-c809-4980-8b4d-3a1792792c1e
and API/TLS/OIDC startup passed. Final-source import integration rerun:11 passed
in335.33s, including all3 goldens/18 controlled trials. Actual deployed native
tool-agent smoke passed Linux process identity, gateway callback, real container,
empty-output grading and a separate nonzero0.375 software grading wire witness.
Both standalone checks made0 provider calls and0 database writes, with
model_performance=false; no fake evaluation result persisted. Harbor-only gate
restored after no active generation; API/database ready, ordinary inference off.
Both prior failed trials have0 provider-call rows; remaining trials cancelled.
Current saved groups: Marketing30bbd998, KYCce3b108d, Fraud208d45b3, each16.66USD.
Run attempt blocked by automatic approval review because fresh sign-in after final
deployment was not confirmed and the600s authorization window may have expired.
No workaround/indirect dispatch attempted. Fresh user sign-in required; paid model
comparison remains incomplete. Do not redeploy/restart once requests are active.

Fresh sign-in admitted saved Marketing group5acd39e7. Native agent failed during
process tracking; workspace contains task/runtime.log but no process.json. Confirmed
cloud slim image has no ps utility, while /proc is available. Process identity now
uses Linux boot ID/PID/start tick without an external binary, retaining ps fallback
for local non-Linux hosts. PID-reuse regression,313 units and full production check
passed. A cloud native tool-agent/gateway/empty-output grading software smoke has been
prepared with a controlled done action, zero provider calls and no database writes;
must pass before requesting another live launch. This is not model performance.
No completed real evaluation claim. Source imports remain Ready. Latest failed
trial f7a223b7 is under read-only provider-ledger verification before recovery.

## Cloud live-trial work-volume repair — 2 November 2026

Deployed850c7a1-1793643419 after backup anvil-pre-workdir-20261102 completed.
Cloud Build d6d2704a-a25a-4c4e-b6da-f70ecced29db succeeded; API/web/Harbor worker
actual image tags verified running850c7a1. API/database/TLS/OIDC ready; ordinary live
inference disabled, Harbor-only gate restored after verifying no generation active.
All3 new comparison groups saved with exact approved3 models,2 repetitions,2048 output
tokens,10 steps,300s and16.66USD each (49.98USD combined). Marketing5acd39e7,
KYCce3b108d,Fraud208d45b3. Paid launch blocked by normal600s recent-sign-in check;
fresh user sign-in requested. No paid evaluation result is claimed. Do not create
replacement groups or reset caps; use these saved groups after actual reauthentication.
Earlier zero-provider-call failure/cancelled children and reservations remain retained.

All3 golden sources are now Ready in cloud with real generation; Marketing reused
retained code at0.071888USD, KYC generated/qualified, Fraud generated at0.052005USD
and qualified. Saved keys verified; Astra/Gemini immutable versions corrected to
the exact approved IDs. Harbor preset with all3 models saved. First Marketing group
fcb9472c failed on trial1 before any provider call (read-only ledger query returns
zero call rows). Other5 trials cancelled through normal UI; failed evidence retained.
Readiness and exact binding pass, but tool-agent execution hardcodes read-only
/app/.local/harbor-checks instead of configured /var/lib/anvil/harbor-checks.
Shared work-directory helper now used by both trial paths. Cloud read-only-authority
regression,312 units and full production check passed. Deployment and live recovery
pending; do not describe this as18 completed paid trials. No ambiguous dispatch retry.

## Live import coverage repair — 2 November 2026

927d82e coverage repair deployed as927d82e-1793641835; Cloud Build
d74a48a4-8d2f-4557-8995-254905b2eb8d succeeded, startup/API/TLS/OIDC checks passed.
Backup anvil-pre-coverage-20261102 completed. UI Test again exposed a separate
PermissionError: two root-worker artifacts were0600 UID0, API UID10001. Existing
project artifacts otherwise UID10001/0600. Root writer now preserves artifact-volume
owner, keeping files0600/folders0700; non-root writers never chown.311 units and full
production check passed. Narrow repair of the two existing root-owned project files
authorized; no content/hash/database modifications. Ownership rollout/retest pending.

User reported cloud generation failure for M-BUDGET after $0.071888 accounted cost.
Read-only inspection of retained revision8047a75d confirms its rule references
over_limits, whose expected_checks already contains M-BUDGET but documentary covers
omits it. Validation now reconciles that redundant omission only from an existing
explicit assertion; no expected outcome, fixture, code or business rule is invented.
Unknown test references and references with neither declared nor asserted coverage
remain rejected; positive/negative assertion and isolated execution checks remain.
Generation prompt explicitly explains fixture-ID/covers/assertion consistency.
Final309 units and full pnpm check/production build passed. All11 import-pipeline
integration checks passed in334.98s: all3 goldens generated,7+7 grading/withheld cases
each, native Harbor smokes,18 controlled-provider evaluation trials and3 notebook
successors. First integration attempt omitted Docker opt-in/socket and failed; rerun
used ANVIL_TEST_HARBOR=1 and the verified existing local Unix socket, with no security
control removed. Cloud rollout and real model evaluations remain pending. Do not call
this deployed or the golden live journey complete. Dockerfile/Compose already emitted
by the compiler; tests verify pinned image and isolation files explicitly.

## Gemini qualification follow-up — 2 November 2026

Official Gemini3.8 Flash supports LOW/MEDIUM/HIGH thinking levels; the existing
structured adapter's zero thinking-budget request was not an appropriate3.8 control.
For exact gemini-3.8-flash only, use SDK ThinkingLevel.LOW and retain2048 output ceiling,
thought-token accounting, exact returned-model binding and one-attempt transport.
Wire-contract regression accepts the SDK's protobuf field spelling and rejects any
thinking-budget override. First assertion expected camelCase while installed SDK
uses thinking_level; corrected the test, not the runtime security checks.
Passed305 units and full pnpm check/production build. No dependency or SDK install.
This is compatibility qualification, not a successful live Gemini call.

Anvil025cbff is deployed, protected snapshot anvil-pre-live-demo-20261102 READY,
generation key metadata probe200 confirms gpt-6.1-sol and gpt-6-astra available,
zero inference calls. On the new Harbor image all3 golden environments passed their
2/4/4 tool contracts,7 verifier fixtures and7 held-out QA cases each plus native nop
smokes, zero model calls. Harbor-only runtime is gated; ordinary inference/email off.
All3 attempted generation submissions were refused by the fresh-sign-in gate; no
import revision or paid request exists. All3 evaluation credentials remain absent.
User asked to sign in and save keys; actionable input email sent to admin@adi-labs.ai.
Gemini stable pin approval is separately pending. Do not weaken recent authentication,
admission or exact model binding to meet11:00CST (17:00UTC). Overall evaluation ceiling
is50USD across3 task groups,2 repetitions/model,18 trials; each agent run can contain
multiple provider calls, bounded by10 steps and the aggregate caps, not18 API requests.

## YC live-demo preparation — 2 November 2026

User authorized daytime work toward 11:00 America/Chicago, existing-target releases,
real golden evaluations with gpt-6-astra, claude-opus-5-5 and Gemini Flash latest,
two repetitions/model/task, one combined evaluation cap of $50 (18 planned runs).
Generation retains its separately authorized gpt-6.1-sol $10/whole-import cap.
Gemini alias must resolve and bind a concrete supported version before comparison;
do not silently admit an unknown price/version. No live evaluation has run yet.

Cloud project credential storage implemented using the existing fixed Secret Manager
resource and workload grants: exact disjoint generation/project binding shapes,
canonical project/credential/version IDs, provider checks, immutable private locators,
no plaintext index, readback binding checks; existing Admin/project/recent-signin gates
preserved. No new IAM or public credential endpoint. Added verified standard Opus5.5
and Gemini3.8 Flash cost support; aliases remain unpriced until resolved/pinned.
Sources: https://platform.claude.com/docs/en/about-claude/pricing and
https://ai.google.dev/gemini-api/docs/pricing (2 November); no cache/fast-mode controls
introduced. Existing cache/usage guards and budget reservation remain in effect.

Passed: 304 units, three credential API integration tests (including managed-cloud
write/readback metadata, rotation and access denial), production pnpm check/build.
First integration attempt could not reach DB under restricted execution; authorized
local-DB rerun passed. A renderer experiment failed its disabled-by-default regression
and was withdrawn; deploy still defaults all paid dispatch off, with separate explicit
runtime activation only after user-approved models/cap and application admission.
Formatting failures corrected before final check. Deployment and paid checks pending.
Preserved unrelated AGENTS/runbook edits, generated next-env and existing demo video.

## YC release complete — 1 November 2026 (America/Chicago)

Anvil application ec210a9 (`ec210a9-1793593400`) is deployed on the existing host;
API/web/Harbor images independently match the new tag and run. Modern-only root,
legacy redirects, TLS/OIDC/login-form checks passed. Managed generation credential
transferred by stdin directly to Secret Manager and bound readback verified; cloud
gpt-6.1-sol cap exactly$10/import. Local$20 setting unchanged. Runtime generation=true,
paid evaluation=false. All3 cloud v1.1.0 goldens passed actual MCP/tool contracts,
7 generated fixtures +7 held-out QA each and native Harbor nop smoke (zero model calls).
Final modern browser suite14 passed in1.0m after fixing two ambiguous test selectors;
301 units and production checks passed. See docs/generated/yc-release-2026-11-01.md.

Praxis ddc8446b /yc-ddc8446b-20261101 deployed to all four existing services, migration
praxis-migrate-2qpbs succeeded, existing users/data preserved with demo setup skipped.
Version, console/candidate availability and `/readyz` DB/Redis checks passed.121 shared,
452 API tests and typechecks passed. Both repositories PUBLIC; reviewed release branches
pushed explicitly, README/architecture/test docs updated. Praxis default main received
documentation only, without changing its default-branch setting or merging application
history. Backup receipts: SQL1793593073237 SUCCESSFUL; anvil-pre-yc-20261101 READY.
Classic Git comparison remains untouched; unrelated AGENTS/cloud-runbook edits and SDK/
video artifacts preserved. First Anvil startup/pull failed; retry and nested mount repair
succeeded, and image-identity checks now prevent falsely certifying an old healthy version.
No paid model smoke calls, email, data reset or volume deletion. Authenticated cloud user
workflow/live model quality remains not-run; use assigned account for sign-in.
Requested rollout is complete: future night checkpoints should not repeatedly redeploy.

## YC existing-target release underway — 1 November 2026

Both GCP authentications verified. User authorized public repositories and rollout;
only installation code generation may spend (gpt-6.1-sol,$10/import), evaluations off.
Modern-only entry/legacy redirects implemented; classic Git baseline preserved. Added
scope-bound Secret Manager generation storage with private locator indexes, workload
identity, fixed secret resource and per-secret version-add/access grants. Shared worker
temporary path supports host Docker bind mounts without granting API Docker access.
Verified301 units,4 focused real-browser journeys, web TypeScript, production pnpm check,
secret scan and shell syntax. Praxis121 shared +452 API tests and typechecks passed;
expired-session null guard and explicit skip-demo-setup added. Both pre-release backups
completed: Praxis SQL1793593073237 SUCCESSFUL; Anvil snapshot anvil-pre-yc-20261101 READY.
Cloud generation secret resource created, no key value logged/published. Rollout/key
transfer and final deployed verification remain pending. No paid smoke calls authorized.

## Next authorized scope: YC public release — 1 November 2026

User confirmed public Anvil/Praxis GitHub repositories, rollout to existing GCP targets
and budgets, modern-only Anvil journey, concise architecture/test READMEs, and generation
only (gpt-6.1-sol,$10/import) with secure cloud key transfer. Paid evaluation remains off.
See docs/build/09-YC-PUBLIC-RELEASE.md for exact decisions and release gates. Both GCP
logins require browser reauthentication; GitHub works. Nightly automation updated to
this scope. No repository visibility change, push or cloud mutation performed yet.

## Nightly regression checkpoint — 1 November 2026, 22:05 America/Chicago

Resumed completed modern-workspace scope at8f53891; no feature expansion. Tonight's
deadline remains2 November06:00 America/Chicago. Passed `pnpm test:unit` (299, one
existing Authlib warning), `pnpm --filter @anvil/web exec tsc --noEmit`, and
`pnpm exec playwright test tests/e2e/golden-executable-import.spec.ts tests/e2e/task-run-history-comparison.spec.ts`
(3 passed in17.0s). Classic comparison remains3a17429c3e7bfe0314361dda5209ce890d96c8e3.
Preserved unrelated AGENTS/cloud-runbook edits and untracked user-requested demo-video
artifacts. No paid dispatch, cloud change, push, service restart or new live-result claim.
Full production rebuild/native integration not repeated this checkpoint: native3-golden
acceptance just passed in291.81s; active local app and separately authorized user generation
settings were left intact. No new actionable failure or user action from this checkpoint.

## Live generation clarification repair — 1 November 2026

The Marketing live model requested tool-response semantics and harness responsibilities
missing from the prompt. Added isolated safe-tool preflight before paid dispatch: actual
MCP result shapes plus bounded operational status/path markers reach generation; business
response values, prohibited tools and private QA remain excluded. Prompt now specifies
parsed asset inputs, completed/denied events, result-vs-envelope, harness reset/persistence
and no invented scoring IDs. Missing business semantics still block; unresolved is never
silently cleared. Added privacy/prohibited-tool regression. Verified299 unit tests,
`test_import_pipeline.py::test_all_three_goldens_generate_validate_publish_and_notebook_roundtrip`
(1 passed in291.81s, covering all3 goldens,18 native Harbor trials and3 notebook successors,
controlled providers), web TypeScript, Ruff/format/Prettier/diff checks. Restarted only
idle import worker; app HTTP200. No live retry initiated or spending limit changed.
User's current binding allows20 calls,2 used; old clarification reports remain historical.

Generation-limit diagnosis: the user's Marketing import spent $0.066990 of $10 but
exhausted its configured one-call limit. Its first live response requested clarification
about tool response schemas; it did not produce a Ready package. Split future call-limit
errors from budget-limit errors; retained legacy reports explain both. No cap/call-limit
changes or retry made.298 unit checks, Ruff, scoped Prettier and diff checks passed.

Task readiness visibility: green badges now explicitly mean a validated executable is
available (Ready to run); ungenerated/active tasks use amber Not ready indicators and
failed generation uses red. Unprepared tasks use neutral Complete setup links instead
of green Run buttons. Detail/Run/import views expose readiness separately from progress.
Run admission still checks model credentials, server controls and budget; package
readiness does not bypass those checks. Verified web TypeScript, golden browser tests
(2 passed, all three ungenerated tasks), formatting and diff checks.

Live-progress visibility follow-up: the checklist is now visible before generation
starts, labelled Live import progress, and receives focus/scroll when submission starts.
Previously it appeared only once starting/active/revision state existed. Verified web
TypeScript and golden browser tests (2 passed); no model request was made.

## Live import progress — 1 November 2026

Import & generate now immediately displays submission activity, elapsed time, and an
automatically polled stage checklist. The worker persists safe stage names for source
validation, generation, isolated verifier/tool qualification and native Harbor smoke
checks; completion or failure remains explicit. No fabricated percentage or private
fixture values are streamed. Restarted only the idle registered Harbor/import worker.
Verified:298 unit tests,2 golden browser journeys including simulated live-stage polling
through completion, web TypeScript, scoped Prettier and Ruff passed. No paid calls.

## Run page generation handoff fix — 1 November 2026

Fixed misleading model/budget guidance on tasks without a validated package. The Run
page now shows the executable-generation report and actions directly, explains why no
execution group can yet be created, and reloads package choices when polling observes
a Ready revision. Existing task sources link to their own package builder. No run or
paid generation was started, and no execution admission controls changed. Verified:
`pnpm exec playwright test tests/e2e/golden-executable-import.spec.ts` (2 passed,
including all three golden imports/Run pages), web `tsc --noEmit`, scoped Prettier,
and `git diff --check` passed.

## Spec24 final local acceptance — 1 November 2026

The full local executable-import pipeline is implemented. All three golden files pass
the application path: API intake, installation-wide generation settings, cumulative
import charging, controlled provider SDK generation, isolated Python qualification,
withheld private QA, supplied-image MCP probes, native Harbor execution and notebook
successor validation. Final acceptance: **11 passed in326.40s**, including18 native
evaluation trials (2 models ×3 repetitions ×3 tasks). Raw Harbor rewards match trusted
grades. Also passed:298 units,49 related integration checks (2 external-file skips),
production checks/build,6 browser journeys and21 independent oracle cases/9 native trials.
See docs/generated/executable-import-build-report.md for commands and limitations.

These are software checks with controlled model responses, not live model performance.
No paid calls, deployment or push. Actual generation still needs installation Admin
scope, a real standard model/key/cap and exact live-processing authority. Notebook support
is download/manual Colab or Jupyter editing/validated return, without hosted provisioning.
The supplied image is local, not published. Cloud credentials still require the managed
secret-store adapter. Classic and unrelated edits are preserved.

Continuation and initial-slice entries below are historical and superseded by this entry.

Spec24 continuation — user requested a separate background implementation agent to
finish the pipeline and test all three goldens. One source writer is active. Installation
settings, cumulative generation ledger, restricted Python artifacts, supplied-image/MCP
qualification, native bounded tool-agent trials, notebook return and artifact editing
are implemented. Broad verification passed **49 integration /2 external-file skips**,
**5 real-browser journeys**, **291 unit checks**, production build, and the independent
**21 oracle cases /9 native reference trials**. The integration path includes all3
imports,18 native Harbor evaluation trials (2 SDK-mocked providers ×3 repetitions each),
and3 notebook-successor validations. These are software checks, not live model results.

The earlier verifier-staging failures were resolved without making the candidate root
writable: root-only executable verifier staging plus Harbor's supported automatic log
mounts. Private generated graders execute separately. Final exact-source Admin processing
permission and malformed-notebook checks are being rerun before the checkpoint. Testing
readiness has no human approval gate; paid external processing still needs exact current
Admin permission and the independent generation flag/config. No paid calls, remote push
or deployment; prior delivered checkpoint remains35f8b60 until final checks finish.

Spec24 implementation launched, 1 November 2026 — user explicitly started implementation
and requested at least3 complete shared Praxis/Anvil golden export files. Initial contract /
import / conformance slice built; full spec24 remains partial. Added strict
`praxis.anvil.task.v3` under unchanged exact-byte `praxis.anvil.export.v1`, JSON Schema,
safe relative assets with byte hashes/strict embedded JSON, description-first rules,
supplied image digest/kind, MCP schemas/probes and optional private QA fixtures. Actual
prose-only sources need not provide fixtures: generating them is a later pipeline step.
Source payloads cannot choose generation credentials/caps or destination project scope.

Delivered contracts/praxis/golden-v3/{01-marketing,02-kyc_aml,03-fraud}.export.json and
readable .task.json companions, with original fictional inputs, public tool contracts,
runtime/final constraints, grading rules and21 private expected-outcome cases. Every
criterion/constraint has both passing and failing assertions. Explicit actor allowlist
excludes private oracles, expected rewards, probes and canaries. No reference answers
are supplied to the scripted candidate; its solutions compute from public MCP observations.
New v3 source intake persists/idempotently reloads real source/lineage records and renders
View Task safely. UI says Source validated / Needs generation, not Ready. Legacy Build
rejects v3 with an actionable409 until general generation/qualification exists. Existing
v1/v2 remain supported; no arbitrary source code executes on import.

Supplied local fixture image anvil-golden-tools:1.0.0 was built from the existing pinned
Python base with stdlib-only MCP services and public synthetic inputs. No dependency/SDK
installation, cloud push or host/provider secrets. Its actual Docker image ID is frozen
in the exports and distinguished from a pullable OCI digest. Native Harbor rehearsals
verify startup, actual advertised MCP schemas, tool observations, derived outputs and
guardrail denials, with grading injected after actor execution. Trusted reference
compiler/evaluator are explicitly software fixtures, NOT production model-generated code.
Generalized image initialization/read-only mounts/independent probes remain worker work.

Download artifacts: artifacts/golden-harbor-imports/praxis-anvil-golden-v3.zip (exports,
schema, reference sources, manifest and report) plus separate43MiB supplied-image tar.
Delivery artifacts are ignored; source fixtures/schema/scripts are versioned. No claim
that this local image has been published or is already available to GCP/Praxis runtime.
Praxis repository was not modified; the shared README/schema/goldens are the exporter target.

Verification: `pnpm test:unit`279 passed (4.49s). Real import/backward-compatibility suite
with ANVIL_TEST_HARBOR=1:18 passed/2 skipped (112.60s); two actual-Praxis-export-byte
fixtures require external files not supplied to that legacy test and are not passed.
An old negative test expected seeded Admin ineligibility403; updated it to assert409
and the exact missing-authority message under the user's already-approved Admin policy.
No application authorization logic was weakened. `scripts/verify_golden_imports.py --native`
with explicit Docker opt-in:3 tasks,21 oracle cases,9 actual Harbor trials passed
(positive1.0/empty0.0/guardrail0.0 per task). All are synthetic software checks, not model
performance. UI suites golden-executable-import/workspace-task-pages/workspace-preparation:
4 passed (48.1s), including all three real uploads, hidden-oracle exclusion, accurate
not-ready feedback and existing run journeys. Final `pnpm check` passed lint/format156
files, frontend formatting, types, production build and API contract. No paid call,
new schema migration, real-user key/budget change, deployment, email or GitHub push.

Next incomplete spec24 milestone: installation-wide generation model/credential and
whole-import ledger, then model-generated artifact validation and supplied-image/tool
qualification. Actual live generation requires an Admin-configured exact model/key/cap;
none is invented from this build authorization. Continue safe local/mock implementation,
then bounded multi-step candidate execution and Colab/Jupyter round trip. Source-validated
v3 imports must remain non-runnable until those requirements are implemented and pass.
Classic baseline and unrelated AGENTS/cloud-runbook edits remain preserved.

Executable-import design handoff, 1 November 2026 — user requested final specification,
journey and screen modifications after sequential clarification. Consolidated in
docs/product/24-PRAXIS-HARBOR-EXECUTABLE-IMPORT-SPEC.md. Confirmed Harbor-only execution,
model generation of verifiers/guardrails/fixtures from descriptions; supplied Docker
images and safe tool probes; multi-step tool agent; one installation-wide generation
model and one Admin-default cumulative cap per import including regenerations; separate
evaluation models/budgets; Admin/RL Engineer edit/test/regenerate; Colab preferred with
JupyterLab alternative; successor drafts with automatic revalidation; no human approval
or Mark ready gate for testing. Automatic Ready requires the required checks to pass.
Colab/runtime feasibility checked against Google's official runtime/FAQ documentation;
the spec distinguishes notebook editing from authoritative controlled-image validation.
No application implementation, model call, notebook/cloud provisioning, IAM change or
deployment was performed for this handoff. This new expansion remains documentation
until the user launches implementation; earlier nightly authority covers the existing
approved slice/regressions, not automatically this new generation/tool/notebook work.
Application limitations in earlier checkpoints remain accurate. Existing user edits
and classic comparison preserved. Documentation checks only; no runtime test claim.

Credential-save feedback and history navigation, 1 November 2026 — read-only metadata
inspection confirmed the user's current project had no credential records and its
model versions were unlinked; no secret value was read or supplied. Found hidden save
feedback: errors above the credential table could be out of view when pressing Save.
The credential editor now opens with focused heading; rejected-save feedback is beside
Save, focused/scrolled into view, with Key not saved and an explicit sign-in link when
reauthentication is required. Entered password-field values remain available after
failure but are never put in local/session storage. Successful saves focus a named
Saved securely confirmation. Metadata reload failure explicitly distinguishes a saved
key from a list refresh failure and retains the returned metadata row.

Credential save/rotation now retains one idempotency key for retrying unchanged fields.
Editing fields or starting another editor resets it; success clears it. HTTP response
status is carried on workspace API errors without request data. Network/5xx/timeout
errors show Save could not be confirmed rather than asserting storage failed. A browser
regression commits a fake key through the real API, drops the response, retries the same
request and verifies the same credential ID, visible confirmation, hidden value and
persistence after reload. Auth/session freshness, encryption, project scoping and key
version binding are unchanged; no actual-user key was saved or model binding changed.

User's additional navigation request implemented: removed Runs from the modern sidebar.
Comparison is inside the task Run history panel with selection guidance. Closing remains
available after deselecting below two runs; no incompatible score deltas are enabled.
Task-view Run history links and historical run/dashboard URLs remain valid. Classic
comparison routes and baseline remain preserved.

Browser verification: credential refresh/lost-save/model-version suites3 passed (46.0s);
combined credential refresh/lost-save/history comparison/model-version suites4 passed
(47.1s). Admin/RL Engineer navigation plus retained Admin/classic journey2 passed (12.6s).
Initial lost-save replay found the retained fake record beyond the first metadata page;
the regression now follows visible pagination after reload instead of assuming page one.
History metric comparison uses explicitly labeled browser-only software fixtures, not
persisted model performance. No paid model calls, real-key changes, schema migrations,
deployment or push. Final `pnpm check` passed lint/format150 files, frontend formatting,
TypeScript, production build and generated API contract. `git diff --check` passed.
Classic comparison remains3a17429c; unrelated AGENTS and cloud-runbook edits preserved.

Direct Run and linked-model selection, 1 November 2026 — removed Refresh tasks and
row-level Run history from the task library beside Import Task; task-view history is
retained. Removed Refresh preparation choices. Task Run now loads every page of current
project models and displays each configured model with its linked key name and state,
with search. User explicitly chose linked model/key pairs rather than per-run key
overrides. No credential value or storage reference is exposed. One shared settings
section applies tokens, repetitions and episode timeout to every selected model; the
API budget remains one aggregate cap across all models/trials.

Task Run is one explicit action: validate fields, freeze the selected versions and budget,
create the group, and launch only if ready. Admin consent text remains beside Run.
When models fall outside an older preset, an Admin creates an exact-selection preset
using that preset's runner/integrations through the existing authorized API. Engineers
remain constrained to their preset scope. No key/model version is silently substituted.
Unavailable selections after a focus refresh are explicitly rejected and can be cleared.
Missing choices use visible focused validation messages. Unready groups show a named
Run cannot start yet panel; Run remains clickable and checks fresh readiness before
either launching or focusing the specific blockers. Structured server reasons display
readable messages. A failed/ambiguous launch response retains the same group; there is
no automatic paid retry or replacement group. Already-launched groups are not relaunched.

Testing found a real Form interaction issue: removing an invalid-field summary on blur
could shift a checkbox between pointer-down and click. Invalid fields now revalidate
while typing, clearing the summary before the next click; checkbox changes use the
actual checked value. This shared-form change is covered by the model/key regression
journeys. Initial test assertions also needed scoping away from Next's route announcer,
distinct fixture names and pagination over retained model metadata; no access or budget
assertions were removed.

Verification: final `pnpm check` passed lint/format150 files, frontend formatting,
TypeScript, production build and generated API contract. Credential/model integration:
`pytest services/backend/tests/integration/test_workspace_credentials.py
services/backend/tests/integration/test_workspace_models.py -q --tb=short`:3 passed
(1.61s), including project-scoped linked-key names without secret values/references.
Final `pnpm test:e2e tests/e2e/workspace-task-pages.spec.ts
tests/e2e/workspace-preparation.spec.ts tests/e2e/workspace-model-versions.spec.ts
tests/e2e/credential-refresh.spec.ts --timeout=45000`:5 passed (47.1s). Browser tests
cover all metadata pages, a model outside the old preset, shared limits for two models /
four trials, missing model/budget/key explanations and exactly one launch request. Ready
launch responses are browser-only fixtures: no launch reaches the real backend/provider;
persisted synthetic groups remain drafts. Backend dispatch/reservation logic unchanged.
Prior263 unit/22 guarded integration results are historical, not rerun for this UI change.
Local API restarted; runtime activation preserved. No migration, paid call, user-account
change, deployment, push or actual-user configuration edit. Classic baseline and
unrelated AGENTS/Google Cloud runbook edits preserved.

Task mockup implementation, 1 November 2026 — separate Tasks library, View Task and
Run Task pages are built on the modern branch. Library includes server search/status
filtering, ten-row pagination, latest version, last run timestamp, run count and Run /
View / history actions. Version viewer includes prompt/visible stages, declared tools,
actor inputs, safe rubric descriptions/weights, verifier descriptions and immutable
environment/package bindings. Run page keeps exact-source configuration beside real
sanitized lifecycle/stage events, trial progress and result/trajectory links. Theme
persists across pages. Desktop/mobile screenshots were visually inspected; fixed a
white global-navigation background in dark mode. Current source is always selectable
even beyond the latest100 version list. Task-context configuration refresh stays on
Run Task and preserves the original source. Classic comparison remains unchanged.

User explicitly requested repetitions now: 1–10 per model, up to80 sequential children.
Migration035 expands ordinals and adds immutable, scoped task-environment intake.
Each trial has a separate bound plan/check and per-model trial number; conservative
cost sums every trial, with one atomic aggregate reservation. Existing Admin Run,
recent-session, rights, secret revocation, private-reference and no-retry boundaries
remain. No actual-user group was launched or key/model binding silently changed.

Dockerfile folder intake is implemented for root Dockerfile plus relative companion
text files (100 files/1MiB total/256KiB per file). Context and Dockerfile hashes bind
the immutable source version. Uploaded bytes stay quarantined and runtime reads are
denied. **Custom Dockerfile build/execution remains incomplete** pending scanner and
isolated-build qualification; imported environments are labeled accordingly and cannot
be selected for dispatch. Package-bound Harbor Docker remains runnable. User's
harbor-lab marketing environment was inspected read-only; its apt instructions were
not executed, no sibling files changed, and no host/provider credentials inherited.
See docs/product/23-TASK-LIBRARY-VIEW-AND-RUN-SCREENS.md for the boundary and adapter gap.

Verified: `pnpm test:unit` 263 passed (4.31s); final `pnpm check` passed backend lint /
format150 files, frontend formatting, TypeScript, production build and generated API.
Guarded integration: `ANVIL_TEST_HARBOR=1` with the configured local Docker socket and
pytest test_workspace_task_pages.py, test_workspace_preparation.py,
test_workspace_execution.py, test_workspace_managed_costs.py: 22 passed (56.30s),
including native SDK mocks through Harbor, repetition cost multiplication, one-cap
reservation, per-trial projections, project denial and quarantined-artifact read denial.
Initial integration without the Docker opt-in:18 passed/1 explicitly skipped, superseded
by the fully enabled final run. Fresh isolated databases migrate through035; existing
local database was migrated additively without resets or volume deletion.

Browser: `pnpm test:e2e tests/e2e/workspace-task-pages.spec.ts
tests/e2e/workspace-preparation.spec.ts --timeout=45000`:3 passed (14.7s). Initial new
test timed out because Form appends Required to accessible labels; corrected the test
to match required-field names. Product fields were present. Screenshot evidence in
ignored artifacts/test-runs/task-{library,view,run-configuration,run-mobile}.png uses
explicit synthetic browser fixtures. No fake performance populated actual user data.
Read-only parallel review found four UI issues (trial label, terminal polling,
upload-selection remount and old version selector), all repaired. No paid calls,
custom-image builds, deployment, push or account changes. Full-platform regression,
backup/restore and live model qualification were not run for this increment.

Nightly checkpoint, 1 November 2026 00:09 America/Chicago (05:09 UTC):
`pnpm check` passed backend lint/format (146 files), frontend formatting, TypeScript,
production build (classic and modern routes) and generated API contract. Existing
Authlib deprecation warning only. No source changes, provider calls, user-configuration
changes or new blockers. The prior missing-key diagnosis remains unchanged. Unit
evidence from the preceding checkpoint: 250 passed; integration/browser tests were
not repeated on unchanged source. Unrelated edits remain preserved. Stop by 06:00
local and do not extend the authorized eight-hour work window for the DST extra hour.

Nightly checkpoint, 31 October 2026 23:11 America/Chicago (1 November 04:11 UTC):
`pnpm test:unit` passed 250 tests (9.71s); existing Authlib deprecation warning only.
`git diff --check` passed; classic comparison remains at 3a17429c. User edits in
AGENTS.md and the Google Cloud runbook remain untouched. No source expansion or paid
calls. Current user-facing Run diagnosis: group becf1a47 in project 2eb81cb7 binds a
model version without a saved credential. This differs from the previously checked
preparation in project ea1cc06d. Update configuration preserves model/key versions;
it cannot adopt a newly saved model version. User has been told to bind the saved key
and create a group selecting that version. No user configuration was silently changed.
Earlier integration/browser/build evidence below remains valid but was not rerun at
this checkpoint. Nightly deadline: 06:00 America/Chicago, including the DST transition.

Simplified model setup, 31 October 2026 — manual pricing and processing-terms fields
are removed from the modern model editor. Existing model/key/preset bindings remain
usable. Anvil freezes server-managed cost estimates into new execution groups;
Admin Run still confirms processing rights and reserves the explicit aggregate budget.
Draft **Update configuration** creates a new group with the same immutable preparation
and cap, preserving the old group and making no authorization, reservation or model call.
Managed catalog covers exact OpenAI gpt-6-luna, gpt-6-astra, gpt-6.1-sol and
gpt-6.1-terra IDs, verified against official pricing on 1 November UTC and expiring
8 November 02:47:35 UTC. Unknown/expired support blocks dispatch; existing declared
rates remain compatible. This is not an automatically refreshed all-provider catalog.
Cache-aware accounting and a conservative reservation include 30-minute cache writes;
requests bind that TTL. Missing usage components fail closed. Historical metadata is
preserved without requiring the user to fill it in again.
Verification: `pnpm test:unit` 250 passed; guarded execution/managed-cost integration
18 passed with mocked providers and local Harbor; `pnpm check` passed. Initial affected
browser run: 3 passed, 1 test transport failure reading a response after full navigation;
the assertion now reads the persisted group after navigation. Follow-up
`pnpm test:e2e tests/e2e/workspace-preparation.spec.ts`: 2 passed (9.7s).
Read-only preflight of the existing user preparation passed model setup; conservative
estimate 5,248 microUSD is within its unchanged 90,000 microUSD cap. No real provider
request, paid smoke, deployment or actual-user authorization was performed.

Saved-key status clarification, 31 October 2026 — read-only inspection confirmed the user's
existing credential is persisted, decryptable by Anvil and bound to its model. No key
value was displayed, logged or sent to a provider. The disabled blank API-key input was
misleading: replaced it with a named **Saved securely** status and explicit saved-versus-
selected model-binding guidance. Model list now says **Saved key linked**; credential list
distinguishes saved/revoked/missing values. Saved values remain write-only and hidden.
Failed credential saves retain the newly entered password-field value until success;
expired-login failures show a Sign in again link and explain the old saved key is unchanged.
No authentication, key storage, provider or budget policy changed. Browser regression
now covers failed-save retry, key/model save, persistence after reload, clear saved status,
hidden values, refresh/rotation and revocation using fake test keys. Initial affected
browser run: 4 passed/two stale assertion failures (alert scope and updated confirmation);
fixed those assertions, final affected replay2 passed (12.0s). Final `pnpm check` passed.
No backend migration, paid call, actual provider validation, real-key replacement or account
change was performed. Existing user key did not need re-entry.

Credential picker refresh fix, 31 October 2026 — the model editor now has **Refresh
credential versions**, loading/error/retry feedback, and refresh on window focus.
Credential saves/rotation/revocation refresh the picker independently of the credential
table's current page; all paginated metadata is loaded and filtered to the selected
provider. Latest-request guards prevent stale responses overwriting newer choices or
updates after project unmount. Model draft fields and explicit key selection stay intact;
rotation/revocation warns and blocks stale binding rather than silently swapping keys.
No backend permission, credential storage or dispatch behavior changed. Verified
`pnpm check` (lint/format, TypeScript, production build, OpenAPI) and browser credential
refresh/model-version suites: 2 passed (9.5s). The new regression uses real authorized
create/rotate/revoke endpoints with fake keys and deterministic paginated metadata;
it covers save, pagination, provider filtering, rotation, focus, failed refresh/retry,
draft retention and revocation. No model calls, paid requests or real-key reads occurred.

Account eligibility update, 31 October 2026 — user explicitly rejected the extra
demo-versus-real-account requirement and authorized using the existing Admin account.
Active project Admin membership now determines eligibility regardless of seeded origin.
No new account/invitation, identity promotion or `is_synthetic` update is required or made.
Modern group authorization and legacy Admin checks/counts apply this policy consistently.
Audit records retain actor origin and `active-project-admin-v2`; output/fixture provenance
is unchanged. Active user/membership, project boundaries, recent sign-in, exact model/key/
version/rights/pricing/terms, explicit cap, reservation, revocation and no-retry checks remain.
This supersedes earlier real-account-only statements in historical checkpoints/specs.

Verification: 242 unit tests passed. Existing-admin execution plus marketing integration:
13 passed (48.83s), including actual staged Docker Harbor with all three provider SDKs
mocked; the group creator/authorizer is existing admin-1 and its origin flag stays true.
API security plus three Admin revocation cases: 50 passed/two fixture failures (42.38s).
Those two fixtures used an unassigned source actor after the private-binding guard;
changed only their fixture actor to the source owner. Follow-up of those cases plus
workspace/private-access tests: 6 passed (0.84s). The three disabled-user/membership/role
cases confirm authorization is invalidated before dispatch. Static check/build passed.
Full platform integration was not repeated; no real provider request was made.
Final existing-Admin browser/preparation follow-up: 2 passed (9.3s). Actual workspace
eligibility read check passed for admin-1 with its original origin flag unchanged;
API/database healthy, Harbor live dispatch enabled (`gated`). No model was launched.

Runtime update, 31 October 2026 — user explicitly requested enabling server live execution.
Local `.env` now sets `ANVIL_LIVE_PROVIDERS_ENABLED=true`; Anvil restarted successfully.
Health confirms API/database ready and Harbor live dispatch `gated` (enabled with per-run
checks retained). The legacy `live_inference` health field remains hardcoded disabled;
it does not describe Harbor's switch. No queued/leased jobs existed before activation;
no model run, paid request, account promotion, cloud change or email was initiated.
Exact Admin authorization, current model/key/pricing/terms, rights and
budget checks remain. Earlier disabled-runtime statements below describe prior checks.

Current local checkpoint — 31 October 2026: the two-role and separate execution-group
journey is implemented on `codex/anvil-modern-workspace`. **Admin and RL Engineer only**;
Admin includes engineering. Schema 033 archives old memberships and preserves identities;
schema 034 records one exact Admin Run authorization. No Product Owner, second Admin,
external group-authority file or separate modern approval forms. Historical decisions,
private-reference assignments, immutable versions, recent sign-in, real identity, runtime
controls and atomic budget reservation remain. Run authors cannot independently grade
or inspect their own private review. New private bindings require prior individual access
or source ownership; task self-assignment and hidden-as-actor relabeling cannot grant access. Admin software-check Run authorizes its exact scope.

Execution groups now has separate newest-first **List → Create → View/dashboard** pages.
Task Run links preselect the task. Create saves without spending and opens the dashboard;
model runs link to existing result/failure/trajectory/snapshot/usage dashboards. Saved
preparation URLs are read-only compatibility views. Classic routes/baseline remain.
[Current spec](docs/product/22-TWO-ROLES-AND-EXECUTION-GROUP-JOURNEY.md),
[walkthrough](docs/runbooks/workspace-execution.md), and
[verification report](docs/generated/two-role-execution-groups-2026-10-31.md).

Verification: final `pnpm check` passed; 242 unit tests passed. Full real-Harbor/mock-provider
integration: 173 passed, one retained-data pagination-test failure, two optional Praxis-export
skips (235.77s). Repaired that test; final workspace/access follow-up 8 passed (1.26s),
including new populated role-history immutability coverage. Full integration was not
repeated after that repair or the final private-binding API guard. The final privacy/editor/
evaluation integration follow-up passed 14 tests (6.83s); API security passed 49 (44.09s). Full browser 14 passed/two duplicate-heading failures;
corrected the heading, affected replay 2 passed; final Harbor/preparation suites 5 passed
(47.4s). All 16 browser scenarios have passed across these runs. Final screenshot inspected;
after the private-binding guard, the complete classic journey and preparation suites
passed again: 3 browser tests (49.0s). Final static check/build passed after that guard.
320/768/1440-width overflow checks pass. Backup/restore passed into retained
`anvil_restore_663b0942d410`: 1,236 pending reviews and 6,833 artifact checksums verified;
original DB unchanged. Schema 034/new-table hashes match, including 3,146 archived membership
rows. Canonical authorization tables were empty; populated paid-authority recovery and
credential files/wrap-key/environment/Keycloak recovery remain not run.

API/database healthy at http://127.0.0.1:3202/workspace; both live inference and Harbor live
dispatch disabled. Paid smoke NOT RUN; seeded identities remain synthetic. No cloud rollout,
push, real email, IAM change, paid call, dependency install or reset occurred. Unrelated
AGENTS.md/cloud-runbook edits and comparison branch 3a17429c are preserved. This interactive
slice is complete locally, not a completed production platform or live model qualification.
Next nightly: verify relevant regressions only unless new requirements arrive; do not add
unrequested features or restore superseded role/approval requirements. Preserve the fixed
22:00–06:00 nightly window. Broader partial areas: People management, managed cloud secrets,
qualified external framework adapters and explicit spend reconciliation.

## Earlier checkpoints (policy superseded by the current checkpoint where it differs)

Interactive execution continuation — checkpoint `c3d2eb1`,31October2026. The missing
preparation→execution-group→Harbor→results path is implemented and software-verified locally.
Overall platform remains partial; this is not live provider/model qualification or a rollout.
Additive031/032 applied: immutable groups/children reuse existing plans/checks/jobs/calls
and the shared spend window. Exact-group operator authority, current frozen rates/terms,
real assigned PO rights/run review and distinct-real-Admin activation/paid decisions remain
required. Group launch reserves one aggregate cap atomically; database claim fencing runs
children sequentially and blocks successors after failed/cancelled/unknown predecessors.
Scoped OpenAI/Claude/Gemini native brokers have no global key fallback, retries or redirects;
provider keys never enter Harbor. Durable intents commit before network I/O. Current
binding/role/rights/authority/cost gates are rechecked; unknown/cancelled caps remain held.
Project KEY SHARE precedes worker/intention group/job/plan/check locks. State-only worker
visibility and conditional finish preserve raced terminal cancellations byte-for-byte,
without granting access to private result columns. Exact frozen settings, rubric labels/
weights, recorded request-context hashes/IDs/times, hash-verified actually revealed actor
contexts and terminal outputs feed existing dashboards and compatible metric comparison.
Private grading bindings/references and hidden reasoning remain excluded. Mock requests,
including unknown outcomes, retain software-only provenance; no model performance claim.
Final `pnpm check` passed; `pnpm test:unit`238 passed (4.10s), including DEBUG log/key scans.
Broad real-Harbor integration173 passed/2 optional Praxis-export skips (232.35s) before the
last narrow terminal-recovery/error-detail repair. Final schema032 execution suite12 passed
(51.90s), including concurrent/replayed launch, group cap, state-only permissions, revocation,
no retry, cancellation/worker recovery and real staged Harbor with all three mocked SDKs.
Full all-module integration was not repeated after that narrow repair; relevant final suite
and full browser16 passed (2.5m). Fresh/repeated001–032 migrations passed in isolated tests.
SQL/artifact backup `.local/backups/20261101T003814Z-462e688d` restored into retained
`anvil_restore_a8f35c1740c5`:1213 pending reviews and6580 artifact checksums verified; all
12 workspace-table digests match, including1 execution group/2 child bindings. Original DB
unchanged; state-only worker grants preserved. Credential files/wrap-key, environment and
Keycloak recovery remain not tested. [Current execution handoff](docs/generated/workspace-execution-build-2026-10-31.md)
and [walkthrough](docs/runbooks/workspace-execution.md) supersede prior planning-only status.
App restored at http://127.0.0.1:3202/workspace with synthetic-only worker and both live flags
disabled. No real provider key was used, paid call made, cloud deployed, GitHub pushed,
email sent or real identity/IAM changed. Fresh contract identities exist only in isolated
test databases; seeded identities were not promoted. Unrelated user edits/baseline preserved.
Next: review the completed execution flow locally. Actual paid validation still requires
explicit exact group/provider/model/budget authority, real reviewers and runtime activation;
do not infer it from this build request. Remaining broader platform work: full profile/
People management, managed cloud credentials, external LangSmith/Semantic Kernel adapters,
general non-synthetic qualification and explicit spend reconciliation. Nightly automation
remains active; resume durable state and honor its fixed22:00–06:00 local window.

Execution-preset runner refresh fix — 31 October2026. Runner choices accept project-scoped
Harbor framework profiles, not provider/model profiles. FrameworkProfiles and ExecutionPresets
previously loaded independently, so saving a framework left the adjacent runner list stale.
Framework saves now notify the parent, which refreshes preset framework choices without
remounting the form. Added runner help distinguishing models from frameworks and explicit
empty/loading/error-aware Harbor setup guidance, including pagination guidance when present.
Real local read-only inspection of the previously selected project found no framework rows;
no profile, credential or permission was created on the user's behalf. Deterministic browser
coverage isolates retained framework lists while saving via the real authorized API and
proves the runner appears without reload and the entered preset name remains. Both
`pnpm test:e2e tests/e2e/workspace-preparation.spec.ts` checks passed (8.5s), including the
existing exact multi-model planning/readiness journey. TypeScript and scoped formatting/
whitespace checks passed. Backend, whole-browser and production-build counts below remain
historical evidence, not rerun for this UI-only fix. No dispatch/gate/backend changes or
paid calls; unrelated user edits preserved.

User-reported Harbor build feedback fix — 31 October2026. Read-only inspection of the
user's local modern Runs view confirmed a persisted package/checksum despite the apparent
no-op. Building is idempotent and does not start a run; the old UI only displayed its
checksum/manifest, with no success state or next action. Shared workbench now shows
Building progress, a focused 'Harbor package ready' heading, explicit saved/reused-package
feedback and a modern Prepare evaluation link scoped to the source task. Modern task/run
lists refresh after success. Source selection is disabled during writes, and an older
package-list response cannot replace the build result. No approval, execution or budget
gate was changed; no provider call made. New deterministic browser test covers503/retry,
in-flight state, focused success, same-package rebuild and exact preparation binding with
blank cap. Targeted browser1 passed (3.5s); shared Harbor browser3 passed (44.3s), including
the classic real-OIDC staged synthetic-check journey and modern build feedback.
TypeScript and scoped Prettier/whitespace checks passed. Backend/unit/full-browser/nightly
production-build counts below remain earlier evidence and were not rerun for this UI fix.
Unrelated AGENTS.md and cloud-runbook edits preserved.

Final nightly usability checkpoint — `740b3b2`, 31 October2026. Overall **partial local**.
Saved preparations open read-only, with explicit fresh creation/blank budget; sole complete
package/preset choices become version summaries. Model/history and readiness focus, task-scope
reset, loading and visible saved-list/detail retry states are browser-verified. Credential
write metadata stays visible when UUID pagination excludes it, prefers fresher GET metadata
and deduplicates later pages. No authentication, project/private-reference, version, review
or spending gate changed. Classic baseline remains `3a17429c3e7bfe0314361dda5209ce890d96c8e3`.
Final `pnpm check` passed. Units224 passed (3.74s). With all workers stopped,
`ANVIL_TEST_HARBOR=1 ANVIL_HARBOR_DOCKER_HOST=unix:///Users/vasudevansundarababu/.docker/run/docker.sock pnpm test:integration`
passed162/2 optional Praxis-export skips in177.40s; fresh/repeated001–030 migrations included.
Final full `pnpm test:e2e`14 passed (2.2m). First final browser run12/14 exposed a real
credential-page visibility issue plus a one-request outage fixture consumed by dev effect
remounts. Both repaired; targeted1/1 and complete14 then passed without weakening assertions.
Read-only final review found no material blocker; production check rerun on final source.
Staged whitespace/credential-pattern scans passed. No secret/private artifact committed.
`pnpm backup:local` / `pnpm restore:test` passed: private backup
`.local/backups/20261031T101237Z-5eac472a`, retained restore database `anvil_restore_a4bf4e87ad55`,
1194 pending reviews/6171 artifact checksums preserved, original unchanged. All row digests
across ten workspace tables match at schema030. Local credential files/wrap key, environment
and Keycloak recovery were not tested. See [current morning report](docs/generated/modern-workspace-morning-2026-10-31.md)
and machine-readable morning/nightly reports; prior entries below are historical checkpoints.
App restored at http://127.0.0.1:3202/workspace with classic comparison and synthetic-only
Harbor worker; live inference/dispatch disabled. No paid calls, external sending, deployment,
push, identity/IAM changes or installs. Unrelated AGENTS.md/cloud-runbook edits preserved.
Next window: check writers/health first, then finish atomic shared spending admission and
credential-mediated execution with mock transports and durable budget/access tests. That
software remains unfinished, as do full profile authorization/People actions, source authoring
and broader M5 acceptance. Native SDK mocks are not live/Harbor-task/structured-output
qualification. Continue nightly automation; this is not completion. Window deadline remains
06:00 Chicago/11:00 UTC, not reset on wake.

04:00 nightly resume — internal credential-bound SDK mock contract verified as `a092a7f`.
No HTTP route, job/ledger writer or
availability promotion was added. Helper requires exact MockTransport, scoped Admin,
current/enabled frozen model and exact current credential/provider binding before key
resolution. Profile/key locks serialize metadata changes; actor UTF-8/token limits are
checked before SDK construction. SDK request guard enforces official HTTPS host/native
endpoint, POST and the bound auth header. No global-key fallback; Gemini mock mode is
explicitly non-Vertex. Unsafe SDK environment overrides fail closed. Native exceptions
are sanitized before SDK logging; response headers/body and final results are inspected
for credential echoes, including escaped/URL-encoded material. Unscannable/oversized
responses fail closed. Invalid JSON output is retained verbatim, never repaired.
Evidence means credential-bound SDK mock contracts only — not live/model/Harbor-task or
structured-output qualification. Native text SDK mode is intentionally unchanged.
`pnpm check` passed; units224 passed; targeted scoped SDK integration57 passed (6.90s);
full isolated integration152 passed/12 opt-in skipped (70.50s). Read-only review found no
blocking issue. The first expanded run had3 test failures because Pydantic rejected an
unpaired surrogate before helper entry; the corrected test mutates an already validated
request and proves the helper's independent fail-closed check. No assertion was weakened.
Browser14 from the previous UI checkpoint remains historical evidence, not rerun for this
internal non-routed increment. No SDK install, external provider request, real key use, paid action,
identity/IAM change, cloud deployment or GitHub push. Deadline remains06:00 local/11:00 UTC.
Staged whitespace/credential-pattern scans passed. Comparison app and synthetic-only worker
restarted; both live switches remain disabled. Unrelated user edits remain excluded.
Next checkpoint should prioritize remaining M5 usability/regression and a candid final
morning report within the existing deadline. Shared spending admission, actual credential-
mediated dispatch, full profile authorization/People actions and source authoring remain
unfinished; do not label mock contracts as completing those features or enable launch.

03:00 nightly resume — model profile versions/disable/pricing verified as `62d9e60`.
Migration030 backfills stable profile headers and immutable connection
version mappings without changing existing connection/config hashes. Current-only CAS and
header locking serialize successors; disable is one-way for the entire profile. Existing
presets/preparations retain snapshots and report superseded/disabled versions separately.
Database guards now reject workspace configuration mutation (including destination drift);
legacy connections keep their existing rules. The earlier drift integration now proves
DB rejection, with a pure readiness test retaining defense-in-depth drift detection.
Admin's focused model editor supports explicit credential-version binding, version history,
optional declared pricing/expiry/source and processing-terms references. USD prices convert
exactly to integer micro-USD per million tokens, with no money defaults. Metadata never
grants pricing admission, rights, provider approval or paid authority; legacy fields remain
false/null and workspace dispatch rejection remains. Classic /providers now selects only
legacy configurations, preserving its response shape and avoiding workspace/global-key mixing.
Read-only review found no blocking issue. Unit221 passed; targeted version/preparation
integration3 and added classic-compatibility integration1 passed. Final `pnpm check` passed;
isolated `pnpm test:integration`95 passed/12 opt-in skipped (60.12s); full `pnpm test:e2e`
14 passed (2.1m), including classic, synthetic Harbor, model versioning/disable and preparations.
Staged whitespace/credential-pattern scans passed; comparison app is running with live flags
disabled. No model calls, identity changes, deployment or GitHub push performed.
First browser assertion used label text for a select; corrected to its exact accessible
combobox role/name. Targeted browser1 passed (3.9s), including320px and pricing conversion.
Screenshot review then moved editing above/hid the long list for a focused accessible form.
Nightly deadline remains06:00 local /11:00 UTC; classic baseline and user edits preserved.
Next safe slice: an internal credential-bound native SDK mock contract using installed
OpenAI/Claude/Gemini adapters. Require explicit scoped SecretStr and httpx.MockTransport;
no default transport or HTTP endpoint, no global key lookup and no change to live launch.
Validate current/enabled exact model/provider/destination/config/credential, actor bytes
and output ceilings. Cover one request/no retries, refusal/truncation/timeout/unknown usage,
invalid JSON without repair, rotation/revocation and secret leakage. Evidence label must
remain 'credential-bound SDK mock contract tested', never Harbor/live qualification.
Shared spending admission and qualified real dispatch, full profile authorization/People
actions, source authoring and M5 refinements remain incomplete. Continue safe local work;
missing real credentials/authority block paid calls only. Preserve the same nightly deadline.

02:00 nightly resume — typed presets and planning-only preparations verified as `b8d65a0`.
Migration029 adds immutable, project-scoped presets, model
allowlists, preparations and exact credential-version child bindings; repeated migration
passed. Admin configures typed Harbor runner, built-in/optional unqualified Semantic Kernel
candidate and optional export-disabled LangSmith tracing. Existing scoped planners/Admins save exact
multi-model/package preparations with one optional aggregate cap, blank by default. UI uses
USD with exact integer conversion; no silent rounding or copied per-model cap. Preset and
preparation saves create no jobs, calls, approvals, agent plans or reservations. All launch
paths remain unavailable. Readiness rechecks current model/provider/destination/config,
credential rotation/revocation, framework bindings and package compatibility without
reading keys, archive contents, private grading or future observations. Review caught a
destination-drift gap; corrected. Workspace model rows no longer inherit global-key presence.
`pnpm test:unit`213 passed; `pnpm check` passed; isolated integration94 passed/12 opt-in
skipped in57.32s. Full `pnpm test:e2e`13 passed (2.0m), including Admin preset/two-model
planning,320px dark layout, refresh, exact $0.012345 conversion and prior blank-budget
snapshot preservation. First targeted browser timed out after its pagination loop clicked
a disappearing final-page button; it now waits for completed responses and explicit busy
states (targeted1 passed in3.9s, followed by full13). Final `pnpm check` passed after UI
changes; staged whitespace and credential-pattern checks passed. Local app and dedicated
synthetic worker restarted. Both live switches remain disabled; classic branch unchanged.
Combined unit/integration invocation initially hit pytest's duplicate module-name collector;
standard separate suites passed without deleting caches or changing tests. No source/data
reset. Nightly deadline remains06:00 local /11:00 UTC. Preserve classic baseline/user edits.
Next incomplete work: model-profile versioning/revocation and explicit configuration/pricing
metadata, followed by separately tested credential mediation/provider qualification and
atomic shared multi-model spending admission. Existing workspace-profile rejection by the
legacy agent path stays enforced. Do not rebuild the completed preparation slice or label
it executable. Full profile authorization migration, People/Limits mutations, source
instruction authoring and M5 keyboard/loading/single-choice UX refinements remain partial.
Missing real keys/authority block live qualification only; continue safe local implementation.

01:00 nightly resume — profile mapping / People read transition verified as `6d272cd`.
Migration028 records immutable, audited Admin/RL Engineer mapping evidence from existing
active engineering/Admin grants; repeated migration passed. No identity or membership
changes. Current-grant capabilities drive modern navigation/editor/preparation controls;
historical snapshots never grant access. Other review/business identities show Legacy
access instead of incorrectly being labeled RL Engineers. People now has one paginated
row per person, with preserved duties in details and explicit unavailable management.
Do not call this a full authorization migration: invitation, promotion and project revocation,
full two-profile engineering permissions and review-policy consolidation remain unfinished.
Admin is not globally assigned legacy Researcher/Data Engineer roles (hidden-reference leak).
Read-only review found no privilege bypass. Targeted integration2 passed including actual
hidden-reference content denial, unchanged memberships/reviews, RLS, pagination and read-only
mapping storage. Initial test used the wrong artifact path; corrected to /content.
`pnpm test:unit`210 passed; `pnpm check` passed; isolated `pnpm test:integration`92 passed/
12 opt-in skipped in57.41s. Full `pnpm test:e2e`12 passed (2.0m), including genuine OIDC
Admin/Engineer boundaries, People390px, classic provider save and staged synthetic Harbor.
Final production check repeated after guarding canceled account-load responses in classic
and modern shells. First browser attempt matched Next's route-announcer as well as the
app denial; selector scoped to main content. Second attempt exposed the provider-save
message disappearing after a late account load; canceled-load guards added. Standalone
marketing retry correctly rejected resubmitting an already-reviewed fixture; dependency-
ordered full suite then passed on a fresh retained journey. No data or approval reset.
Next M4 work: typed presets and planning-only profile preparations, then complete
the explicit profile authorization migration and People/Limits mutations under reviewed
boundaries. No credentials or real paid authority are available; these block live dispatch
only. Classic baseline and unrelated edits preserved. Nightly deadline remains06:00 local.
Read-only next-step review: preserve existing harbor_agents rejection of workspace profiles
(it uses the legacy credential path). Add immutable, project-scoped exact-version preset/
preparation records with typed runner/runtime/tracing roles and one explicit optional group
cap. Save must create no jobs, agent plans, calls, approvals or reservations. All unqualified
adapters remain blocked with consolidated readiness reasons; unknown cost stays null and
budgets start blank. Recheck rotation/revocation without rewriting snapshots. No launch
endpoint or legacy key fallback in that bounded preparation slice.
Local app and dedicated synthetic worker restarted; both live switches remain disabled.

00:00 nightly resume — constrained M4 diagnostic successor editor verified as `9bddc3d`.
Separate screen supports task title/capabilities/rubric binding, rubric labels/weights/
threshold and evaluation protocol policies/limits. Save uses canonical immutable revisions,
current-base locking, If-Match and idempotency; prior approvals and frozen run snapshots
stay bound to their old versions. Current resource becomes an unapproved draft. Source
assets, private references, anchors, calibration and execution binding remain server-side;
instruction changes require a new source import. Revision author or scoped Admin may append;
Admin override is audited. Approval/recommendation self-authorship now follows the actual
current revision author. Historical versions are read-only, with mobile320px coverage.
Full browser11 passed (1.6m), unit202 passed, targeted editor/diagnostic integration5 passed.
Final `pnpm check` passed (format/lint/types/production/OpenAPI); isolated
`pnpm test:integration`90 passed/12 opt-in skipped (54.36s) with registered workers stopped.
Full `pnpm test:e2e`11 passed (1.6m); `pnpm test:unit`202 passed. Staged diff whitespace
and credential-pattern checks passed. Real Harbor full integration95/2 remains historical;
the full browser run did execute the real staged synthetic Harbor software check.
The first test SQL lineage-column assumption was corrected; retained-history coverage now
walks cursors instead of assuming the original run remains on page one. No database reset.
M4 remains partial: explicit two-profile migration, People/Limits actions, source authoring,
qualified model/preset admission and typed compositions remain. Next resume these after
this checkpoint; do not rebuild the completed editor/read slices. Deadline remains06:00 local.
Local app and synthetic-only dedicated worker restarted; classic comparison preserved.

23:00 nightly resume — diagnostic workspace increment verified as `a96af51`.
M2 diagnostic task/run history now joins immutable suite/task revisions (including prepared
runs), with cursor pagination, whole-run finalized-only metrics, exact safe task/rubric/
protocol snapshots and paginated results. Candidate identity, score and pass/fail stay
blinded until finalization. Only finalized, bound internal output is inspectable; raw private
references/checkpoints remain excluded. Comparisons require complete planned cohorts and
matching task/candidate/runtime/version signatures; partial cohorts are descriptive only.
Frozen dataset counts and identity own planning/compatibility when attached to a run.
Diagnostic source switch is available in Tasks/Runs. Mobile390px check caught a project
selector overflow; fixed without weakening the assertion. Targeted modern browsers2 passed
(7.6s), new API integration1 passed, full unit199 passed, production/type/lint/format/OpenAPI
check passed. Isolated normal integration86 passed/12 opt-in skips (54.82s); real Harbor
regression95/2 from the initial checkpoint remains historical evidence, not rerun this hour.
Next work: M4 separate successor editor, explicit two-profile capability migration and
qualified model/preset admission. Do not restart the completed diagnostic read milestone.

Verified initial modern-workspace code checkpoint: `d2dfe82`. Local API/database ready;
legacy and Harbor live inference disabled. Registered app, ordinary worker, web and
dedicated synthetic Harbor worker are running for comparison. Only unrelated AGENTS.md
and Google Cloud runbook edits remain outside the checkpoint. The initial checkpoint
was handed off to the23:00 resume recorded above; continue M4, not M0 again.

Modern workspace autonomous build launched 30 Oct 2026 at 03:08 UTC on 31 Oct
(22:08 America/Chicago). Initial window deadline 11:00 UTC (06:00 local). M0 branch preservation
complete: `codex/anvil-modern-workspace`; baseline `codex/anvil-classic-v021-comparison`.
Nightly thread automation `anvil-nightly-modern-workspace-build` active hourly during
22:00–06:00 local, including checkpoint resumes tonight. No deadline reset on wake.
Resume plan: `docs/build/08-MODERN-WORKSPACE-NIGHTLY.md`. Local preflight passed after
granting access to existing Docker; Anvil infrastructure ports occupied, app ports free.
Current next milestone: M4 full versioned editor,
two-profile migration and qualified multi-model admission/composition.
Unrelated user edits remain excluded. Deployment and paid inference are not authorized.

Nightly progress: M1 implemented modern /workspace routes alongside classic /p, scoped
Harbor task/run pagination, persisted history, reward/coverage/failure/accounting projection,
retained internal evidence inspection, actor/package snapshots and conservative comparison.
M2 initial metadata slice persists multiple named model and typed framework profiles in
PostgreSQL; additive migration026 applied locally. Admin Harbor engineering access added
explicitly; existing PO/software and real paid decisions are not bypassed. Stale-response
guards and project remount prevent cross-project display races. Live score deltas remain
descriptive-only until complete execution-settings compatibility exists.

M3 local slice built: encrypted credential save/rotate/revoke and exact-version model
binding; migration027 applied locally. Dedicated random wrapping key, authenticated
project/credential/version/provider envelope, owner-only descriptor-based filesystem access,
directory fsync and missing-key recovery fail-closed. No raw key read endpoint; cloud writes
blocked. Credential unit6 and integration2 passed with test-only values, including worst-case
escaped maximum input, scope-swapped envelope rejection and missing-wrap-key recovery.
New workspace profiles are explicitly blocked from legacy dispatch: no global key fallback.
Current final checks: pnpm check (lint/format/types/production/OpenAPI) passed; pnpm test:unit
195 passed. Full9-browser regression passed (1.5m), including classic, new profile/key UI,
run history/snapshot/evidence/usage and real staged Harbor synthetic execution. With app
and dedicated workers stopped, `ANVIL_TEST_HARBOR=1 ANVIL_HARBOR_DOCKER_HOST=<authorized
local Unix socket> pnpm test:integration`:95 passed,2 skipped,162.15s. The skips are the two
parameterizations requiring ANVIL_PRAXIS_EXPORT_PATH; no export path supplied. No paid
live qualification claimed. New optional dedicated-worker registration in the local launcher
passed startup against the existing pinned Harbor executable; no dependency installs.
Initial browser failures were test selector issues (required-label suffix, duplicate heading),
corrected without weakening product behavior. Retained-project security test now selects
an originally static task and a genuinely different source instead of whichever task sorts
first; targeted5 passed. Final regression and OpenAPI regeneration completed.
Remaining: complete editor/versioning and profile migration,
multi-model admission/composition, managed cloud credentials, qualified external framework
adapters and broader responsive/access regression. See docs/generated/modern-workspace-nightly-report.md.

Run-workspace design extension: task-level history, run dashboard, all-attempt results,
failure modes, observable trajectories, bound task/rubric/evaluation snapshots, usage
and baseline comparison are now included in the review prototype and spec21 section11.
Separate “Edit as new version” editor is proposed; no historical run inputs are edited.
Prototype syntax and browser checks passed for dashboard, version-editor preview and
metric comparison; no console errors. Synthetic examples only; no application changes.

Admin redesign proposal: see
`docs/product/21-ADMIN-WORKSPACE-AND-FRAMEWORKS-UX-SPEC.md`. Clickable review screens
cover Overview, Models & keys, Frameworks, People, Limits & usage, Tasks and Runs.
Admin includes all RL Engineer capabilities within assigned projects. Framework
configuration distinguishes Harbor execution, LangSmith tracing/evaluation and
Semantic Kernel agent orchestration; proposed adapters are not represented as live.
Browser checks passed for navigation, example model save, Admin capability display
and Tasks → Runs setup; no console errors or horizontal overflow at the preview width.
Design only: no application implementation, credentials, invitations, calls or deployment.

Design-only request: prepared product spec
`docs/product/20-MODEL-CONFIGURATION-AND-HARBOR-OBSERVABILITY-SPEC.md` and a separate
interactive review prototype for Admin Models & keys → Harbor model selection → run
comparison/observable trajectories → user journey. OpenAI/Claude/Gemini multiple profiles,
write-only credential-store proposal, exact-version multi-model groups, shared cap and
failure/unknown accounting are specified. No application code, credential provisioning,
IAM, live calls or deployment changes in this design increment. Current app remains0.2.1.
Prototype checked in a local browser: navigation, metadata-only save, disabled key entry,
missing-key selection, cap/readiness preview and task-failure/unknown trajectory details.
All profiles/results are simulated. Secret-store backend/IAM scope and Anvil policy changes
require review before implementation; existing Anvil paid gates are not implicitly removed
by the separate Praxis Admin-only request.

v0.2.1 disabled cloud preparation deployed and verified. User authorized code and existing-host
deployment preparation only; no key/authority values, paid activation/calls, new IAM,
credentials, identities or approvers. Separate Harbor cloud admission defaults false;
legacy cloud live/email remain forbidden. Read-only private directory mounts reach API
and dedicated Harbor worker only. Historical marketing model/price/cost defaults removed
from provider setup; explicit current values required. See
[secure later handoff](docs/runbooks/harbor-cloud-admission.md).

Passed so far:181 unit,90 isolated integration (188.66s), production/type/lint/contracts,
API UID10001/root-worker empty read-only mount rehearsal and Compose mount isolation.
Full8-browser regression passed (1.4m); final production/type/lint/contract check passed.
Disabled existing-host rollout passed API/database/TLS/OIDC/web/private-admin smoke.
Release code checkpoint `4693f00f0aec1eb54bd212ac27a658f918ec0867`; authorized existing-host
rollout completed as `4693f00-1793412536`, Cloud Build
`3c163d82-a103-4757-9683-7b1166c9734e` SUCCESS (us-west1). No paid activation or inputs supplied.
Post-upgrade evidence `artifacts/test-runs/cloud-v021-disabled.json`: version0.2.1,
legacy live=false, Harbor live=false, absent key/authority, API UID10001/root Harbor UID0,
private directories UID10001/mode0700 and read-only mounts on API/Harbor only. Normal
worker/web have neither private mount; API has no Docker socket. Historical, approval and
paid-ledger fingerprints all match before; paid-call records0. Verification command:
`python3 /private/tmp/anvil-v021-verify.py` (read-only metadata/fingerprint checks, retained
sanitized output above). Local Python's missing CA store failed the first final HTTPS
probe; system curl with certificate validation passed. No TLS checks were disabled.
Saved historical/paid-ledger pre-upgrade fingerprints in ignored
`artifacts/test-runs/cloud-before-v021-fingerprints.json`. No paid calls made.
First browser attempt caught a legacy test expecting an auto-filled historical model; the
test now explicitly selects its fixture model while leaving current pricing/cost empty.

Actual Praxis cloud exports (7230978b) now qualified in local real Harbor, exact bytes:
single SHA `15538a0c8a3f041a0fe46685f2c770b05e3cbcbf3f8b2c71a63f103f02133945`,
package `263cd426a57b6f9290c3920a2ee15a605903c9cc7985b1f91a373fd82a6ec13f`;
staged SHA `557cf87b43ba4dd6c3bb2bac6e7c558021abbf1908803bb1380f2e77015d43d4`,
package `5900ac88e97357fd2771e5a5bc1bc8528352bdd120bb68e5c48df6eac4c8007c`.
Each passed reference reward1 and deliberate constraint-failure reward0:2 tests/21.56s
single and2 tests/23.49s staged. Evidence: ignored
`artifacts/test-runs/praxis-harbor-<source SHA prefix>-<candidate>.json`.
Automated local test identities only; no human approval/model performance/paid-call claim.
User restored sign-in. Both exact cloud files imported/built/inspected in deployed Anvil;
both source/package hashes match local execution. Single package ID
`a5c31954-d9a4-4116-a629-86975952d4d3`, staged `e9e77084-4216-44de-a22b-28cbcafe6357`.
Read-only deployed verification: both unapproved,2 active POs,0 checks. Execution still
needs independent PO approval. No self-approval attempt was repeated. Staged actor view
shows only stage-commit and its revealed evidence. Screenshot evidence:
`artifacts/test-runs/cloud-imports-built.png` and cloud-single/staged-package.png.

Release checkpoint: `bae6260fe7995a080674125bcd65512b61148f94`, branch
`codex/praxis-harbor-v0-2`. Final Harbor browser test passed30.4s; final production check
passed. Automatic approval review rejected the cloud rollout because AGENTS.md says
"No cloud deployment" and it could not verify a direct override. No release cloud mutation
occurred on that attempt. User then explicitly authorized this existing-host rollout and
overrode AGENTS.md's cloud-deployment prohibition for release bae6260. Rollout completed;
API/database ready, version0.2.0, TLS/OIDC/web/private-admin smoke passed. Paid inference remains disabled.
Cloud Build: `6b53ac74-fb9b-435f-bb7d-5a34dda45600`, region us-west1;
release tag `bae6260-1793406451`. Existing VM only; schema025 verified. Historical counts
unchanged immediately after upgrade:4 revisions,3 artifacts,0 episodes,0 assessments.
User's first real sign-in and deployed roles verified in IAB.

Resumed acceptance: coordinator completed exact-byte authenticated staged envelope import,
payloadSHA `a16412f2d137022b996cbd1be6d6d23664f4eb360b7a0be368579d5001067b30`,
packageSHA `79a039d66422c0ef5fd917f21eaa9b3be5e6984acf48a7acc830e8e9df2b285b`.
Deployed reference/negative/results acceptance is BLOCKED: creator cannot approve their own
package when multiple active Product Owners exist. Do not impersonate, create an approver,
alter membership or bypass the gate. Corrected cloud imports/builds passed as above;
independent Product Owner approval is the remaining deployed-execution gate.

2026-10-30 — **v0.2.0 deployed; authenticated execution acceptance blocked.** Backend/web0.2.0,
additive migrations001–025 applied locally; fresh/repeated migration smoke passed.
Praxis v1/v2 import, immutable Harbor0.25 packages, staged evidence isolation,
reference/no-op/negative checks, retained analysis and guarded agent mediation implemented.
174 unit tests passed. Production/type/lint/format/API-contract check passed. Full isolated
integration:89 passed (177.39s). Six baseline real-OIDC browser journeys and the new Harbor
browser journey passed, including the history-label refresh (30.4s). Deployment checks pending. Earlier runs caught an expired historical
mock window, a test UUID/string mismatch in sampled second grading, and interference from
independent browser/worker activity in exact event-count tests. Repaired only the test
fixtures and ran sequentially with the app worker stopped. No paid calls made.

First real invitation created on existing GCP host: username `anvil-admin`, email
`admin@adi-labs.ai`, roles Admin/Product Owner/Researcher. Protected temporary credential:
`.local/invitations/anvil-admin.json`; first login forces password change. No email sent.
The reserved username `admin` was rejected without modifying its existing identity.
Full Library-field reconciliation and new-task paid execution remain unverified/blocked.
Resume from the active tests and [workbench runbook](docs/runbooks/praxis-harbor.md).

2026-10-01 — **Deployed to Google Cloud: https://anvil-34-36-217-66.sslip.io** (commit
`401f98e`, project `adi-anvil-mvp-2026`, us-west1-a). The org policy
`compute.vmExternalIpAccess` forbids VM external IPs, so per user choice the VM is private
(Cloud NAT egress, IAP SSH) behind a global external Application Load Balancer with a
Google-managed certificate for `anvil-` and `auth-34-36-217-66.sslip.io`; Caddy routes HTTP from
load balancer ranges only. Billing slot freed by the user unlinking empty `cs-project-kx8bsqkz`.
Deployed smoke passed: backend HEALTHY, API health, OIDC discovery issuer, TLS, web 200,
HTTP->HTTPS 301, login redirect 307, unauthenticated `/me` 401, public Keycloak admin 404.
Not yet run on GCP: first invitation and browser sign-in, fixture run/review/report journeys,
worker restart, upload persistence, snapshot restore. Live inference and email remain disabled.

2026-10-01 — **Cloud deployment path built and rehearsed locally; not yet deployed.** User
requested GCP deployment like Praxis and approved: create project `adi-anvil-mvp-2026`
(us-west1), single e2-standard-4 VM + compose, sslip.io hostnames from a static IP,
$150/month budget alert. Added explicit validated `ANVIL_ENV=cloud` (HTTPS origin/issuer,
live providers and real email forced off, Secure cookies; synthetic seeds, demo projects and
local backups refuse cloud; local guard unchanged), `anvil.cli invite` (real Keycloak identity,
temporary password, explicit roles), backend/web images, `infra/gcp/` compose stack
(Caddy TLS, production Keycloak on PostgreSQL, private PostgreSQL/Neo4j), startup script,
Cloud Build config and idempotent `deploy.sh`/`invite.sh`. Local production-mode rehearsal
(Caddy internal CA) passed: migrations001–018, realm import, OIDC health via public issuer
name, invite idempotency/conflict refusal, login with forced password change, Secure cookies,
`/me` roles, public Keycloak admin 404, cross-origin CSRF 403, logout. `pnpm check` passed;
146 units and67 integrations passed. E2E browser journeys not rerun. Cloud provisioning is
blocked on the billing account ID; the configured project was not accessible. No cloud
resources were created.

2026-09-29 — **Local provenance increment verified.** User authorized autonomous local
execution. Extended the existing importer with immutable source owner declarations,
schema018, exact-version provenance and row lineage. Legacy sources stay unclassified;
only explicitly declared ADI synthetic sources can publish pending reviewed rights/privacy
controls. No partner fixtures, paid calls or external actions. `pnpm check` passed;
130 units,67 integrations (final rerun39.55s) and4 browser journeys passed (45.6s).
Final web type check and formatting passed. Fresh/repeated001–018 passed in retained
`anvil_migrationcheck_446c2001b9f4`. See the provenance report for scope and limits.

2026-09-29 — **ANV-BF-001 scoped Factory path locally verified.** User confirmed
executing TaskProfile/recommendation first and extending the existing registry;
GEO/intent-gap specs remain undefined. Added immutable confirmed profiles, explicit
catalog metadata registration, deterministic weighted ranking with hard filters,
gaps/composition advice and exact-version Suite draft creation in the existing shell.
Migration017 applied; no new service/database/catalog, dependencies, live calls,
external sends, schedules or remote publication. All supported data is original ADI
synthetic; no Bodhium data fabricated. See `docs/generated/ANV-BF-001-report.md` and
`docs/runbooks/benchmark-factory.md` for exact paths, commands and limits.

Final source checks: `pnpm check` passed lint/format/types/production build/OpenAPI;
`pnpm test:unit`124 passed; `pnpm test:integration`67 passed (38.13s);
`pnpm test:e2e`4 passed (46.2s). Fresh/repeated001–017 passed in retained isolated
`anvil_migrationcheck_ef26060f5c00`. Factory screenshot visually inspected.
Initial new assertions and a preexisting repeat-run fixture-selection defect were
repaired without weakening security gates. Current app restarted at3202/API8200.

Full Benchmark Factory acceptance remains partial: registration is metadata only;
full manifest/adapter smoke release, TaskBank profiling, measured cost/runtime,
global optimal composition and100,000-task execution remain outstanding. Matching
is limited to current qualified synthetic static fixtures; interactive marketing is
explicitly excluded from this path. Paired benchmark/recommendation bindings and
their exact task union are checked even for generic Suite creation. No hidden
reference payloads are used for matching. Live verification remains blocked;
schema017 backup/restore and destructive rollback were not run. Next ordered slice:
Night2 provenance/owner-lineage alignment for the already-built CSV/JSONL importer;
do not rebuild its upload/jobs/versioning. Stop after this requested increment.

2026-09-28 20:20 UTC — **Registered 12-week marketing workflow verified locally;
paid launch remains blocked at the user's request.** User confirmed that the API key
is not configured and two real Admin approvers are unavailable. Implemented the
trusted draft importer, exact task/suite/protocol/connection bindings, external
processing rights scope, run readiness/approval UI, bounded OpenAI Responses adapter,
13-step LangGraph/PostgreSQL runtime, immutable dispatch intents, preserved usage,
review handoff and conservative $100 cumulative/$13 run reservations. No live calls,
real paid approvals, external sending or remote publication were made.

`pnpm check` passed lint/format, types, production webpack and OpenAPI generation.
`pnpm test:unit`: **116 passed**. `pnpm test:integration`: **66 passed**,37.71s.
`pnpm test:e2e`: **3 passed**,47.3s total (diagnostic26.8s, marketing6.9s,
CSV/JSONL import7.7s). Browser screenshot `artifacts/test-runs/marketing-readiness.png`
was visually inspected. Initial browser failures found an import-assignment timing
bug and new-test account-switching assumptions; readiness gating, automatic search
and isolated OIDC contexts resolved them. No final verification failure remains.

Migrations001–016 were applied and repeated from empty schema in the isolated mock
database `anvil_marketingtest_12df460a55ec`. The real worker dispatched all13 mocked
responses, persisted the review interrupt and resumed after two synthetic software-test
reviews. Committed-intent interruption becomes unknown without retry; captured-output
interruption applies once without another call; stale lease and changed environment
binding are denied. Actor prompts exclude private future state/references. Evidence:
`artifacts/test-runs/marketing-mock.json`. Mock outputs are isolated from the main app
database and are not model performance. Main-browser acceptance stops at a draft run.

Scope limits: real identity onboarding, actual model/account access, real paid approval
exercise, live verification and billing reconciliation are outstanding. All API reservations
are retained conservatively; reported usage is not a verified bill. Pricing expires
2026-10-05. Runtime hashes prevent resuming a changed harness. General imported tasks,
other live providers and later ingestion/privacy increments remain outside this slice.
Schema016 backup/restore was not rehearsed; earlier schema012 recovery evidence remains
historical. Follow [marketing setup](docs/runbooks/marketing-live.md); do not relabel
demo accounts or grant fabricated approvals. Anvil was restarted; web3202 and API8200
both returned HTTP200. Staged secret scan checked216 tracked files with zero findings;
`git diff --cached --check` passed. This entry is included in the local implementation checkpoint;
no remote publication. Work stops after verification of this requested workflow.

2026-09-28 19:38 UTC — User requested enabling execution and selected the full
12-week interactive marketing task. New bounded implementation session (eight-hour
maximum, stopping by 2026-09-29 03:38 UTC). Implement the interactive binding and
verify locally; exact selection remains OpenAI `gpt-6-sol`, cumulative $100 ceiling.
No paid launch or fabricated Admin approval. User subsequently confirmed missing keys
and real approvers, and explicitly requested leaving paid launch blocked.

Status: **LOCAL DIAGNOSTIC SLICE VERIFIED — FULL MVP ACCEPTANCE PARTIAL**

2026-09-28 19:16 UTC — **Task & Data Import and advanced-ingestion Increment 1 verified.**
The user resumed work with both ingestion specifications after the explicit halt. Per the
advanced spec's §14, this delivery implements the current daily increment, not all six.
CSV/JSONL upload → durable validation/mapping → immutable DatasetVersion → exact suite
attachment → Run Console configuration is working. A draft run snapshots the exact
dataset ID, TaskSpec version, source/content checksums and task count. Arbitrary imported
tasks remain blocked from fixture dispatch and external-result substitution. No live calls.

Schema013 was applied before the halt; schema014 adds durable ingestion. Original records
and volumes were retained. Raw sources stay quarantined; actor/reference records are
separated. Logical200-record chunks use the existing PostgreSQL job queue, scoped author
transactions, lease fencing, cancellation/retry and bounded local transient backoff.
Static read-only Anvil Help and shared required-field/error-summary forms are included.
Later connectors, generation and PII processing are explicitly not implemented. This is
not a qualified runtime for the separate 12-week marketing task.

Verification: `pnpm check` passed lint/format/typecheck/production build/OpenAPI;
`pnpm test:unit` **103 passed**; `pnpm test:integration` **65 passed**. Full
`pnpm test:e2e` **2 passed** on final source (44.8s); expanded CSV+JSONL/help/configuration test
`pnpm test:e2e -- task-import.spec.ts` **1 passed** (10.7s total). Import integration
verifies atomic rollback on an injected insert failure, publish replay, immutable v1/v2,
exact run pinning, reference isolation, SIGKILL after a committed chunk, stale-lease denial,
cancel/resume without duplicate chunks, and bounded transient retry. Fresh/repeated001–014
migrations passed in retained `anvil_migrationcheck_9ca8c2c0ab5a`. Screenshot
`artifacts/test-runs/task-import-config.png` inspected. Anvil is running at3202/API8200.
Initial publication row-lock permission failure and CSV mapping-order UI issue were fixed;
no unresolved verification failures. Existing Authlib deprecation warning remains nonfatal.
The current branch retains this verified addition; previous checkpoint/counts below are historical.
Next daily increment is PDF/Parquet extraction; read its specification before proceeding.
See [five-minute import demo](docs/runbooks/task-data-import.md) for limits and remaining gates.

2026-09-28 marketing-task addition: user selected OpenAI, confirmed exact model `gpt-6-sol` and a $100 cumulative API ceiling. Created `task-packs/marketing-12-week/`: original synthetic Northstar Flow launch, 64 historical channel-week rows, 8 fictional interviews, actor instructions, input checksums and operator rubric. `scripts/marketing_task.py` provides a network-free 12-step development environment with budget carryover, delayed conversions, fatigue, capacity losses and disruptions. This is **not integrated with or qualified for Anvil live execution**. No existing user records, runtime services or approvals were changed. No model calls were made. Secret readiness has not been reconfirmed; rights, actual distinct-Admin approvals and live runtime implementation remain outstanding.

Task-pack checks: `python3 scripts/marketing_task.py generate` passed; `python3 -m unittest discover -s tests -p 'test_marketing_task.py' -v` **9 passed**; `python3 scripts/marketing_task.py rehearse` completed all12 steps with $106,000 simulated spend,47 simulated customers and $2,255.32 CAC. These are scripted software feasibility results, **not model performance**. Ruff check/format and `git diff --check` passed for the addition. Full application/browser/integration suites were not rerun for this isolated task pack; prior application results below remain historical. Next live work requires the qualified interactive binding, durable dispatch/step controls, actor isolation and real paid gates; the task pack does not bypass them.

New authorization: user instructed “ok continue the work” after the proposed additional eight-hour window. Resumed 2026-09-28 11:24 UTC; new stop deadline 2026-09-28 19:24 UTC. Single writer; no live inference or external publication authority. First action: repair lint and verify the final prior-session changes, preserving all data and source.

Current source checkpoint: `0adfcd9` on `build/overnight-v1`. No remote publication. Latest unit/integration totals: **89/64 passed**. Production check passed. Real-OIDC browser passed29.5s test/47.4s total. Schema012. Main web/API/worker and infrastructure are running; clean-test services are stopped with all volumes retained. The updated morning report and JSON record current evidence and remaining work.

15:46 UTC: Disabled-account assignment and same-person multi-role negatives passed. Authenticated reads leave business tables unchanged except exact append-only access auditing; the test freezes independent background jobs/projection during measurement. Export canary, ZIP paths/allowlist/hashes and CSV checks passed. Independent build/89 units and fresh startup/browser/62 integrations passed after two explicit fixture-prerequisite repairs. Final main suite64 passed; no unresolved final-check failures. Next development scope: scanner/partner qualification, structured editing and remaining baseline/security permutations, then separately authorized and qualified live integration. No paid authority or real sender configured.

Historical15:30 UTC rehearsal: temporarily stopped the main app/services while a fresh checkout used the same loopback ports under separate Compose project `adi-anvil-fresh-3e1ac27`. Rehearsal finished and original services/app were restored; both sets of volumes are retained. Never run the clean checkout's default setup against the main Compose project.

15:25 UTC: All latest checks passed. Expanded graph lineage/atomic ordering, descriptive claim registry, fixture capture bounds and role/project provider/delivery negatives verified. Repeated400-episode load:39.84s execution,232.4ms table readiness,1.18s first progress after worker restart, zero duplicate invocations; all400 reviews pending. `pnpm demo:walkthrough` prepared project `ea1cc06d-3ad8-4e9c-8e89-87f27b2d2d82`: three cases, reviewed6 with3 pass/3 fail/mean85, plus separate6 pending practice episodes. Actual PDF visually inspected. Current schema012 backup restored into `anvil_restore_2f647051f0bc`, verifying4,856 checkpoints/1,898 artifact checksums/846 pending reviews. Copied review resume, isolated restored graph174 nodes/169 edges and actual Neo4j outage/rebuild passed. Next: local checkpoint and restart, then remaining bounded security/accessibility checks and current clean-checkout verification. See `docs/runbooks/morning-walkthrough.md` for the usable UI map. No live calls or real mail.

15:10 UTC: Readiness checkpoint `b39b799` saved. Subsequent graph ordering, limits and claims work:89 units/58 integrations and production check passed; browser25.0s/47.0s passed. Neo4j actual rollback/out-of-order tests, checkpoint/private-reference isolation, cancelled durable resume, cooperative fixture byte/time limits and strict reviewer state-injection tests pass. Generated descriptive claim registry is included in evidence ZIP; report copy limits enforced; updated one-page PDF rendered and inspected. Latest expansion adds family/capability/episode/finding graph lineage and immutable source family/exposure guards;61 integrations and fresh/repeat migrations001–012 passed (`anvil_migrationcheck_7050227e489a`). App currently stopped for production check; restart and expanded graph-browser test next, then remeasure400-episode batch, prepare a clean three-case morning demo and current backup. All extra migrations and graph changes remain uncommitted.

14:41 UTC: Added a version-bound source readiness/gap ledger and case UI. Missing/partial annotations block qualification, launch/resume and release; resolving an annotation cannot replace actual evidence or rights. Data Engineer/assigned reviewer guards, stale version/ETag/replay, foreign evidence, source-version isolation and launch block tested. Partner source cannot qualify under a synthetic source label. Fresh/repeated010 passed in `anvil_migrationcheck_4c204bf144f6`. Browser initially raced the asynchronous search result; waiting for the actual new case heading fixed the test and it passed. Expanded cross-project command matrix passed with unchanged foreign resource versions. Next: final formatting/check and local checkpoint for this milestone, then remaining scientific/export and execution-boundary tests. Schema010 backup not yet rehearsed.

14:27 UTC: `pnpm check` passed; integration50 passed, including alternate valid answer credited100/pass, exact draft replay, immutable execution bindings and revoked-rights/author guards. Initial membership-revocation test incorrectly attempted a forbidden worker update; corrected to owner-only setup followed by non-owner guard and passed. Migration009 fresh/repeat passed in `anvil_migrationcheck_d16294d30e92`. Backup `.local/backups/20260928T142451Z-e43d0121` restored to `anvil_restore_9dec35627311` with2636 checkpoints,420 pending reviews,1049 artifact checksums; copied review resume and isolated graph81 nodes/39 edges passed. Main app running latest guards. Browser regression in progress; next checkpoint after that result, then source readiness/gap workflow.

14:17 UTC: The standalone `node tests/load_fixture_batch.mjs` rehearsal passed on a new isolated project: 200 repeated synthetic task variants from only three independent cases/families, 400 episodes, 400 pending human reviews, no duplicate invocations. Execution took31.07s; 400-row UI ready267.8ms; first progress after registered-worker restart1.22s. No model performance measured or live inference. Evidence: `artifacts/test-runs/load-fixture-performance.json` and `load-run-console.png`. Source-version migration008 is applied. Schema008 backup/restore remains to run; prior schema007 recovery evidence is historical. Next exact action: complete `pnpm check`, restart `pnpm dev`, run integration and browser regressions, then backup/restore and checkpoint.

Historical first-window stop audit: clock checked at10:52:30 UTC after the10:43 deadline, implementation stopped, and the user subsequently authorized this continuation. The earlier lint failures were repaired and verified. Prior-window [morning report](docs/generated/morning-report.md) will be replaced at this window's handoff; its old no-commit/test counts are not current.

- Authorized launch: 2026-09-28 02:43 UTC; stop deadline: 2026-09-28 10:43 UTC.
- Single writer; no remote or live inference authorized.
- Tools: Node 24.21.0, pnpm 10.34.5, Python 3.14.6, uv 0.12.19, Docker 29.8.0, Compose 5.5.1, arm64 macOS.
- Docker verified with authorized sandbox escalation. Existing Git identity available.
- Web ports 3200 and 3201 occupied: use 3202, preserving unrelated processes.
- Live verification blocked: no keys, exact models, budget or independent paid approvals.
- Next: resolve independent dependencies, infrastructure and root launcher.

Resume evidence (11:34 UTC): `pnpm setup:local` passed idempotently; `pnpm dev` running; `pnpm check` passed lint, TypeScript, production webpack build and contract generation. `pnpm test:e2e` passed the complete six-episode existing fixture journey after automatic-kit changes. New request-byte limit and API create idempotency fixes verified by `pnpm test:unit` (83 passed) and `pnpm test:integration` (21 passed). Actual generated A4 PDF rendered with sips and visually inspected: legible single-page white background. Latest security changes still require browser regression. No live inference. Next: dispute/cancellation and graph outage/rebuild verification, remaining intake/release requirements.

Resume evidence (11:42 UTC): additive Alembic 003 import batch/receipt schema applied. Partner manifest dry-run/atomic commit/deduplication/quarantine tests pass. Integration suite now 23 passed, including real Neo4j rebuild/replay and simulated outage fallback. Expanded E2E passed automatic provisional/approved kits, deliberate dispute with third-identity adjudication, cancellation, and invocation counts. Intake and provider configuration UI added; TypeScript passed. Findings now validate finalized episode, bound criterion/capability and verbatim evidence before submission. Latest UI/graph/finding changes await full regression. Source/credential scan reported zero known local-secret matches. Preparing first local checkpoint; all functionality remains partial against the full P0 matrix.

Resume evidence (12:14 UTC): checkpoint `7377af7` created locally, no remote. `pnpm test:unit`: 83 passed; `pnpm test:integration`: 31 passed (signed OIDC claim negatives, successor history, withdrawals included). Expanded E2E passed rights revocation and successor download invalidation. `services/backend/.venv/bin/python tests/graph_outage.py` now passed actual Neo4j stop/fallback/start/rebuild with unchanged episode checksum; first run caught startup timing in the test harness, fixed bounded retry and reran successfully. Persisted evidence ZIPs and rights-review UI added. New isolated-project/mobile browser run in progress. Next: finish remaining findings/release/fixture delivery/operational requirements and acceptance evidence. Deadline remains 19:24 UTC.

Resume evidence (12:28 UTC): findings creation/review and actual queued network-free mail simulation passed in a fresh-project E2E (11 distinct OIDC accounts, 19.8s). Fixture mail API rejects non-.invalid addresses, requires distinct sender Admins and exact release-owner approval, rechecks suppression and evidence, and preserves terminal unknown acceptance without resending. 32 integration tests passed; 85 unit tests passed including zero-denominator/unknown/cancelled separation. `pnpm check` passed. Fresh Alembic 001–004 plus repeated upgrade passed on retained `anvil_migrationcheck_c8e3936a3f74`. `pnpm audit --prod --json`: zero advisories across 102 production dependencies. Worker operational-failure terminal handling was added after latest E2E and needs targeted verification. Python advisory audit running. No real email/model requests. Source changes after first checkpoint not yet committed.

Resume evidence (12:47 UTC): backup `.local/backups/20260928T123640Z-dd7587c3` restored to retained `anvil_restore_6f9904fd6b15`; 386 checkpoints, 3 pending reviews and 167 artifact checksums verified. `tests/restore_resume.py` finalized one copied pending episode using the copied artifact store, with unchanged invocation count and original episode. Python audit: 84 dependencies listed, zero advisories; local unpublished `adi-anvil` skipped. Immutable Compose image digests started successfully with retained volumes. CI/Dependabot/runbooks prepared locally, not executed remotely. Input qualification now rejects duplicate/cross-source actors; suspicious/oversized file fixtures remain quarantined/blocked. Latest integration: 40 passed; E2E passed 19.7s after correcting a repeat-import column typo. UI/test formatting and TypeScript passed. Next: ambiguous-reference resolution and external result import; no complete-MVP claim.

Evidence below reflects the prior session unless updated above.

Resume evidence (13:56 UTC): local checkpoint `664703a` saved the verified import/recovery slice. Clean archive `.local/clean-checkout-664703a` installed locked JS/Python dependencies offline into new directories with no copied credentials; production check passed. First clean unit run lacked `ANVIL_FIXTURE_MODE`, corrected the explicit test environment and88 tests passed. Main app running. Subsequent uncommitted work: abrupt SIGKILL fixture recovery before dispatch/after persisted output and matching-token expiry tests passed; interactive graph keyboard/320/768/1440 browser checks passed, and501 historical links cannot starve current edges. Migration008 applied and fresh/repeat upgrade passed in `anvil_migrationcheck_6a4a305ec580`. Source imports now append versions to one case and retain exact receipts; replay and expiry/no-rights-inheritance tests passed. Synthetic inventory now200 identities/400 versions/100 families. Last full integration46 passed before latest expiry/count additions; unit89 passed. Latest source needs formatting, full checks/browser rerun and new schema008 backup. No live inference or real sending.

Resume evidence (13:35 UTC): `pnpm check` passed production build, types, lint and regenerated external/review/pagination contracts. Unit88/integration42 passed. Expanded real-OIDC browser journey passed (20.9s test,34.7s total), including customer-reported aggregate import and paginated case-bank search with29 actual sources versus3 published-task sources. External import integration passed actual durable review, separate producer scores, immutable execution binding and origin-preserving approved PDF/email/ZIP; rendered PDF visually verified. Fresh/repeated migrations001–007 passed in `anvil_migrationcheck_90a3bf87ef41`. Synthetic200-source list/detail p95 measured31/19ms through ASGI+PostgreSQL, concurrency1;400-episode capacity not tested. New launcher collision/readiness and nonlocal-config guards passed. Schema007 backup restored to `anvil_restore_5f1ed4794b68`:664 checkpoints,3 pending reviews,373 artifact checksums; restored worker resume and isolated graph rebuild passed. Next: complete source formatting/checkpoint, clean independent install, remaining security/operational criteria. Live calls still blocked.

Resume evidence (12:57 UTC): checkpoint `387648a` contains the verified continuation through fixture delivery, restoration and security work. Additive migration 005 adds assigned-reviewer issue flags and independent adjudicator resolutions. Expanded browser journey passed (19.0s): return-to-review and invalid-evidence resolution both exercised; invalid episode finalized with null score and invocation count one. `pnpm test:unit`: 85 passed; `pnpm test:integration`: 40 passed. `tests/migration_smoke.py` passed fresh/repeated migrations 001–005 in retained `anvil_migrationcheck_a9e959d63133`. New source formatting applied. Next: external-result import with preserved origin and no fabricated trajectories.

| Milestone                                 | State                                                           | Evidence                                                                                                                       |
| ----------------------------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| M0 Preflight, locks, isolated scaffold    | Verified local path                                             | Independent locked offline clean-checkout install/build, named services, pinned images and safe launcher                       |
| M1 Identity, API/DB, shell                | Core path verified; security matrix incomplete                  | Real OIDC11 identities, CSRF/role/project negatives, RLS; no production identity readiness claim                               |
| M2 Intake, qualification, suite/protocol  | Core path verified; baseline gaps remain                        | Source versions/receipts, rights expiry, rubric/task reviews, frozen bindings; general uploads quarantined                     |
| M3 Durable fixture evaluation + review    | Core path and400-episode processing verified                    | Blinded double grading, dispute/invalidity, SIGKILL recovery, cancelled/unknown states;400 human reviews intentionally pending |
| M4 Diagnostics and graph                  | Core bounded local path verified                                | Family/capability/task/episode/finding links, atomic ordering, actual outage/rebuild, restored graph and keyboard navigation   |
| M5 Report, release, Sales Kit             | Core local path verified; semantic claims remain human-reviewed | Descriptive claim registry, real downloads, one-page visual QA, rights invalidation and network-free mail simulation           |
| M6 Provider adapters and authorized smoke | Mock contracts passed; live blocked/unqualified                 | 73 SDK transport contracts; no inference; paid gate integration incomplete                                                     |
| M7 Verification and morning handoff       | Current local evidence recorded; full acceptance partial        | 89 unit/64 integration, production/browser/load, independent startup and schema012 recovery passed; live/remote CI not passed  |

Build agent maintains below: start/deadline, current commit, versions, last passing command, failures, pending questions, next exact action, local URLs/processes and safe resume instructions. Keep secrets and raw candidate/source content out of this file.

Latest evidence (03:16 UTC): `python3 scripts/local.py migrate && python3 scripts/local.py seed` passed; `python3 scripts/local.py integration` passed 2 tests; `pnpm exec playwright test` passed 1 real-login journey in 10.3s. Fixture expected numeric outcomes verified. Initial E2E failed on a too-short test evidence quote; corrected to full JSON field span, preserving product validation.

Runtime URLs: web http://127.0.0.1:3202; API http://127.0.0.1:8200; Keycloak http://127.0.0.1:8180. Credentials: `.local/demo-accounts.md` (owner-only). Logs and process registry in `.local/`. No model calls made.

Environment issues: optional Playwright Chromium download failed (network timeout/DNS); tests use installed Chrome with isolated profiles. Turbopack production build failed on subprocess port permission; supported webpack build being tested. Resume: review restart/dispute tests, graph projection/fallback, report/downloads, provider mocks, remaining P0 hardening.

### UC1 ordered Scheduler

- M0 verified signed membership against all 240 imported r9 cases, saved native v12 and the historical run-0277 manifest read-only. M1 froze the opt-in order through preview, save and admission while preserving the native selector and digest. New isolated branch `codex/uc1-ordered-scheduler` from serving `3689481`. Separate reporting worktree preserved.
- M2 passed disposable PostgreSQL native and ordered admission-selector, queue and retry checks. Each mode covered two lanes, two repeats, 32 ordinary positions and four identical E07 assignments. Studio independently verified reset isolation. Zero provider activity or new serving suite/run writes.
- Targeted tests 90 passed. TypeScript, Ruff and Git whitespace checks passed. Evidence and setup-skill contract in [Scheduler handoff](docs/agent-team/runs/uc1-ordered-scheduler/handoff.md). M3 review, deployment and first use remain separate gates.

### UC1 combined local release candidate

- Scheduler and the newest accepted reporting source are combined. The Steps 3–5 source hash comes from M2, which superseded the P4 snapshot for that file. Exact reruns reproduced 16 M2 receipts, 72 Steps 3–5 statuses and 64 unchanged official criterion receipts. The three source-evidence gaps remain blocked.
- The authenticated report and PDF routes now read a private, exact-pass server attachment. Fixture Promptfoo labels are restricted to approved controlled replays. Real deterministic attachment accepts GoRules ZEN only through the network-disabled runner after a separately pinned post-run qualification. The PDF jobs can run with the model and execution workers disabled.
- Both Scheduler modes passed authenticated suite readback, offline admission, persisted per-lane order and retry tests. The E07 mapping matched. Release and retained gates are tracked in the local deployment receipt.

## C4 sign-in and roles

The isolated build accepts its Keycloak realm session, applies only the RL Admin and RL Engineer profiles, and records the person's audit snapshot. Verified logout uses one receipt keyed by issuer, client and token ID. Six in-process fixtures and the web type check passed. The owner setup, database migration and browser smoke test remain separate.

## I9b environment readiness

Admin → Environments shows arrived projects, Studio compile and image progress, and the six qualification checks. The Gym verifies Studio's recorded local image digest and qualifies it in an isolated episode. Migration 107 supports data-free V4 identities alongside the legacy seed constraint. Scratch PostgreSQL, in-process engine probes, Next build, typecheck and local mocked browser evidence are recorded in Checkpoint 16. The signed-in owner walkthrough remains pending.

## D-77 Part 2 step 1

Authoring V4 exports arrive through the authenticated push intake. The Gym verifies the canonical bytes, uses the existing publication and project admission checks, and sends the verified receipt bytes to Authoring. Migration 108 adds a workspace-scoped arrival queue. Startup and three-minute checks find missed exports. Projects shows the arrival state and gives the workspace Admin Retry on refusals. The scratch database, 12 contract cases and a local mocked browser check covered this flow. The build restart and its saved exports remain pending. Full evidence and rollout notes are in Checkpoint 17.

**Principles check.** P1–P11 and P19 preserve the template, environment, data, suite and scoring rules. P12–P16 keep Export with the person and make delivery a generic product action. P17–P18 use the existing screen controls. P20–P24 keep verification local and owner provisioning separate.

### Eval M1 · A-417 to A-419

The evaluator catalog publishes twelve standard versions. A Studio Admin saves Eval Fit separately from the procedure, and an RL Admin starts Make ready on the arrived project. The worker pins the export and eval set, checks the standard vectors and plan rules, and records a receipt and progress. The standard vectors are development evidence. SME confirmation, suite case qualification and the signed-in all-eight walkthrough remain pending. Checkpoint 19 holds commands and evidence.

## D-77 rows 4–8 and standard evaluator v2

The signed Studio registry intake mirrors publication and Fit snapshots alongside the sequenced environment log. Admin → Environments correlates the saved release's fit with a mirrored image and shows its receipt. Gym catch-up uses the registry cursor after startup and every three minutes. Make environment ready remains an RL Admin action. The standard evaluator catalog includes v1 and v2, with pin verification and additional development examples and faults. Checkpoint 17 records verification and the pending C4 acceptance.

**Principles check.** P2–P3, P6 and P9–P10 preserve the pinned procedure, data-free environment and suite boundaries. P12–P17 retain person-attributed decisions and shared controls. P19 keeps evaluation coverage separate from scoring. P20–P24 keep verification in fixtures and leave live provisioning with the owner.

### M5 dataset and suite work · A-423 to A-425

The branch adds versioned bank selection, the Data Studio and Tasks views,
suite pins, and the Forge readiness read. Scratch tests exercise customer
splits and suite pin stability with fixture qualification receipts. V4
rule-derived reference execution and the all-eight acceptance remain open.
Owner build actions and deployment remain pending review.

### M5 case qualification · A-426

Dataset qualification derives answers through approved ZEN decisions and matches
them through a disposable reference run against the pinned environment tools.
Scratch covered generated receipts, three stable suite experiments, the actual
eight arrived project snapshots and the approval stop. The actual projects had
zero approved rules when checked. Three cohorts needed new synthetic cases.
Checkpoint 23 records the scratch results and outstanding owner actions.

### D-88 Rule Studio bank values and real case checks

Rule Studio sends Authoring field counts, code lists and identifier patterns from the fitted bank projection. The check receipt includes output counts for up to 30 bank cases run in offline ZEN. Readiness rechecks older approvals against the scoped bank while preserving the review history. Checkpoint 27 records the isolated verification and the Authoring error-handling evidence.

### D-89 judgment rules

Rule Studio registers policy-backed judge points against the arrived project and cited steps. Make evals ready creates M4 calibration sets and includes evaluator 13 once each point clears the 95% gate. The saved suite pins the readiness receipt and judge version. Mock runs show the points, verdicts and agent quotes in the Process tab. Checkpoint 28 records scratch verification and the existing case-reference dependency.

### D-100 and D-101 fixed-rule conversion and reasoning

RL Admins and RL Engineers can request a fixed draft from Rule Studio. Drafts can use approved fixed answers from the same project. Blocked drafts identify missing facts or rules that need a fixed approval. Approval keeps existing judge points. D-98 proof and grading recompute pinned dependencies from case evidence. Runs seal reasons beside step outputs, with a 600-character cap. Evaluator 13 grades reasons using approved judge points, and Efficiency reports reason length and judge usage. See Checkpoint 34 for verification.
