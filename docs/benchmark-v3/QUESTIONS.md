# Benchmark v3 questions for RL Gym

The T0 questions and evidence are in [M1 assumptions](M1-ASSUMPTIONS.md).
The Coordinator records shared questions and approved answers in the handover.

- E-1 leaves Studio's existing v2 binding call pending its v3 replacement. M1 adds no Gym route.
- A-11 and A-12 supersede the E-2 fixture hold. Gym verified Studio's eight
  folders and invalid fixture set at the canonical T6 pin documented in
  [M1-REPORT.md](M1-REPORT.md). The synthetic scope is preserved in the fixture READMEs.

## I9 · A-400 Studio peer readbacks

**Q-I9-STUDIO-PUBLICATION.** Which approved Studio endpoint serves the exact V4
release and publication receipt to the Gym's existing build peer? The Gym can fetch
the canonical Authoring export (`services/backend/src/anvil/rlgym/integrations.py:384–387`),
but its current Studio verifier requires an active V3 compiled bundle
(`services/backend/src/anvil/rlgym/projects/export_v3.py:365–379`). Studio stores the
exact V4 receipt after verifying it (`api/utility/releases/v4.py:162–168,218–228`).
Its release-status endpoint requires a human and returns display fields
(`api/utility/templates/v4_fit_routes.py:49,517–526`,
`api/utility/releases/v4.py:116–133`). It provides neither the full receipt nor the
procedure bytes for independent verification.

**Q-I9-STUDIO-SUITE-INPUTS.** Which approved Studio endpoints serve the saved I2
environment versions and scoped C3 cases to that peer? The I2 registry read
requires a human (`api/utility/templates/v4_fit_routes.py:49,237–248`). The C3 HTTP
route returns a summary to human Admins only
(`api/utility/synthetic_bank/routes.py:12–30`). Scoped bank reads are inside
Studio (`api/utility/synthetic_bank/reads.py`), and no peer case-selection route
was found. Supplying these artifacts would require a Studio-side change as far
as the pinned source shows. Confirm the routes and authorized scope before work
resumes if they need an authorization change.

Studio source pin `7b87aaafa94ad5142f86a4a6916aee96df540614`. Searches ran in
the Studio repository from Git objects:

```sh
git grep -n -E 'v4.*release|environment.*versions|synthetic-bank' 7b87aaa -- web/lib/api/route-manifest.json
git grep -n -E 'V4TemplatePublication|synthetic_bank\.reads|from .*synthetic_bank import' 7b87aaa -- api/utility
git show 7b87aaa:api/utility/templates/v4_fit_routes.py
git show 7b87aaa:api/utility/synthetic_bank/routes.py
```

These two readback questions are resolved by A-401. The Studio route manifest
lists the three peer GETs under `/registry/v4/`. Gym arrival uses the verified
publication route with the existing Studio bearer.

## I9 · A-401 suite proof inputs

**Q-I9-EPISODE-RESET.** Which qualified executable environment and scoped case
reset input correspond to a saved I2 environment version? Studio
`api/utility/persistence/models.py:1748–1765` stores the model, catalog and
operations. I2's release Fit list supplies that version's ID and name
(`api/utility/releases/v4.py:40–56`). It does not link an OpenEnv image,
executable spec, qualification receipt or case reset document. The existing
Gym verifier requires an exact spec and scoped reset body
(`services/backend/src/anvil/rlgym/v3/environment_actions.py:470–528`).
Which approved artifact ties those inputs and their allowed reads and
transitions to I2? Please identify it or authorize an explicit link before the
Gym signs a solvability check. A Fit result does not show replay to the required
end state.

**Q-I9-CASE-VARIATION.** What is the authoritative variation for each selected
C3 case? Studio's `contracts/schemas/shared/suite.v1.schema.json:256–291`
requires a variation and `contracts/shared_rules.py:331–345` checks that it
does not cross splits. The C3 case root
(`simulator/src/adi_simulator/domain_models/banking-canonical.v4.json:287–308`)
records case type, trigger and references, and its seed
(`api/utility/synthetic_bank/seed.py:378–397`) supplies no variation field.
Please identify the source or confirm whether the RL Admin or Engineer defines
and records the grouping while making the owner's split selection. A case kind
is a selection scope and does not establish two cases as independent variations.

Source-only searches at Studio `7b87aaa` and Gym `f2f055d9`:

```sh
git grep -n -i -e variation 7b87aaa -- api/utility/synthetic_bank simulator/src/adi_simulator/domain_models/banking-canonical.v4.json
git grep -n -e V4EnvironmentVersion -e environment_version_id 7b87aaa -- api/utility/templates/v4_fit_routes.py api/utility/releases/v4.py api/utility/persistence/models.py
git grep -n -e 'def reset' -e environment_spec -e spec_sha256 f2f055d9 -- services/backend/src/anvil/rlgym/v3/environment_actions.py
```

