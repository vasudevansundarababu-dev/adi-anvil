# Product principles for ADI Studio, Authoring and the RL Gym

Approved by the owner on 12 Dec 2026. Only the owner changes this list; each change is dated.
The same list is kept in all three repositories.

**How to use it.** Check every design, change request, skill and code change against every line
below before it is shown to the owner or opened as a pull request. If something conflicts with a
principle, stop and say which one. Do not propose or build around it.

## A. The template

| # | Principle | The test |
|---|---|---|
| 1 | **The template names what a task needs; the project supplies the bank's own.** SOPs, rules, policies, regulations, queues, time zone, thresholds and people belong to the project | Does the template hold anything that differs from bank to bank? It must not |
| 2 | **The template carries no data.** No cases, no dataset fingerprint, no case list, no expected answers | Does anything in the template or its compiled form change when cases are added? It must not |
| 3 | **Only a change to the procedure's steps needs a new template version.** Not a change to screens, scoring, data, tools or bank content | Does this change alter what the agent is asked to do or what counts as correct? If not, it is not a template change |
| 4 | **Studio does not plan and does not solve cases.** The model makes its own plan for every case. Studio holds only the rules a plan is checked against | Does Studio read a case, work out its answer or produce a plan? It must not |
| 5 | **A template is released on its own.** No project, task, SME sign-off or approval step is needed. The release then waits, with no time limit, for the Authoring Admin to publish | Can a template be released before any project exists? It must be possible |

## B. Environment and data

| # | Principle | The test |
|---|---|---|
| 6 | **Tools and APIs live in the environment.** A need for a new tool is a new environment version, never a template change | Does a tool's name or existence force a template change? It must not |
| 7 | **One Synthetic Bank,** one database on the canonical model. Data is only added, never changed | Is a new dataset being built where rows could be added to the bank? |
| 8 | **The canonical model changes only through Studio,** as a deliberate step. Never as a side effect of asking for data | Can a data request alter the model? It must not |
| 9 | **Loose coupling.** Template, environment and dataset fit each other; none owns another. Many to many | Is one fixed to another by a fingerprint? It must not be |
| 10 | **The suite ties them:** project, task, environment, dataset and scoring profile. Everybody on a suite gets the same set and is scored the same way. The RL Gym does not check dataset hashes in the template | Where is the data identity checked, and where is scoring chosen? Only at the suite |
| 11 | **New data is asked for from the suite in the RL Gym,** by the RL Admin or RL Engineer, inside the agreed boundaries. Each case's right answer and the proof that it can be solved are made there | Is data being made or judged anywhere else? |

## C. People and automation

| # | Principle | The test |
|---|---|---|
| 12 | **The flow does not change:** the Studio admin creates the template; the PM or Admin creates the project; the Admin assigns tasks; the SME authors and submits; the Admin or PM approves and exports | Does this add, remove or reorder a step? It must not |
| 13 | **Automation mimics the person and acts on their behalf:** same screen, same record, under that person's name. No service or automation account does a person's step | Could a person do exactly this by hand, and would the record look the same? |
| 14 | **Automation is never bent to cover a product gap.** The gap is brought to the owner as a change request | Is this a workaround for something the product should do? |
| 15 | **The SME never judges data.** The agent acts on the data; the SME judges what the agent did | Is an SME being asked to approve cases or answers? |
| 16 | **Nothing is written for one template, project, task or person.** No use-case names or constants in code, settings or skills | Would this work unchanged for the next template? |

## D. Screens and scoring

| # | Principle | The test |
|---|---|---|
| 17 | **A template says what to capture, never how it looks.** Dynamic screens use only the standard widgets and inclusions, in every product including the SME app | Is a screen laid out for one template? It must not be |
| 18 | **The project setup screen is dynamic.** It captures what the template wants | Is any part of it fixed in the screen? |
| 19 | **Scoring is separate from the procedure.** Outcome, process and skills are computed from the same step results, so they tally. Efficiency (cost, steps, time) is reported beside them and never changes a score. Finishing the case counts | Can a result score perfectly without the case being solved? Can cost or time change a score? Neither must be possible |

## E. How work is done

| # | Principle | The test |
|---|---|---|
| 20 | **Verify before telling.** Check a claim in the code or the database first, and say what was not checked | Has this been seen, or assumed? |
| 21 | **Nothing is stopped, and nothing is built or changed, without the owner's word.** A question is not an approval | Was this exact step approved? |
| 22 | **Model calls inside the application are always on. Live benchmark calls need the owner's approval.** No keys or paid runs are touched otherwise | Is this a paid run or a key? |
| 23 | **Plain language, short answers, fewest steps for the owner** | |
| 24 | **Code check-in: until GCP deployment is enabled, no browser checks run on GitHub.** Browser checks stay local. Other checks (lint, unit tests, build) may run | Will this push or pull request start a browser job on GitHub? It must not |

## When a principle seems to block good work

Say so, name the principle, and ask. Do not decide it yourself.
