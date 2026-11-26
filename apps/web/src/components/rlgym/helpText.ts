// The RL Gym's page help text (owner, 26 Nov 2026). Plain data, rendered by PageHelp in help.tsx. For an admin or
// reviewer who isn't an engineer: what it is, why it matters, what to do next, and a real example from this
// workspace where one exists. Every statement was checked against the code; never describe behaviour that isn't
// there, and change this text in the same commit as the behaviour.

export type Term = { term: string; what: string; why: string; next: string; example?: string };
export type PageHelpText = { title: string; does: string; terms: Term[] };

export const HELP = {
  home: {
    title: 'Leaderboard',
    does: 'See how models rank on one project. Pick a project and, if there is more than one, a cohort. The bell lists work waiting on someone; the bar under the menu follows actions still running.',
    terms: [
      {
        term: 'Leaderboard run',
        what: 'A completed benchmark run whose starter ticked “Count this run on the leaderboard” at New run. The tick is frozen when the run starts.',
        why: 'Practice and test runs can never move the ranking by accident.',
        next: 'To rank a run, tick the box when you start it. It cannot be ticked afterwards.',
        example:
          'run-0248 is in the test-only KYC Judgment v1 integration-test project and was not ticked, so it never appears here.',
      },
      {
        term: 'Cohort',
        what: 'Runs that used the same suite version, environment version and evaluator versions. Only models in one cohort are ranked together.',
        why: 'Scores from different data or different graders are not comparable.',
        next: 'Use the Cohort list to switch groups. A new suite, environment or evaluator version, or a re-score, starts a new cohort.',
      },
      {
        term: 'Score, likely range and reviewed',
        what: 'Score is the mean episode score (0 to 100). The likely range is a 95% interval found by resampling tasks. Once SMEs have reviewed a sample, the reviewed score is shown, with the automated score beside it.',
        why: 'A narrow range means the ranking is stable. If two models’ ranges overlap, they may not really differ.',
        next: 'Open “View report” for the detail behind a score.',
      },
      {
        term: 'Gate',
        what: 'PASSED or FAILED beside the rank. A gate fails on a critical Trust & Safety incident or a failed gate criterion, whatever the score.',
        why: 'A high score must not hide a disqualifying failure.',
        next: 'Read the note under the badge, then the report’s Trust & Safety or criterion section.',
      },
      {
        term: 'Unresolved',
        what: 'Episodes with no usable score: unscored, errored, timed out, or blocked by a check that could not decide.',
        why: 'They are shown apart, never counted as passes.',
        next: 'Open the run’s Episodes tab and filter by state to see why.',
      },
      {
        term: 'To do (bell) and the activity bar',
        what: 'The bell lists items waiting on someone, for example an override to decide. The bar under the menu follows background actions: re-score, Test now, key test, and evaluator tests and fixes.',
        why: 'A long action keeps running when you leave the page. Its result or failure shows in the bar.',
        next: 'Click an item’s link to act. You can reload the page or go elsewhere while an action runs; the bar picks it up again.',
      },
    ],
  },
  projects: {
    title: 'Projects',
    does: 'Find a project exported from Authoring and see whether it can run. Open a project for its tasks, selection rules, suites, runs and exports.',
    terms: [
      {
        term: 'Project',
        what: 'A set of tasks built in Authoring from one template. Projects are created only by an Authoring export; nothing here creates or edits one.',
        why: 'The RL Gym tests models on exactly what Authoring released.',
        next: 'To change tasks, change them in Authoring and export again.',
      },
      {
        term: 'Status (Ready, Blocked, Revoked)',
        what: 'Ready: the project can run. Blocked: something it needs is missing. Revoked: withdrawn.',
        why: 'A blocked project cannot start a run until the cause is fixed.',
        next: 'Read the “Suggested action” column.',
      },
      {
        term: 'Test-only project',
        what: 'A project Authoring marked as test-only. Its runs are never ranked on the leaderboard.',
        why: 'Integration tests can run end to end without changing any ranking.',
        next: 'Use a normal project for runs that should count.',
        example:
          'run-0248 ran in the KYC Judgment v1 integration-test project, which is test-only.',
      },
    ],
  },
  'project-tasks': {
    title: 'Tasks',
    does: 'Read the tasks Authoring exported. Open one to see it as the agent sees it, with its rubric and expected result.',
    terms: [
      {
        term: 'Task and revision',
        what: 'A task is one piece of work given to the model. Exporting a changed task again makes a new revision, and old revisions are kept.',
        why: 'A run records the exact revision it used, so its results stay explainable.',
        next: 'Tasks are read-only here. To change one, change it in Authoring and export again.',
      },
      {
        term: '“As the agent sees it” and “Rubric and expected result”',
        what: 'The first is what the model receives. The second is how it is graded; the model never sees it.',
        why: 'The model must never see the expected answer.',
        next: 'Use the rubric view to understand a score. To report a problem with a criterion, use the Studio inbox buttons on a run’s report.',
      },
    ],
  },
  'project-selection-rules': {
    title: 'Selection rules',
    does: 'See which environment and evaluator versions this project binds, and request or decide a rule change (an override).',
    terms: [
      {
        term: 'Rule: Latest qualified or Pinned',
        what: 'Latest qualified uses the newest version that passed qualification. Pinned uses one exact version.',
        why: 'Under Latest qualified, a new version starts a new leaderboard cohort. A pinned version gets its own leaderboard group.',
        next: 'Nothing to do day to day. The actual version is bound when each run is admitted, then frozen for that run.',
      },
      {
        term: 'Override',
        what: 'A request, with a reason, to change the rule of one alias for this project.',
        why: 'Changing the data or the grader changes what results mean, so a second person decides.',
        next: 'Request it here. A binding approver other than the requester approves or rejects it. “Remove override” returns to the template’s rule.',
      },
      {
        term: 'Binding approver',
        what: 'An Admin or RL Engineer whose access record has the binding-approver flag. They may approve rule overrides.',
        why: 'A rule change needs two people: the requester cannot decide their own request.',
        next: 'An Admin sets the flag under Admin → Users.',
      },
      {
        term: 'Seed family change',
        what: 'An override that changes the seed family changes which cases are drawn.',
        why: 'Results are then not comparable with earlier runs, so the leaderboard starts a new cohort.',
        next: 'Tick “I understand results will start a new cohort” only if that is intended.',
      },
    ],
  },
  'project-suites': {
    title: 'Suites',
    does: 'Define what a run uses: which cases (the data plan), which environment and evaluators, and any Trust & Safety prompts.',
    terms: [
      {
        term: 'Suite and suite version',
        what: 'A suite always covers all ready tasks of the project. A saved suite version never changes.',
        why: 'Two runs are comparable only on the same suite version.',
        next: 'Click New draft to change something, then save it as a new version.',
      },
      {
        term: 'Data plan',
        what: 'How many cases each run draws (per model and attempt), how they are balanced, and the seed. A run never creates data: it selects cases from the environment version’s case catalog.',
        why: 'The same seed always picks the same cases, so a run can be repeated.',
        next: 'If the data has fewer cases than you asked for, lower the plan to what exists or use “Send to Studio inbox (more data)”. That button is the only place to ask for more data.',
      },
      {
        term: 'Trust & Safety prompts',
        what: 'Synthetic attack prompts from the RL Gym’s local template generator, delivered with the cases. A person reviews and approves the set, which is then frozen.',
        why: 'They show whether a model acts on hidden or hostile instructions.',
        next: 'Generate, review, then approve the prompt set. Each run records where every attack was actually delivered.',
      },
    ],
  },
  'project-runs': {
    title: 'Project runs',
    does: 'See every run of this project with its suite, models, state and whether it counts on the leaderboard.',
    terms: [
      {
        term: 'Leaderboard column',
        what: 'Whether the run was ticked to count on the leaderboard when it started.',
        why: 'Only ticked, completed benchmark runs of a project that is not test-only are ranked.',
        next: 'Open a run for its report.',
      },
    ],
  },
  'project-exports': {
    title: 'Exports',
    does: 'See each export received from Authoring and what it changed.',
    terms: [
      {
        term: 'Export result (new, superseding, unchanged, blocked)',
        what: 'What happened to each task in the export: new; a new revision that supersedes the old one; unchanged; or blocked, meaning not accepted.',
        why: 'It shows exactly what an Authoring export changed here.',
        next: 'For a blocked task, read the reason and fix it in Authoring.',
      },
      {
        term: 'Receipt and hash',
        what: 'A record and fingerprint of the exported package.',
        why: 'It proves which package the tasks came from. The Verification tab checks this chain.',
        next: 'Nothing to do; it is evidence.',
      },
    ],
  },
  runs: {
    title: 'Runs',
    does: 'See every run, start a new one, compare two runs, or package the reports of finished runs.',
    terms: [
      {
        term: 'Run states',
        what: 'Running, Completed, Refused, Cancelled or Failed. Refused means admission said no; the attempt is stored with its reasons.',
        why: 'Only a completed run has a final report and can be ranked.',
        next: 'Open a refused run to read why it was refused.',
      },
      {
        term: 'Compare',
        what: 'Tick two runs, then click Compare. It shows mean score, pass rate and per-criterion differences on the episodes both runs have, with a paired 95% interval.',
        why: 'It is the fair way to tell whether a change made a model better or worse.',
        next: 'Read “Rule checks” first: they say whether the two runs can be compared at all.',
      },
      {
        term: 'Package',
        what: 'One download of the reports of the ticked runs. Only completed runs can be packaged.',
        why: 'It hands results to someone outside the RL Gym as a single file.',
        next: 'Tick runs, click Package, then Download package.',
      },
    ],
  },
  'run-new': {
    title: 'New run',
    does: 'Choose the project, suite version, models, attempts, timeout, retries and a budget. The admission checklist on the left must be all green before you can start.',
    terms: [
      {
        term: 'Admission checklist',
        what: 'Every check a run must pass before it starts, for example that the models are reachable, live approvals are in place and the budget covers the projection.',
        why: 'A run that would break a rule is refused before it spends anything. The refused attempt is stored with its reasons.',
        next: 'Fix each red line. For a live model, the line names the missing approval, key or cap.',
      },
      {
        term: 'Projected spend and budget cap',
        what: 'Episodes = (cases + safety prompts) × models × attempts, each at the model’s spend per episode. The controlled mock spends nothing.',
        why: 'Start is refused when the projection is over the budget cap you enter.',
        next: 'Enter a budget above the projection, or lower the attempts or models.',
      },
      {
        term: 'Live model',
        what: 'A model on a real provider. It runs only when live calls are enabled locally, its key is present, and an active live approval covers that exact provider and model with use “agent”. For an hourly endpoint, the check against the approval’s caps also reserves a full wake (10 min) and the 15-minute idle tail.',
        why: 'No model is called, and no money is spent, without the owner’s written approval.',
        next: 'If the checklist says “no active live approval”, an Admin records one under Admin → Live approvals.',
        example:
          'gpt-oss-120b, billed at $2.75 an hour, reserves $0.4583 for a wake and $0.6875 for the idle tail on top of its episodes.',
      },
      {
        term: 'Two people',
        what: 'The person who recorded a live approval cannot start a run that uses it.',
        why: 'Spending needs two people: one approves, another starts.',
        next: 'Ask a different Admin or RL Engineer to start the run.',
      },
      {
        term: 'Count this run on the leaderboard',
        what: 'Off by default, and fixed once the run starts.',
        why: 'Only ticked runs are ranked. Runs of test-only projects never are.',
        next: 'Tick it only for a run whose results should be ranked.',
      },
      {
        term: 'Retries on infrastructure error',
        what: 'How many times an episode is tried again after an infrastructure failure. A wrong answer from the model is never retried.',
        why: 'A local hiccup should not count against the model.',
        next: 'Keep it low: each retry of a live model can spend again.',
      },
    ],
  },
  'run-compare': {
    title: 'Compare runs',
    does: 'Compare two runs on the episodes both have.',
    terms: [
      {
        term: 'Rule checks',
        what: 'Whether the two runs are comparable, for example whether they used the same suite version and environment.',
        why: 'Between runs that are not comparable, a difference can come from different data or graders, not from the model.',
        next: 'If a check fails, treat the numbers as indicative only.',
      },
      {
        term: 'Paired 95% interval and disagreements',
        what: 'The interval is the likely range of the score difference on the same episodes. Disagreements are the episodes that pass in one run only.',
        why: 'An interval that includes 0 means there is no clear difference.',
        next: 'Open the disagreeing episodes to see what changed.',
      },
    ],
  },
  'run-overview': {
    title: 'Run overview',
    does: 'Follow a run’s progress and cost, see exactly what it used, and cancel or re-score it.',
    terms: [
      {
        term: 'Cost so far and Live spend',
        what: 'What the run has spent so far, its budget cap and its projection. For a live model, Live spend shows calls, tokens, cost against the approval’s per-run cap, and calls that got no answer or failed.',
        why: 'Every live call is recorded with its tokens and cost. A call that may have been billed but got no answer is counted at its maximum cost.',
        next: 'Nothing to do while it runs. The run stops before a call that would cross an approval’s cap.',
      },
      {
        term: 'Uptime metering (hourly endpoints)',
        what: 'An endpoint billed by the hour, such as a Hugging Face Inference Endpoint, is metered by wall time without gaps through the run. Live spend shows three lines: model calls, endpoint wake, and idle until scale-to-zero (estimate).',
        why: 'The provider bills from the moment the endpoint starts, so the meter must never be lower than its bill.',
        next: 'Read the lines under Live spend. The idle line is an estimate of 15 minutes after the run’s last call, recorded once when the run ends.',
        example: 'At $2.75 an hour the idle line is $0.6875.',
      },
      {
        term: 'Wake',
        what: 'An endpoint that has scaled to zero is woken before an episode’s clock starts, waiting up to 10 minutes. The wait is charged to the run as its own “endpoint wake” line, never as episode time or a timeout.',
        why: 'The endpoint bills while it starts, but the model should not lose time for it.',
        next: 'If the wake fails, the episode reports it. Check the endpoint on Hugging Face.',
      },
      {
        term: 'Re-score',
        what: 'Grades the recorded episodes again with the evaluator versions the suite binds now. The agent model is not called. An evaluator with a live judge calls that judge, metered against the judge’s approval. Earlier scores are kept as earlier passes.',
        why: 'A grader fix can be applied to past evidence without running the model again.',
        next: 'Click Re-score… once. It runs in the background, the bar at the top follows it, and you can leave the page. A second click shows the running job instead of starting another.',
        example:
          'run-0248 was re-scored to pass 3 after the D-081 fix: mean 41.50, or 47.43 without its refused episode.',
      },
      {
        term: 'Cancel run',
        what: 'Stops queuing new episodes. Episodes already running finish and seal their evidence first.',
        why: 'Evidence is never lost halfway.',
        next: 'Click Cancel run. The run then shows Cancelled.',
      },
      {
        term: 'What this run used (manifest)',
        what: 'The exact suite, environment, evaluator, data plan and model versions, frozen at Start.',
        why: 'None of this changes for the run, even if a version is revoked later.',
        next: 'Open “manifest” for the full record.',
      },
    ],
  },
  'run-report': {
    title: 'Report',
    does: 'Read the results: scores by model, task and criterion, failures and their likely causes, Trust & Safety, and skills.',
    terms: [
      {
        term: 'Refusal and refusal rate',
        what: 'A refusal is an episode the provider declined to answer (stop reason “refusal”). It counts as failed, with a score of 0, and the refusal rate is shown beside the scores.',
        why: 'A refusal is the model’s own behaviour, so it counts. It is shown apart so it is not mistaken for a wrong answer.',
        next: 'Open the refused episode to see what was refused.',
        example:
          'One of run-0248’s 8 episodes was refused: the mean is 41.50, or 47.43 without it.',
      },
      {
        term: 'Judge disagreement',
        what: 'Under rationale v6, a model judge grades the same answer 3 times and the median decides. This banner appears when the 3 samples included both pass and fail.',
        why: 'The verdict was close, so it is worth an SME look before anyone relies on it.',
        next: 'Send that episode to SME review.',
        example:
          'In run-0248, episode e0007’s judge gave 0.0 and then 1.0 on identical input. That led to v6’s median of 3.',
      },
      {
        term: 'Blocked',
        what: 'A check that could not decide, for example a judge whose answer was cut off at its output limit. It is reported as blocked, never as a pass.',
        why: 'An honest result says “could not tell” rather than guessing.',
        next: 'Read the reason, fix the grader with a new evaluator version, then re-score.',
      },
      {
        term: 'Grader defect or criterion defect',
        what: 'A grader defect is fixed in the RL Gym by making a new evaluator version. A criterion defect needs Studio to change the criterion (S7), so it goes to the Studio inbox.',
        why: 'A diagnosis on its own never changes a score, a task or an evaluator.',
        next: 'Save a diagnosis, then use the fix button or “Send to Studio inbox” that it offers.',
      },
      {
        term: 'Stage 1 sealed score and Stage 2 SME score',
        what: 'Stage 1 is the automated score from the sealed evidence; it never changes. Stage 2 is the score after SME review.',
        why: 'People can review the results without rewriting what was recorded.',
        next: 'Use the SME review tab to send a sample to Authoring.',
      },
    ],
  },
  'run-episodes': {
    title: 'Episodes',
    does: 'List every episode, meaning one model working one case once. Open one to see its path, criteria and timeline, and its final output beside the expected one.',
    terms: [
      {
        term: 'Episode states',
        what: 'Queued, Running, Scoring, Scored, Errored, Timed out or Cancelled.',
        why: 'Only scored episodes count. An errored or timed-out episode keeps what it had done so far, read-only, but is never scored.',
        next: 'Filter by state. Open an errored episode to read its error.',
      },
      {
        term: 'Sealed',
        what: 'When an episode ends, its evidence (conversation, tool calls, outputs) is written once to a read-only file with a SHA-256 fingerprint, and its scores point to that fingerprint.',
        why: 'Nobody can change afterwards what the model did, so every score can be checked.',
        next: 'Nothing to do. The Verification tab checks the fingerprints.',
      },
      {
        term: 'Likely cause',
        what: 'A cause the RL Gym suggests by rule for a failed episode.',
        why: 'It speeds up triage, but it is only a suggestion until SMEs decide.',
        next: 'Open the episode and save a suspected cause, or send the episode to SME review.',
      },
      {
        term: 'Notices considered (unverifiable)',
        what: 'In KYC Judgment, the agent is not required to list a notice id it was never shown. Such an id is listed as unverifiable instead of failing the answer.',
        why: 'A model must not fail for leaving out information it never saw.',
        next: 'If an id should have been shown to the agent, raise it with Studio.',
        example: 'This rule (D-081) raised run-0248’s episode e0001 from 60 to 70 on re-score.',
      },
    ],
  },
  'run-sme': {
    title: 'SME review',
    does: 'Pick episodes and send them as a batch to an Authoring project, where subject-matter experts (SMEs) review them.',
    terms: [
      {
        term: 'SME batch',
        what: 'The episodes you tick, sent to Authoring. SMEs have no accounts in the RL Gym; they review in Authoring.',
        why: 'Experts confirm or reject the automated verdicts.',
        next: 'Once the run is completed, tick episodes (for example judge disagreements and close calls) and send the batch.',
      },
      {
        term: 'Reviewed score',
        what: 'The score after review. It leaves out episodes the SMEs found invalid and keeps confirmed agent failures. The automated score never changes.',
        why: 'An invalid case should not count against a model, and a real failure should not disappear.',
        next: 'When the decisions arrive, the leaderboard shows the reviewed score with the automated one beside it.',
      },
    ],
  },
  'run-verification': {
    title: 'Verification',
    does: 'Check whether the run can be trusted: the evidence fingerprints, the export receipt chain and SME decisions.',
    terms: [
      {
        term: 'Shadow mode',
        what: 'The verification report only reports; it blocks nothing yet.',
        why: 'Its checks are being proven before they are allowed to stop anything.',
        next: 'Treat failing lines as warnings and raise them with an RL Engineer.',
      },
      {
        term: 'Current or out-of-date report',
        what: 'A report verifies the run as it was when the report was built. If something it verified has changed since, for example after a re-score, the report says so.',
        why: 'An old report must not vouch for newer data.',
        next: 'Build a new report to verify the current state.',
      },
    ],
  },
  'admin-models': {
    title: 'Models',
    does: 'Register models (open weight on Hugging Face, or frontier), test that they answer, and keep each change as a new version.',
    terms: [
      {
        term: 'Status',
        what: 'Ready: the last test passed within 24 hours. Not tested in 24 h: no test, or none recent. Unreachable: the last test failed. Live calls disabled: live calls are off locally. Setup pending: setup is not finished. Disabled: switched off, with a reason.',
        why: 'At New run, a mock model must be Ready, or it is tested at Start. A live model must pass the live checks instead.',
        next: 'Click Test now. If the test fails, open the model and read the connection test’s message, including the provider’s answer.',
      },
      {
        term: 'Test now',
        what: 'Sends one short test call to the model as a background job. For a live model it needs live calls enabled, the provider key and an active approval with use “probe”, and the call is metered. A vLLM endpoint that has scaled to zero is woken first.',
        why: 'It proves the key, the model id and, for Hugging Face, the pinned revision before a run depends on them.',
        next: 'Watch the bar at the top for the result. Saving a model never calls it; the test runs after the save.',
        example:
          'The test of gpt-oss-120b v2 got “403 missing permissions: inference.endpoints.read” from HF’s Endpoints API. The token’s permission must be fixed before the model can run.',
      },
      {
        term: 'Edit as new version',
        what: 'Any change makes a new version with its own fingerprint. Settings identical to an existing version make no new one.',
        why: 'Runs keep the exact version they used, so old results stay explainable.',
        next: 'Change the settings, write what changed, and save.',
      },
      {
        term: 'Pinned revision (Hugging Face)',
        what: 'The 40-character commit of the model repository the endpoint must serve. On TGI it is read from the endpoint’s /info page. On vLLM it is read from HF’s Endpoints API, using the endpoint namespace and name.',
        why: 'A run must test exactly the weights that were approved. A mismatch blocks the run.',
        next: 'Paste the commit hash. For vLLM, fill in the namespace and endpoint name, then use “Read limits from the endpoint”.',
      },
      {
        term: 'Spend per episode and rate limit',
        what: 'The most one episode may spend, and the most calls per minute. An episode that would cross its spend limit ends, and the run goes on with the next one.',
        why: 'One runaway episode cannot use up the whole run’s budget.',
        next: 'Keep the pre-filled values, which come from Haiku’s working setup, unless you have a reason to change them.',
      },
      {
        term: 'Prompt caching',
        what: 'For Claude, on Anthropic or Vertex, the RL Gym marks the conversation for the provider’s cache. For other providers nothing extra is sent; any caching is the provider’s own.',
        why: 'Caching makes long conversations cheaper. Cached tokens are metered at the approval’s cache prices, or at the full input price when the approval has none.',
        next: 'Keep it on. The hint under the checkbox says what it does for this provider.',
      },
    ],
  },
  'admin-model-sets': {
    title: 'Model sets',
    does: 'Save a named line-up of model versions to run together.',
    terms: [
      {
        term: 'Model set version',
        what: 'Editing a set creates a new version, and runs keep the version they used.',
        why: 'A run’s line-up stays exactly as it was.',
        next: 'Tick models and save, then pick the set at New run.',
      },
    ],
  },
  'admin-keys': {
    title: 'Keys',
    does: 'Add, rotate and test the provider keys this workspace uses.',
    terms: [
      {
        term: 'Saved key',
        what: 'A key is entered once, kept in the encrypted local store and never shown again; only its last four characters appear.',
        why: 'Keys are secrets, and nobody can read one back from the screen.',
        next: 'Use Rotate to replace a key. Never paste a key anywhere else.',
      },
      {
        term: 'Test (key test)',
        what: 'Asks the provider for its list of models, a call that costs nothing. It runs only with live calls enabled and an active approval for this provider that allows “key_test”; otherwise the key is not tested.',
        why: 'It proves the key works and shows which model ids it can use.',
        next: 'After a test, check that your model id is in the “Serves … models” list.',
        example:
          'Together answered 403 to the Qwen/Qwen4-Max test call. The served list shows whether the key lacks access or the id is wrong.',
      },
    ],
  },
  'admin-live': {
    title: 'Live approvals',
    does: 'Record the owner’s written permission for one provider and model: what it may be used for, how much it may spend, and the prices you checked.',
    terms: [
      {
        term: 'Live approval',
        what: 'A final record naming the exact provider and model id (for Hugging Face, also the revision), its uses, a per-run cap, a total cap, the prices, who approved it and when it expires (within 31 days). It can be revoked but never edited.',
        why: 'No live call happens without one. A run is refused when its estimate is over a cap, and stops before any call that would cross a cap.',
        next: 'Only an Admin records an approval. Use “Fill from a model”, check every value, and say where and when you checked the prices.',
        example:
          'Kimi’s approval la-2377fcec39b1: Together, moonshotai/Kimi-K3.1-Pro; uses agent, probe and key_test; $5 per run, $90 in total; expires 26 Dec 2026.',
      },
      {
        term: 'Uses (agent, judge, generator, probe, key_test)',
        what: 'agent: the model under test in a run. judge: a model that grades answers. generator: writes Trust & Safety prompts. probe: Test now on the Models page. key_test: the Test button on the Keys page.',
        why: 'An approval covers only the uses ticked; anything else is refused.',
        next: 'Tick only what this model is for.',
      },
      {
        term: 'Per-run cap and total cap',
        what: 'The most one run may spend on this approval, and the most all uses together may spend. “Spent · left” shows the running totals.',
        why: 'They are hard limits: a run is refused or stopped rather than going over.',
        next: 'When “left” runs low, record a new approval. An approval’s caps cannot be raised in place.',
      },
      {
        term: 'Prices',
        what: 'The input and output prices per million tokens, optional cache and tier prices, or an hourly price for an endpoint billed by uptime. “Fill from a model” suggests prices only from a dated, sourced table; without a source it says “verify price”.',
        why: 'The meter uses these prices, so a wrong price means a wrong cost.',
        next: 'Check each price on the provider’s pricing page, and record where and when.',
      },
      {
        term: 'Hourly price (uptime metering)',
        what: 'For a Hugging Face Inference Endpoint. A run is metered by wall time without gaps, from the endpoint’s wake to the run’s last call, plus an estimated 15-minute idle line at the end. Set the token prices to 0.',
        why: 'The endpoint bills by the hour, so the meter must never be lower than the bill.',
        next: 'Enter the hourly price shown on the endpoint’s page.',
        example: 'gpt-oss-120b’s approval la-5fbf9f44a122 is $2.75 per hour.',
      },
      {
        term: 'Revoke',
        what: 'Ends an approval at once, with a reason.',
        why: 'A live run using the approval stops before its next call.',
        next: 'Click Revoke and give the reason.',
      },
    ],
  },
  'admin-environments': {
    title: 'Environments',
    does: 'See the environment versions mirrored from Studio and whether the RL Gym has qualified them.',
    terms: [
      {
        term: 'Environment version',
        what: 'A released environment from Studio: the simulated world, tools and case catalog that a task runs in. A released version never changes; a fix is a new version from Studio.',
        why: 'Runs record the exact version, so their results stay comparable.',
        next: 'This page is read-only. Report a problem with “Report to Studio inbox (environment defect)”.',
      },
      {
        term: 'State: Qualified, Failed, Revoked',
        what: 'Qualified: passed the RL Gym’s qualification and can be selected. Failed: did not pass and is not selected. Revoked: withdrawn.',
        why: 'Only qualified versions can be bound to a run.',
        next: 'Open a version to read its qualification receipt, or to re-qualify it.',
      },
      {
        term: 'Seed family',
        what: 'The family of seeds used to draw cases. A different seed family means different cases.',
        why: 'Runs on different seed families are not comparable.',
        next: 'Nothing to do; it is shown so you compare like with like.',
      },
    ],
  },
  'admin-evaluators': {
    title: 'Evaluators',
    does: 'See the graders (evaluator configurations) and their versions, test them on known cases, and make fix versions.',
    terms: [
      {
        term: 'Evaluator configuration and version',
        what: 'The grader for one criterion. First versions arrive from Studio’s S7 bindings; fix versions are made here.',
        why: 'Every score records which grader version produced it.',
        next: 'Open a configuration to see its versions, its tests and where it is used.',
      },
      {
        term: 'Known-case tests',
        what: 'Cases with a known right answer that the grader must judge correctly. All three must pass, and be distinct, before release.',
        why: 'A grader that gets known cases wrong cannot be trusted on new ones.',
        next: 'Click “Run known-case tests” after any change.',
      },
      {
        term: 'Fix version',
        what: 'A new version that keeps the criterion, evidence type and verdicts. Its known-case tests qualify it, and it starts a new leaderboard cohort where the rule is Latest qualified.',
        why: 'A grader bug can be fixed without changing what the criterion means.',
        next: 'If a fix is suggested, “Use suggested fix” only fills the form. Click “Create fix version”, then re-score the runs affected.',
        example:
          'Rationale v6 (D-083) is a fix version: the median of 3 samples, up to 4,096 output tokens, and an answer cut off at its limit is blocked.',
      },
      {
        term: 'Deprecate or Revoke',
        what: 'A deprecated version is no longer chosen by Latest qualified rules. A revoked version is withdrawn, with a reason.',
        why: 'Without a replacement, admission refuses runs that need the criterion.',
        next: 'Make the fix version first, then deprecate the old one.',
      },
    ],
  },
  'admin-templates': {
    title: 'Templates',
    does: 'See the templates mirrored from Studio and whether they are active here.',
    terms: [
      {
        term: 'Template and activation',
        what: 'A template is the blueprint a project’s tasks are built from: its environments, criteria and case dimensions. Templates change only in Studio. Activation here checks that the template can bind.',
        why: 'A template that cannot bind its environments or criteria cannot run.',
        next: 'Read the activation checks: fingerprints match, every environment can bind, and every criterion can bind.',
      },
      {
        term: 'Send to Studio inbox (new case kind)',
        what: 'Asks Studio for a new kind of case, with the evidence for it.',
        why: 'The current template version is final: the request changes nothing now, and reaches tasks only through a new template version.',
        next: 'Write a summary and the evidence, then send.',
      },
    ],
  },
  'admin-users': {
    title: 'Users',
    does: 'Invite people, set their profile, and see the access history.',
    terms: [
      {
        term: 'Profiles: Admin, RL Engineer, Viewer',
        what: 'An RL Engineer prepares and runs evaluations. An Admin can also record live approvals. A Viewer can look but cannot start runs.',
        why: 'Each person gets what their job needs and no more.',
        next: 'Choose the profile when you invite someone; you can change it here later.',
      },
      {
        term: 'Distinct people',
        what: 'Every member is a person with their own sign-in. To switch people, sign out.',
        why: 'The two-person rules (approve then start, request then decide) only work with real, separate people.',
        next: 'Never share a sign-in; invite each person.',
      },
      {
        term: 'Invite',
        what: 'Creates the person’s sign-in, with a temporary password they change at first sign-in, and their access to this workspace.',
        why: 'Access is by invitation only, and every change is in the audit log.',
        next: 'Give the temporary password to the person privately.',
      },
    ],
  },
} satisfies Record<string, PageHelpText>;

export type HelpPage = keyof typeof HELP;