No suite, proof, or fourth-check result is issued from these inputs. Keep the
suite and C5 views pending under CODEX-RULES §6 while the owner settles the
source of the missing inputs.

## Q-D77-BUILD-PEERS · A-411

Which already-issued peer credential references should the C4 build use for
Authoring-to-Gym export delivery and Gym-to-Authoring receipt delivery and
export discovery? Please identify the approved build credential references and
workspace/client bindings without sending secret values.

The build launcher sets the peer URLs and workspace in
`comms/owner-steps/c4_build.py:96–170`. The startup path passes the explicit
environment to each process (`c4_build.py:186–252,720–745`).
`comms/owner-steps/c4-setup.py:400–433,481–514,756–794` adds browser OIDC and
the Studio release peer settings. These paths provide neither export peer
credential. Authoring's `apps/api/src/config.ts:126,295` defaults the Forge
client key to empty. Gym's
`services/backend/src/anvil/rlgym/common.py:129–148` verifies the matching
Forge key. Gym's `services/backend/src/anvil/rlgym/integrations.py:51–57,542–561`
uses its Authoring bearer for receipts and uses the shared Anvil setting as its
existing fallback. Authoring checks a scoped ANVIL caller
(`apps/api/src/auth/rbac.ts:34–65`,
`apps/api/src/routes/benchmark.ts:512–587`). The pilot uses separate bindings.
The Gym's existing publication check also reads Studio with the shared Anvil
bearer (`integrations.py:51–57,384–387`), so the build needs its approved
Gym-to-Studio binding to preserve that check.

Checked the launcher with
`rg -n 'RLGYM_|ANVIL_|build_environments|env=|saved_i3_peer_settings' c4_build.py c4-setup.py`
in `comms/owner-steps` and checked the two product routes and credential
lookups with `git show` and `git grep` on the respective
`origin/automation/v3-build` heads. The reviewed launcher leaves these
bindings unset. Any separate runtime provisioning is unverified.

D-77 Part 2 step 1 is held at the credential check. The push paths, safety net,
Arriving strip, receipt display, tests and screenshot remain pending.

**Principles check.** P12–P14 preserve the owner's Export and the service
handoff boundary. P20 records what was verified from source. P21–P22 keep
credential selection with the owner. P24 keeps browser checks local.

**A-412 decision.** Build and verify with fixtures. The owner runs the
build-only peer provisioning step. Build credential setup and rollout remain
with the owner and coordinator.

## Q-I9-CASE-VARIATION · A-423 M5 decision needed

For M5, should the existing Synthetic Bank `subject_party_id` be the
authoritative variation key for the teach, check and locked-test split?
If so, should dataset Save refuse a case whose authoritative grouping cannot
be resolved, including a case without a subject or with multiple relevant
parties? If the grouping uses another identity, please name its source.

REQ-G03 requires rejection when a variation crosses splits. The Studio suite
schema at `contracts/schemas/shared/suite.v1.schema.json:256–282` requires a
nonempty variation for every case, and `contracts/shared_rules.py:329–337`
enforces one split per variation. The existing peer response at
`api/utility/releases/v4_peer_routes.py:223–255` uses
`api/utility/synthetic_bank/reads.py:112–143`, which returns
`subject_party_id`. The canonical case root at
`simulator/src/adi_simulator/domain_models/banking-canonical.v4.json:287–306`
makes that reference optional and has no variation field. EVALS-DESIGN
section 11b calls one variation per customer a proposed answer. A-423 leaves
the decision open and directs a stop when M5 depends on it.

Source search on Studio build head `05d9394` and RL Gym build head `a4fbf574`:

```sh
git grep -n -E 'variation|subject_party_id|suite_cases' 05d9394 -- api/utility/synthetic_bank/reads.py api/utility/releases/v4_peer_routes.py contracts/schemas/shared/suite.v1.schema.json contracts/shared_rules.py simulator/src/adi_simulator/domain_models/banking-canonical.v4.json
git grep -n -E 'case_variation|variation_id|group_by_customer|variation.*split|split.*variation' a4fbf574 -- 'services/backend/src/anvil/rlgym/*.py' docs/benchmark-v3/QUESTIONS.md
```

An immutable dataset version and its suite need the grouping at save time to
prove the split. The M5 build and scratch acceptance are pending the decision.

**Principles check.** P7–P11 keep case identity in the bank and the split in
the dataset tied by the suite. P13 and P15 retain person-attributed product
actions and rule-derived case evidence. P16 and P20 require a generic rule
verified against the contract. P21–P22 preserve the scope of A-423.

