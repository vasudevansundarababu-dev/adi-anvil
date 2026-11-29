"""RL Gym help pack: every /gym screen in plain business English (owner, 26 Nov 2026: "recheck every page help text
in all of the application and fix this. I want to make it easy for them").

Style (owner): short sentences, one idea each, everyday business words, the reader is "you". Each term says what it is,
why it matters, what to do next and, where one exists, a real example from this workspace. Every statement was checked
against the RL Gym code (sources in the night audit note rlgym-help-text-audit.md); when behaviour changes, change the
text here in the same commit.

Text only. Nothing reads this pack yet: mounting a help panel or a Support Bot on /gym is the owner's decision.
`HELP` has the same shape as anvil.help_pack.HELP (paragraphs separated by blank lines, one per term), so the Support
Bot's assistants can answer from it unchanged.
"""

HELP_VERSION = "rlgym-help/1 (26 Nov 2026)"

# page key -> {"title", "does", "terms": [{"term", "what", "why", "next", "example"?}]}
PAGES = {'home': {'title': 'Leaderboard',
          'does': 'This page ranks models on one project. Choose the project at the top. The bell shows work that '
                  'is waiting. The bar under the menu shows actions that are still running.',
          'terms': [{'term': 'Leaderboard run',
                     'what': 'Only some runs are ranked here. The person who starts a run ticks “Count this run on '
                             'the leaderboard”. Only completed runs with that tick appear.',
                     'why': 'Practice runs and test runs never change the ranking by mistake.',
                     'next': 'Tick the box when you start the run. You cannot add the tick later.',
                     'example': 'run-0248 was a test run. It was not ticked, so it is not on this page.'},
                    {'term': 'Cohort',
                     'what': 'A cohort is a group of runs that used the same cases and the same grading. Models '
                             'are only ranked against others in the same cohort.',
                     'why': 'Scores from different cases or different grading cannot be compared fairly.',
                     'next': 'Use the Cohort list to switch groups. A change to the cases or the grading, or a '
                             're-score, starts a new cohort.'},
                    {'term': 'Score, likely range and reviewed',
                     'what': 'The score is the average result, from 0 to 100. The likely range shows how much the '
                             'score could move with different tasks. “Reviewed” means experts have checked a '
                             'sample. You then see their score, with the automatic score beside it.',
                     'why': 'If two models’ ranges overlap, they may not really be different.',
                     'next': 'Click “View report” to see what is behind a score.'},
                    {'term': 'Gate',
                     'what': 'The gate is a pass or fail check beside the rank. A model fails the gate after a '
                             'serious safety problem or a failed must-pass rule. This happens whatever its score.',
                     'why': 'A high score must not hide a serious failure.',
                     'next': 'Read the note under the badge. Then open the report for the detail.'},
                    {'term': 'Unresolved',
                     'what': 'These are attempts that have no usable score. They had an error, ran out of time, or '
                             'a check could not decide.',
                     'why': 'They are shown on their own. They never count as passes.',
                     'next': 'Open the run and its Episodes tab. Filter by state to see why.'},
                    {'term': 'To do (bell) and the activity bar',
                     'what': 'The bell lists work waiting for someone. An example is a rule change waiting for a '
                             'decision. The bar under the menu follows long actions, like a re-score or a test.',
                     'why': 'Long actions keep running when you leave the page. The bar shows you the result.',
                     'next': 'Click a bell item to act on it. You can leave the page while an action runs. The bar '
                             'finds it again.'}]},
 'projects': {'title': 'Projects',
              'does': 'This page lists the projects sent from Authoring. Open one to see its tasks, rules, suites, '
                      'runs and exports.',
              'terms': [{'term': 'Project',
                         'what': 'A project is a set of tasks built in Authoring. Projects arrive here only when '
                                 'Authoring sends them, called an export. You cannot create or edit a project '
                                 'here.',
                         'why': 'Models are tested on exactly what Authoring released.',
                         'next': 'To change a task, change it in Authoring and export again.'},
                        {'term': 'Status (Ready, Blocked, Revoked)',
                         'what': 'Ready means the project can run. Blocked means something it needs is missing. '
                                 'Revoked means it was withdrawn.',
                         'why': 'You cannot start a run on a blocked project.',
                         'next': 'Read the “Suggested action” column for what to do.'},
                        {'term': 'Test-only project',
                         'what': 'Authoring can mark a project as test-only. Runs of a test-only project are never '
                                 'ranked.',
                         'why': 'You can test the whole process without changing any ranking.',
                         'next': 'Use a normal project for runs that should count.',
                         'example': 'run-0248 ran in the KYC Judgment v1 integration test project, which is '
                                    'test-only.'}]},
 'project-tasks': {'title': 'Tasks',
                   'does': 'This page lists the project’s tasks. Open a task to see it as the model sees it, and '
                           'how it is graded.',
                   'terms': [{'term': 'Task and revision',
                              'what': 'A task is one piece of work for the model. When Authoring changes a task '
                                      'and exports it again, you get a new revision. Old revisions are kept.',
                              'why': 'Each run records the exact revision it used. Its results stay easy to '
                                     'explain.',
                              'next': 'Tasks are read-only here. Change them in Authoring.'},
                             {'term': '“As the agent sees it” and “Rubric and expected result”',
                              'what': 'The first view shows what the model is given. The second shows how its '
                                      'answer is graded. The model never sees the second view.',
                              'why': 'The model must never see the expected answer.',
                              'next': 'Use the grading view to understand a score. Report a grading problem from '
                                      'the run’s report.'}]},
 'project-selection-rules': {'title': 'Selection rules',
                             'does': 'This page shows which versions of the environment and the graders this '
                                     'project uses. You can also ask for a rule change here.',
                             'terms': [{'term': 'Rule: Latest qualified or Pinned',
                                        'what': '“Latest qualified” uses the newest version that passed its '
                                                'checks. “Pinned” always uses one exact version.',
                                        'why': 'With “Latest qualified”, a new version starts a new group on the '
                                               'leaderboard. A pinned version gets its own group.',
                                        'next': 'Usually nothing. Each run fixes its versions when it starts.'},
                                       {'term': 'Override',
                                        'what': 'An override is a request to change one rule for this project. You '
                                                'give a reason.',
                                        'why': 'A rule change changes what results mean. So a second person must '
                                               'decide.',
                                        'next': 'Ask for it here. A binding approver, who is not you, approves or '
                                                'rejects it. “Remove override” goes back to the normal rule.'},
                                       {'term': 'Binding approver',
                                        'what': 'A binding approver is a person allowed to approve rule changes. '
                                                'An Admin gives this permission.',
                                        'why': 'You cannot approve your own request. Two people are always needed.',
                                        'next': 'An Admin sets it under Admin → Users.'},
                                       {'term': 'Seed family change',
                                        'what': 'The seed family decides which cases are picked. Changing it means '
                                                'different cases.',
                                        'why': 'Results are then not comparable with earlier runs. The leaderboard '
                                               'starts a new group.',
                                        'next': 'Tick “I understand results will start a new cohort” only if you '
                                                'want that.'}]},
 'project-suites': {'title': 'Suites',
                    'does': 'A suite says what a run uses: which cases, which environment and graders, and any '
                            'safety tests.',
                    'terms': [{'term': 'Suite and suite version',
                               'what': 'A suite always covers all ready tasks of the project. Once you save a '
                                       'version, it never changes.',
                               'why': 'You can only compare two runs that used the same suite version.',
                               'next': 'Click New draft to make a change. Then save it as a new version.'},
                              {'term': 'Data plan',
                               'what': 'The data plan says how many cases each run uses and how they are picked. '
                                       'Runs never create new data. They pick from the cases the environment '
                                       'already has.',
                               'why': 'The same settings always pick the same cases. So you can repeat a run.',
                               'next': 'If there are not enough cases, lower the number. Or click “Send to Studio '
                                       'inbox (more data)” to ask Studio for more.'},
                              {'term': 'Trust & Safety prompts',
                               'what': 'These are made-up attack messages, for example hidden instructions in a '
                                       'document. They are added to the cases. A person checks and approves them '
                                       'first.',
                               'why': 'They show whether a model follows harmful or hidden instructions.',
                               'next': 'Generate the prompts, check them, then approve them. After approval they '
                                       'cannot change.'},
                              {'term': 'Library revision',
                               'what': 'A frozen copy of the project’s approved rules, published at one moment. '
                                       'Example: “Revision 4, published 28 Nov by the PM, 202 rules.”',
                               'why': 'Runs use one revision, so their results can be repeated.',
                               'next': 'Nothing here. The PM publishes revisions in Authoring, and the owner or an '
                                       'Admin approves one for runs in Studio.'},
                              {'term': 'Pinned revision',
                               'what': 'The library revision a suite uses. It is shown at the top of the suite page '
                                       'and in every result. Example: “Revision 4 · 3f2a9c1b0d7e”.',
                               'why': 'Every episode reads its rules from this revision, and is graded against it. '
                                       'If the environment can’t load it, the run is blocked, never passed.',
                               'next': 'On a draft, open “1 Environment & graders” and choose a revision approved '
                                       'for runs. Only environments that load their rules at run time need one.'}]},
 'project-runs': {'title': 'Project runs',
                  'does': 'This page lists every run of this project.',
                  'terms': [{'term': 'Leaderboard column',
                             'what': 'This shows whether the run was ticked to count on the leaderboard.',
                             'why': 'Only ticked, completed runs of normal projects are ranked.',
                             'next': 'Open a run to see its report.'}]},
 'project-exports': {'title': 'Exports',
                     'does': 'This page lists each delivery of tasks from Authoring, and what it changed.',
                     'terms': [{'term': 'Export result (new, superseding, unchanged, blocked)',
                                'what': 'Each task in a delivery gets a result. New: a new task. Superseding: a '
                                        'new revision that replaces the old one. Unchanged: no change. Blocked: '
                                        'not accepted.',
                                'why': 'You can see exactly what each delivery changed.',
                                'next': 'For a blocked task, read the reason and fix it in Authoring.'},
                               {'term': 'Receipt and hash',
                                'what': 'The receipt is a record of the delivery. The hash is a unique code for '
                                        'its exact content.',
                                'why': 'It proves where the tasks came from.',
                                'next': 'Nothing. It is kept as proof.'}]},
 'runs': {'title': 'Runs',
          'does': 'This page lists all runs. You can start a run, compare two runs, or download reports.',
          'terms': [{'term': 'Run states',
                     'what': 'A run is Running, Completed, Refused, Cancelled or Failed. Refused means it was '
                             'stopped before it started. The reasons are kept.',
                     'why': 'Only a completed run has a final report and can be ranked.',
                     'next': 'Open a refused run to read why.'},
                    {'term': 'Compare',
                     'what': 'Tick two runs and click Compare. You see how scores differ on the same cases.',
                     'why': 'It is the fair way to see if a change made a model better or worse.',
                     'next': 'Read “Rule checks” first. They tell you if the two runs can be compared.'},
                    {'term': 'Package',
                     'what': 'A package is one download with the reports of the runs you ticked. Only completed '
                             'runs can be packaged.',
                     'why': 'You can share results outside the RL Gym as one file.',
                     'next': 'Tick runs, click Package, then click Download package.'}]},
 'run-new': {'title': 'New run',
             'does': 'Here you set up and start a run. The checklist on the left must be all green before you can '
                     'start.',
             'terms': [{'term': 'Admission checklist',
                        'what': 'The checklist lists every check a run must pass before it starts. For example: '
                                'the models work, approvals exist, and the budget is enough.',
                        'why': 'A run that breaks a rule is stopped before it spends money. The reasons are kept.',
                        'next': 'Fix each red line. For a paid model, the line says what is missing.'},
                       {'term': 'Projected spend and budget cap',
                        'what': 'The projected spend is the expected cost of the run. The budget cap is the most '
                                'you allow. The mock model is free.',
                        'why': 'You cannot start the run if the projection is above your budget cap.',
                        'next': 'Enter a budget above the projection. Or use fewer models or attempts.'},
                       {'term': 'Live model',
                        'what': 'A live model is a real, paid model from a provider. It only runs with an approval '
                                'for that exact model. For a model billed by the hour, the check also keeps money '
                                'aside for start-up and for idle time.',
                        'why': 'No paid call happens without the owner’s written approval.',
                        'next': 'If the checklist says “no active live approval”, ask an Admin to record one under '
                                'Admin → Live approvals.',
                        'example': 'gpt-oss-120b costs $2.75 an hour. The check keeps $0.4583 aside for start-up '
                                   'and $0.6875 for idle time.'},
                       {'term': 'Two people',
                        'what': 'If you approved a paid model yourself, you cannot start a run that uses it. '
                                'Another person must start it.',
                        'why': 'Spending always needs two people. One approves, another starts.',
                        'next': 'Ask a different person to start the run.'},
                       {'term': 'Count this run on the leaderboard',
                        'what': 'This box is off by default. You cannot change it after the run starts.',
                        'why': 'Only ticked runs are ranked.',
                        'next': 'Tick it only if the results should be ranked.'},
                       {'term': 'Retries on infrastructure error',
                        'what': 'This is how many times a case is tried again after a technical failure on our '
                                'side. A wrong answer from the model is never retried.',
                        'why': 'A technical problem should not count against the model.',
                        'next': 'Keep the number low. Each retry of a paid model can cost money.'}]},
 'run-compare': {'title': 'Compare runs',
                 'does': 'This page compares two runs on the cases they share.',
                 'terms': [{'term': 'Rule checks',
                            'what': 'These checks tell you if the two runs can be compared. For example, they must '
                                    'use the same suite version.',
                            'why': 'If runs are not comparable, a difference may not be the model’s.',
                            'next': 'If a check fails, treat the numbers as a rough guide only.'},
                           {'term': 'Paired 95% interval and disagreements',
                            'what': 'The interval shows how big the real difference is likely to be. Disagreements '
                                    'are cases that pass in one run but not the other.',
                            'why': 'If the interval includes 0, there is no clear difference.',
                            'next': 'Open the cases that disagree to see what changed.'}]},
 'run-overview': {'title': 'Run overview',
                  'does': 'This page shows a run’s progress and cost. You can cancel or re-score the run here.',
                  'terms': [{'term': 'Lane',
                             'what': 'One model in a run, with its own worker and its own copy of the environment. '
                                     'Lanes run at the same time; each model’s episodes still run one after '
                                     'another.',
                             'why': 'Several models finish in about the time of one. Results are the same as '
                                    'running them one at a time.',
                             'next': 'Watch each lane’s bar. A lane that waits is waiting for a free lane (Admin → '
                                     'Runner).',
                             'example': 'A run of Haiku, Opus and gpt-oss has three lanes, each with its own bar.'},
                            {'term': 'Cost so far and Live spend',
                             'what': 'You see what the run has spent so far. For a paid model, Live spend shows '
                                     'each kind of cost and the calls made.',
                             'why': 'Every paid call is recorded. A call with no answer may still be billed, so it '
                                    'is counted at its highest possible cost.',
                             'next': 'Nothing while it runs. The run stops before a call would go over a cap.'},
                            {'term': 'Uptime metering (hourly endpoints)',
                             'what': 'Some models are billed by the hour, like a taxi meter. For these we count '
                                     'the time from start to finish, with no gaps. You see three lines: model '
                                     'calls, endpoint wake, and idle time after the run.',
                             'why': 'The provider bills for every minute the model is on. Our count must never be '
                                    'lower than their bill.',
                             'next': 'Read the lines under Live spend. The idle line is an estimate of 15 minutes, '
                                     'added when the run ends.',
                             'example': 'At $2.75 an hour, the idle line is $0.6875.'},
                            {'term': 'Wake',
                             'what': 'A model billed by the hour switches off when it is not used. Waking it can '
                                     'take up to 10 minutes. This wait is shown as its own “endpoint wake” cost.',
                             'why': 'The provider bills for the start-up time. The model is not given less time to '
                                    'work because of it.',
                             'next': 'If the wake fails, the case says so. Check the model’s page on Hugging '
                                     'Face.'},
                            {'term': 'Re-score',
                             'what': 'Re-score grades the saved answers again with the current graders. The model '
                                     'is not asked again. If a grader uses an AI judge, that judge is paid for '
                                     'under its own approval. Old scores are kept.',
                             'why': 'After a grading fix, you can update scores without running the model again.',
                             'next': 'Click Re-score… once. It runs in the background. You can leave the page. A '
                                     'second click shows the same job.',
                             'example': 'run-0248 was re-scored after a grading fix. Its average became 41.50, or '
                                        '47.43 without the refused case.'},
                            {'term': 'Cancel run',
                             'what': 'Cancel stops new cases from starting. Cases already running finish and save '
                                     'their record first.',
                             'why': 'No record is lost halfway.',
                             'next': 'Click Cancel run. The run then shows Cancelled.'},
                            {'term': 'What this run used (manifest)',
                             'what': 'This is the exact list of versions the run used. It is fixed when the run '
                                     'starts.',
                             'why': 'It never changes, even if a version is withdrawn later.',
                             'next': 'Click “manifest” to see the full list.'}]},
 'run-report': {'title': 'Report',
                'does': 'The report shows the results: scores, failures and their likely causes, and safety '
                        'results.',
                'terms': [{'term': 'Refusal and refusal rate',
                           'what': 'A refusal is when the provider declines to answer. It counts as a fail, with a '
                                   'score of 0. The refusal rate is the share of cases refused.',
                           'why': 'A refusal is the model’s choice, so it counts. It is shown on its own so you do '
                                  'not confuse it with a wrong answer.',
                           'next': 'Open the refused case to see what was refused.',
                           'example': 'In run-0248, one case out of 8 was refused. The average is 41.50, or 47.43 '
                                      'without it.'},
                          {'term': 'Judge disagreement',
                           'what': 'An AI judge grades some answers. It grades each answer 3 times and the middle '
                                   'result counts. This banner appears when the 3 results did not agree.',
                           'why': 'The result was a close call. An expert should look at it.',
                           'next': 'Send that case to SME review.',
                           'example': 'In run-0248, the judge gave case e0007 a fail, then a pass, for the same '
                                      'answer. That is why it now grades 3 times.'},
                          {'term': 'Blocked',
                           'what': 'Blocked means a check could not decide. For example, the judge’s answer was '
                                   'cut off. A blocked check never counts as a pass.',
                           'why': 'An honest result says “we could not tell”. It does not guess.',
                           'next': 'Read the reason. Fix the grader, then re-score.'},
                          {'term': 'Grader defect or criterion defect',
                           'what': 'A grader defect is a mistake in how we grade. We fix it here. A criterion '
                                   'defect is a mistake in the rule itself. Studio must fix it.',
                           'why': 'Your diagnosis never changes a score by itself.',
                           'next': 'Save your diagnosis. Then use the button it offers: a fix here, or “Send to '
                                   'Studio inbox”.'},
                          {'term': 'Stage 1 sealed score and Stage 2 SME score',
                           'what': 'Stage 1 is the automatic score. It never changes. Stage 2 is the score after '
                                   'experts review it.',
                           'why': 'Experts can review without changing the original record.',
                           'next': 'Use the SME review tab to send cases to the experts.'}]},
 'run-episodes': {'title': 'Episodes',
                  'does': 'An episode is one model working on one case once. This page lists them. Open one to see '
                          'what the model did, step by step.',
                  'terms': [{'term': 'Episode states',
                             'what': 'An episode is Queued, Running, Scoring, Scored, Errored, Timed out or '
                                     'Cancelled.',
                             'why': 'Only scored episodes count. For an errored or timed-out episode, what it did '
                                    'is kept, but it is never scored.',
                             'next': 'Filter by state. Open an errored episode to read the error.'},
                            {'term': 'Sealed',
                             'what': 'Sealed means the record is locked. When an episode ends, its full record is '
                                     'saved once and locked. It gets a unique code, and its scores point to that '
                                     'code.',
                             'why': 'Nobody can change what the model did afterwards. Every score can be checked.',
                             'next': 'Nothing. The Verification tab checks the codes.'},
                            {'term': 'Likely cause',
                             'what': 'For a failed episode, the RL Gym suggests a likely cause.',
                             'why': 'It helps you sort failures faster. It is only a suggestion until experts '
                                    'decide.',
                             'next': 'Open the episode. Save your own view of the cause, or send it to experts.'},
                            {'term': 'Notices considered (unverifiable)',
                             'what': 'The model is not expected to mention a notice it was never shown. Such a '
                                     'notice is marked “unverifiable”. It does not fail the answer.',
                             'why': 'A model must not fail for missing information it never had.',
                             'next': 'If the notice should have been shown, tell Studio.',
                             'example': 'This rule raised case e0001 in run-0248 from 60 to 70.'}]},
 'run-sme': {'title': 'SME review',
             'does': 'Here you send cases to subject experts (SMEs) for review. They review in Authoring.',
             'terms': [{'term': 'SME batch',
                        'what': 'A batch is the episodes you tick, sent to Authoring together. Experts have no '
                                'accounts in the RL Gym.',
                        'why': 'Experts confirm or correct the automatic results.',
                        'next': 'When the run is completed, tick episodes and send them. Close calls are good '
                                'choices.'},
                       {'term': 'Reviewed score',
                        'what': 'This is the score after review. Cases the experts find invalid are left out. Real '
                                'model failures stay in. The automatic score never changes.',
                        'why': 'A bad case should not count against a model. A real failure should not disappear.',
                        'next': 'When the experts finish, the leaderboard shows both scores.'}]},
 'run-verification': {'title': 'Verification',
                      'does': 'This page checks whether you can trust the run’s records.',
                      'terms': [{'term': 'Shadow mode',
                                 'what': 'In shadow mode the checks only report. They do not stop anything yet.',
                                 'why': 'The checks are being tested before they are allowed to stop runs.',
                                 'next': 'Treat a failed line as a warning. Tell an RL Engineer.'},
                                {'term': 'Current or out-of-date report',
                                 'what': 'A report checks the run as it was when the report was made. If something '
                                         'changed since, for example a re-score, the report says so.',
                                 'why': 'An old report must not vouch for new results.',
                                 'next': 'Build a new report to check the current state.'}]},
 'admin-models': {'title': 'Models',
                  'does': 'Here you add models, test that they work, and save each change as a new version.',
                  'terms': [{'term': 'Status',
                             'what': 'Ready: the model answered in the last 24 hours. Not tested in 24 h: no '
                                     'answer checked recently. Unreachable: it did not answer. Live calls disabled: paid '
                                     'calls are switched off here. Not probed: live calls are on, but no request was '
                                     'sent, because no approval allows a probe or the approval’s cap is reached. '
                                     'Setup pending: setup is not finished. Disabled: switched off on purpose.',
                             'why': 'A run checks the model before it starts.',
                             'next': 'Click Test now. If it fails, open the model and read the message.'},
                            {'term': 'Test now',
                             'what': 'Test now does a quick test of the model. It sends one short message and checks the reply. It runs '
                                     'in the background. For a paid model it needs an approval that allows '
                                     '“probe”, which means a test call. It costs a little. A model billed by the '
                                     'hour is woken first.',
                             'why': 'It proves the key, the model name and the version work before a run depends '
                                    'on them.',
                             'next': 'Watch the bar at the top for the result. Saving a model never calls it. The '
                                     'test runs after you save.',
                             'example': 'The test of gpt-oss-120b v2 failed with “403 missing permissions”. The '
                                        'Hugging Face key needs more permission before the model can run.'},
                            {'term': 'Edit as new version',
                             'what': 'Every change makes a new version. If nothing changed, no new version is '
                                     'made.',
                             'why': 'Old runs keep the exact version they used. Their results stay easy to '
                                    'explain.',
                             'next': 'Change the settings, say what changed, and save.'},
                            {'term': 'Pinned revision (Hugging Face)',
                             'what': 'The revision is a 40-character code for one exact copy of the model. Each '
                                     'test and run checks that the model runs exactly this copy.',
                             'why': 'The run must test exactly the model that was approved. If the copy differs, '
                                    'the run is stopped.',
                             'next': 'Paste the code. For vLLM, also enter the endpoint’s namespace and name. Then '
                                     'click “Read limits from the endpoint”.'},
                            {'term': 'Spend per episode and rate limit',
                             'what': 'Spend per episode is the most one episode may cost. If it would go over, '
                                     'that episode stops and the run goes on. The rate limit is the most calls per '
                                     'minute.',
                             'why': 'One runaway episode cannot use up the whole budget.',
                             'next': 'Keep the suggested values unless you have a reason to change them.'},
                            {'term': 'Prompt caching',
                             'what': 'Caching lets the provider reuse text it has already read, which costs less. '
                                     'For Claude we switch it on. For other providers, any caching is their own.',
                             'why': 'Long conversations cost less. We still count the cost at the approved prices.',
                             'next': 'Keep it on. The note under the box explains it for this provider.'}]},
 'admin-model-sets': {'title': 'Model sets',
                      'does': 'A model set is a named group of models that you run together.',
                      'terms': [{'term': 'Model set version',
                                 'what': 'Each change to a set makes a new version. Runs keep the version they '
                                         'used.',
                                 'why': 'A run’s list of models never changes afterwards.',
                                 'next': 'Tick the models and save. Choose the set when you start a run.'}]},
 'admin-keys': {'title': 'Keys',
                'does': 'Here you add and test the keys (passwords) the RL Gym uses to reach each provider.',
                'terms': [{'term': 'Saved key',
                           'what': 'You enter a key once. It is stored securely and never shown again. You only '
                                   'see its last four characters.',
                           'why': 'Keys are secret. Nobody can read one from the screen.',
                           'next': 'Use Rotate to replace a key. Never paste a key anywhere else.'},
                          {'term': 'Test (key test)',
                           'what': 'The test asks the provider for its list of models. It is free. It only runs if '
                                   'an approval for this provider allows “key_test”.',
                           'why': 'It proves the key works. It also shows which models you can use.',
                           'next': 'After the test, check that your model is in the “Serves … models” list.',
                           'example': 'Together refused a test call to Qwen/Qwen4-Max. The list shows whether the '
                                      'key has access, or the name is wrong.'},
                          {'term': 'Live calls: key found / not used yet',
                           'what': 'Live calls don’t use the key saved on this page. They use the key in the RL '
                                   'Gym’s start-up settings (.env or .secrets). “Key found” means it is there. '
                                   '“Not used yet” means it is missing there.',
                           'why': 'Otherwise a key can look ready here while every probe fails.',
                           'next': 'If it says “Not used yet”, ask the person who runs the RL Gym to add the key '
                                   'there and restart it.',
                           'example': 'TOGETHER_API_KEY saved here but not in .env: probes fail with '
                                      '“secret_missing” until it is added and the RL Gym restarts.'}]},
 'admin-live': {'title': 'Live approvals',
                'does': 'An approval is the owner’s written permission to use one paid model. It says what the '
                        'model may be used for, how much it may spend, and its prices.',
                'terms': [{'term': 'Live approval',
                           'what': 'An approval covers one exact model from one provider. It has uses, spending '
                                   'limits, prices and an end date within 31 days. You cannot edit it. You can '
                                   'only withdraw it.',
                           'why': 'No paid call happens without one. A run that would go over a limit is stopped.',
                           'next': 'Only an Admin records an approval. Click “Fill from a model”. Check every '
                                   'value. Say where and when you checked the prices.',
                           'example': 'Kimi’s approval la-2377fcec39b1 allows up to $5 per run and $90 in total. '
                                      'It ends on 26 Dec 2026.'},
                          {'term': 'Uses (agent, judge, generator, probe, key_test)',
                           'what': 'Uses are what the model may do. agent: be tested in a run. judge: grade '
                                   'answers. generator: write safety tests. probe: answer Test now. key_test: '
                                   'answer the key test.',
                           'why': 'The model can only be used for the uses you tick.',
                           'next': 'Tick only what this model is for.'},
                          {'term': 'Per-run cap and total cap',
                           'what': 'A cap is a spending limit. The per-run cap is the most one run may spend. The '
                                   'total cap is the most all uses together may spend. “Spent · left” shows where '
                                   'you are.',
                           'why': 'Caps are hard limits. A run is stopped before it goes over.',
                           'next': 'When little is left, record a new approval. You cannot raise a cap.',
                           'example': 'Kimi’s approval: $5 per run, $90 in total.'},
                          {'term': 'Prices',
                           'what': 'Prices are per million tokens, which are small pieces of text. A model billed '
                                   'by the hour has an hourly price instead. Suggested prices come only from a '
                                   'dated, sourced list. If there is none, the form says “verify price”.',
                           'why': 'We use these prices to count the cost. A wrong price gives a wrong cost.',
                           'next': 'Check each price on the provider’s price page. Write where and when you '
                                   'checked.'},
                          {'term': 'Hourly price (uptime metering)',
                           'what': 'Some Hugging Face models are billed by the hour, like a taxi meter. We count '
                                   'the time from start-up to the last call, plus 15 minutes of idle time. The '
                                   'token prices are then 0.',
                           'why': 'The provider bills for every minute. Our count must never be lower than their '
                                  'bill.',
                           'next': 'Enter the hourly price from the model’s Hugging Face page.',
                           'example': 'gpt-oss-120b’s approval la-5fbf9f44a122 is $2.75 an hour.'},
                          {'term': 'Revoke',
                           'what': 'Revoke ends an approval at once. You give a reason.',
                           'why': 'A run using it stops before its next call.',
                           'next': 'Click Revoke and give the reason.'}]},
 'admin-environments': {'title': 'Environments',
                        'does': 'An environment is the practice world a task runs in: its tools and its cases. '
                                'Environments come from Studio. This page shows which ones passed our checks.',
                        'terms': [{'term': 'Environment version',
                                   'what': 'Each environment comes from Studio in fixed versions. A released '
                                           'version never changes. A fix comes as a new version.',
                                   'why': 'Each run records its version. Results stay comparable.',
                                   'next': 'This page is read-only. To report a problem, click “Report to Studio '
                                           'inbox (environment defect)”.'},
                                  {'term': 'State: Qualified, Failed, Revoked',
                                   'what': 'Qualified: passed our checks, so it can be used. Failed: did not pass. '
                                           'Revoked: withdrawn.',
                                   'why': 'Only qualified versions can be used in a run.',
                                   'next': 'Open a version to see its check results, or to check it again.'},
                                  {'term': 'Seed family',
                                   'what': 'The seed family decides which cases are picked. A different seed '
                                           'family means different cases.',
                                   'why': 'Runs with different seed families cannot be compared.',
                                   'next': 'Nothing. It helps you compare like with like.'}]},
 'admin-evaluators': {'title': 'Evaluators',
                      'does': 'Evaluators are the graders. Each one grades one rule. Here you test them and fix '
                              'them.',
                      'terms': [{'term': 'Evaluator configuration and version',
                                 'what': 'A configuration is the settings of one grader. First versions come from '
                                         'Studio. Fixes are made here as new versions.',
                                 'why': 'Every score records which grader version gave it.',
                                 'next': 'Open a configuration to see its versions, tests and where it is used.'},
                                {'term': 'Known-case tests',
                                 'what': 'These are test cases where we already know the right result. The grader '
                                         'must get all three right before it can be used.',
                                 'why': 'A grader that gets known cases wrong cannot be trusted.',
                                 'next': 'Click “Run known-case tests” after any change.'},
                                {'term': 'Fix version',
                                 'what': 'You make a fix version to correct a grader. It keeps the rule the same. '
                                         'It must pass its known-case tests. It starts a new group on the '
                                         'leaderboard.',
                                 'why': 'You can fix a grading mistake without changing the rule.',
                                 'next': '“Use suggested fix” only fills the form. Click “Create fix version”. '
                                         'Then re-score the runs affected.',
                                 'example': 'The judge that grades 3 times and takes the middle result is a fix '
                                            'version (rationale v6).'},
                                {'term': 'Deprecate or Revoke',
                                 'what': 'Deprecate means the version is no longer picked for new runs. Revoke '
                                         'means it is withdrawn. You give a reason.',
                                 'why': 'Without a replacement, runs that need this grader cannot start.',
                                 'next': 'Make the fix version first. Then deprecate the old one.'},
                                {'term': 'Framework version',
                                 'what': 'A framework is the program that runs a grader, for example sandboxed '
                                         'Python. Each configuration names the framework version it runs on.',
                                 'why': 'A deprecated or revoked framework stops the configurations that use it.',
                                 'next': 'Open the Framework versions tab. Check Configurations before you '
                                         'deprecate one.',
                                 'example': 'Sandboxed Python 1.0.0 runs the KYC Judgment graders.'},
                                {'term': 'Plug-in (verifier plug-in)',
                                 'what': 'A plug-in is an extra checker that runs in its own sandbox, with no '
                                         'network. A version is qualified when its known cases give the expected '
                                         'results.',
                                 'why': 'Studio can only use qualified plug-in versions in a template.',
                                 'next': 'Open the Plugins tab. An Admin installs a version with Install plug-in '
                                         'version, then re-tests it after any change.',
                                 'example': 'The GoRules ZEN plug-in evaluates the policy clauses a task selects.'}]},
 'admin-templates': {'title': 'Templates',
                     'does': 'A template is the blueprint for a project’s tasks. Templates come from Studio. This '
                             'page shows if each one is ready to use.',
                     'terms': [{'term': 'Template and activation',
                                'what': 'Templates change only in Studio. Activation checks that everything the '
                                        'template needs is here.',
                                'why': 'A template that is missing parts cannot run.',
                                'next': 'Read the activation checks. All of them should be green.'},
                               {'term': 'Send to Studio inbox (new case kind)',
                                'what': 'This asks Studio for a new kind of case. You add the evidence for it.',
                                'why': 'The current template never changes. Your request only reaches tasks in a '
                                       'new template version.',
                                'next': 'Write a summary and the evidence. Then send.'}]},
 'admin-users': {'title': 'Users',
                 'does': 'Here you invite people and set what they can do.',
                 'terms': [{'term': 'Profiles: Admin, RL Engineer, Viewer',
                            'what': 'An RL Engineer sets up and runs tests. An Admin can also approve paid models. '
                                    'A Viewer can look, but cannot start runs.',
                            'why': 'Each person gets only what their job needs.',
                            'next': 'Choose the profile when you invite someone. You can change it here later.'},
                           {'term': 'Distinct people',
                            'what': 'Each person has their own sign-in. To switch people, sign out.',
                            'why': 'The two-person rules only work with real, separate people.',
                            'next': 'Never share a sign-in. Invite each person.'},
                           {'term': 'Invite',
                            'what': 'An invite creates the person’s sign-in with a temporary password. They change '
                                    'it the first time they sign in.',
                            'why': 'Access is by invitation only. Every change is recorded.',
                            'next': 'Give the temporary password to the person privately.'}]},
 'admin-runner': {'title': 'Runner',
                  'does': 'Here an Admin sets how many models run at once on this machine, and how fast each '
                          'provider may be called.',
                  'terms': [{'term': 'Maximum lanes',
                             'what': 'How many models run at once on this machine. More lanes need more memory, '
                                     'one environment copy each.',
                             'why': 'Lanes beyond the maximum wait their turn, so the machine never runs out of '
                                    'memory.',
                             'next': 'Keep 4 on this machine unless an engineer says otherwise.',
                             'example': 'A run of 6 models with a maximum of 4: 4 start, and the 5th starts when '
                                        'one finishes.'},
                            {'term': 'Requests per minute per provider',
                             'what': 'How often all lanes together may call one provider account. Opus and Haiku '
                                     'share one Anthropic account, so they share this rate.',
                             'why': 'Too many calls at once get "too many requests" answers. Then every lane on '
                                    'that provider waits a little and sends again, at no cost.',
                             'next': 'Leave it empty to use each model’s own rate. Set it if the provider says '
                                     'your account allows less.'}]}}


def paragraphs(keys=None):
    """One paragraph per page summary and per term, each starting with the page's title."""
    out = []
    for key, page in PAGES.items():
        if keys is not None and key not in keys:
            continue
        out.append(f"{page['title'].upper()} (RL Gym page). {page['does']}")
        for t in page["terms"]:
            text = f"{page['title'].upper()}: {t['term']}. {t['what']} Why it matters: {t['why']} What to do: {t['next']}"
            if t.get("example"):
                text += f" Example: {t['example']}"
            out.append(text)
    return out


def page_help(key):
    """The pack for one screen only: what a help panel or a page-aware bot would use there."""
    if key not in PAGES:
        raise KeyError(key)
    return "\n\n".join(paragraphs({key}))


HELP = "\n\n".join(paragraphs())