**Resolved in A-424.** Group cases by the Synthetic Bank case root's
`subject_party_id`. Every case of one subject customer belongs to the same
teach, check or locked-test split. Use only the subject customer when a case
names several parties. **Save dataset version** refuses a case that has no
subject customer and names it. Required tests cover both cross-split leakage
and refusal of a case without a subject customer.

## Q-M5-BANK-WRITE-AUTHORITY · A-424 continuation

Which approved write interface should the RL Gym call for **Make the cases**
and **Withdraw case**? If there is none, may M5 extend the Studio build with
a scoped append and withdrawal interface on the existing trusted link,
with both actions authorized and attributed to the signed-in person?

A-401 approved the current Synthetic Bank peer route for scoped reads. At
Studio `05d9394`, `api/utility/releases/v4_peer_routes.py:223–255` uses
the read-only connection in `api/utility/synthetic_bank/database.py:43–48`.
The write function in that module (`65–98`) initializes the bank once and
returns without adding rows after initialization. The peer bearer resolves
to a service principal (`api/utility/registry/auth.py:48–66`).

At RL Gym `1ee60dd1`, `services/backend/src/anvil/rlgym/suites/routes.py:359–365`
and `suites/service.py:1911–1999` save a `more_data` inbox item for short
cells. That request does not make or withdraw cases in the bank. The separate
legacy variant request in `suites/cases.py:436–495` proposes a variant for an
environment and expects an SME-supplied outcome. Reusing that outcome flow
would conflict with principles 11 and 15. Using the registry bearer as the
person who took the action would conflict with principle 13.

```sh
git grep -n -I -E 'def more_data|def send_more_data|def request_variant' 1ee60dd1 -- services/backend/src
git grep -n -I -E 'build_connection_parameters|from utility\.synthetic_bank' 05d9394 -- 'api/*.py'
git show 05d9394:api/utility/releases/v4_peer_routes.py
git show 05d9394:api/utility/synthetic_bank/database.py
git show 05d9394:api/utility/registry/auth.py
```

**Principles check.** P7 requires appending to the one bank and recording
withdrawals. P11 and P15 require rule-derived answers and solvability proof
in the RL Gym flow. P13 requires the person who clicked to own the action.
P20–P22 keep the scope decision explicit and the owner's build outside this
source review.

**Resolved in A-425.** The owner approved the Studio release-scoped append
and withdrawal routes on the existing Gym link. Studio writes and records
the signed-in Gym person. Earlier dataset versions keep withdrawn cases.
The Gym must derive the right answer and scripted proof before making cases.

## Q-D101-DECISION-REASONING-CAPTURE · A-434

Which existing agent-written text should evaluator 13 read for a V4 decision
step that also has a fixed disposition? If there is no retained text for
that step, should the procedure ask the agent to supply its reasoning, and
what should it capture? A-434 requires this decision before building around
the gap because a new procedure output may require a template version
(Principle 3).

At the pinned Gym commit `4e8e3b60`, `catalog/case_reference.py:237–256`
stores the decision name as the reference step output.
`suite_runs/mock_agent.py:167–177,223–229` keeps one output per step. The
mock writes synthetic judge-point text only when there is no reference
output, so a fixed decision takes that slot. `suite_runs/grading.py:139–162`
reads that same slot as the text to judge. `suite_runs/episode.py:136–155`
and `suite_runs/service.py:588–598` seal the transcript, including tool
records and citations. The V4 path has no separate final narrative or
decision reasoning field. `suite_runs/service.py:185–199,522–529` accepts
only the mock agent. Source paths are relative to
`services/backend/src/anvil/rlgym/`.

```sh
git grep -n -i -E 'narrative|rationale|assistant_message|final_answer|final_text|messages' 4e8e3b60 -- services/backend/src/anvil/rlgym/suite_runs
git grep -n -E 'LIVE_REFUSAL|def judge_results|def play_run|transcript\["outputs"\]|if "output" in play|output = decision|Jsonb\(transcript\)' 4e8e3b60 -- services/backend/src/anvil/rlgym/suite_runs services/backend/src/anvil/rlgym/catalog/case_reference.py
```

**Principles check.** P3 reserves a possible procedure change for the
owner. P14 and P19 preserve the difference between a computed disposition
and the agent's reasoning in the score. P20 and P21 record the evidence and
the decision needed to resume.

**Resolved in A-435 and A-436.** Record the agent's stated reason in the sealed
episode alongside each step output. Evaluator 13 reads that reason for an
approved rule's judge points. Keep up to 600 characters and mark shortened
reasons. Report reason length and judge usage under efficiency.
