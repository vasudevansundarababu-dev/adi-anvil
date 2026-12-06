# RL Gym execution contract

## Access and plan

Use scoped sessions issued by Gym's normal sign-in. For this UC1 workflow the approved roles are Admin One for model/approval configuration and Admin Two for launch. Gym rejects self-approval when the same person approved a model and requests the live run. Confirm identity by `GET /api/v1/rlgym/me` and require workspace Admin membership on both accounts. A Gym session is scoped by its authenticated identity and workspace role. A bearer service token does not authenticate the person-run routes.

The helper reads an explicitly supplied owner-only env file, using these existing variable names.

| Use | Variables |
|---|---|
| All commands | `RL_GYM_API_BASE`, `RL_GYM_WEB_ORIGIN` |
| Configurer | `RL_GYM_STAFF_COOKIE`, `RL_GYM_CSRF_TOKEN` |
| Starter or follow-up | `RL_GYM_ADMIN2_COOKIE`, `RL_GYM_ADMIN2_CSRF_TOKEN` |

The cookie field can be the issued token alone or the full `anvil_session=…` pair. The token belongs with its matching CSRF value. The helper checks the env origins against the reviewed plan and does not follow redirects. Keep credentials on the executing host. If there is a signed-in browser session and direct API credentials aren't available, use the normal sign-in and supported UI under the same role split and approval rules.

Confirm the Gym origins, workspace, and project from current platform records before every job. Use the current approved suite, export, provider, and trial settings.

Use this shape for the private environment file. The example origins are placeholders and the session fields are blank.

```dotenv
RL_GYM_API_BASE=https://gym.invalid
RL_GYM_WEB_ORIGIN=https://gym.invalid
RL_GYM_STAFF_COOKIE=
RL_GYM_CSRF_TOKEN=
RL_GYM_ADMIN2_COOKIE=
RL_GYM_ADMIN2_CSRF_TOKEN=
```

## Prepare the line-up and dataset

- `GET /systems?q=…`, `GET /systems/:id` and `GET /systems/form-defaults?provider=…&model_id=…` help identify and review versions and proposed settings. Pin model ID, provider, model version, immutable config digest and Hugging Face revision where applicable. Review allowed endpoint or serving mode, output limit, RPM, timeout and spend per episode. For open-weight families use a provider supported by the deployment that serves the exact variant. A catalogue association or similar name is insufficient to resolve a variant.
- Reuse the exact qualified version or create it on the approved configuration request. The supported model endpoints are `POST /systems` and `POST /systems/:id/versions`. Explicitly send `test: false` for each setup write. Some live probes call or wake a provider. Price lookups and defaults are suggestions until checked against the provider or approved pricing source for the exact model, tier, cache behavior and date. Use the platform's configured provider keys or request approved onboarding. Keep raw provider keys out of the job.
- Review `GET /live/approvals` and optionally `GET /live/approval-defaults?provider=…&model_id=…`. Only a workspace Admin records `POST /live/approvals`. Pin `uses: ["agent"]`, per-run and total caps, expiry, mandatory input/output prices, verified price note, and any applicable cache, tier or hourly rates. Use the newest active exact approval for the run. Get a review of the current approval ID before replacing it. Recording an approval affects workspace availability beyond this run.
- **Pilot** uses the approved small case set. **Selected cases** uses an exact user-approved cohort or case list. **Full eligible dataset** uses the full reviewed pool eligible for this project and dataset release, with held and sample-only cases handled under the project contract. For any choice verify the exact effective Gym case set and order with `GET /suite-versions/:id/case-set`. A selected list must come from approved cases. Authenticate and verify the promoted environment and source dataset where exposed.
- Reuse a matching, saved suite. If a change is needed, create a successor draft using the normal UI or documented draft route. Keep the official rubric and safety-critical grading controls. Review that the successor preserves the required environment, tasks, data selector and grader pins, and has Trust & Safety disabled. Save and pin the new version ID and hash. Full dataset size is separate from a Full enterprise-metric protocol. With Trust & Safety off, E07 has no exposure. One trial per case also leaves E02 repetition out of scope. If the requested protocol requires these inputs, report the admission blocker and obtain a compatible approved scope.
- Run one Gym job with a custom model set containing one exact version per requested model. Gym creates one lane per model. Read `GET /runner-settings` and confirm the workspace cap and actual worker capacity. A separate runner deployment may not expose its real worker count through the API process. Use approved operational evidence for that case. Wait for capacity or get approval for any workspace-wide setting change. Provider RPM limits and concurrent work can still affect when lanes are active.

## Executable workflow

Paths below are relative to the installed skill. Supply a private plan and env-file path explicitly. JSON plans contain IDs, reviewed parameters and hashes. They do not contain credential values.

```sh
python3 scripts/gym_run.py configure /absolute/path/configuration.json --env-file /absolute/path/adi-staff.env --approved-sha256 CONFIG_SHA
python3 scripts/gym_run.py inspect /absolute/path/run-plan.json --env-file /absolute/path/adi-staff.env
python3 scripts/gym_run.py start /absolute/path/run-plan.json --env-file /absolute/path/adi-staff.env --approved-sha256 RUN_SHA
python3 scripts/gym_run.py status /absolute/path/run-plan.json --env-file /absolute/path/adi-staff.env --run-id RUN_ID
python3 scripts/gym_run.py report /absolute/path/run-plan.json --env-file /absolute/path/adi-staff.env --run-id RUN_ID --output /absolute/path/report-directory
```

Both plans include `api_base`, `web_origin`, `workspace` and `actors` with distinct exact `configurer` and `starter` user IDs. For `configure`, add `configuration`, a list of entries with the following fields.

| Field | Contents |
|---|---|
| `system` | `system_id`, `system_version`, `provider`, `model_id`, `hf_revision` where applicable, and `config_sha256`. Obtain the expected normalized configuration hash from the reviewed Gym configuration and pinned key ID using the serving source's canonical hashing contract. |
| `model_body` | Exact reviewed model create/version body. Common fields are `kind`, `provider`, `model_id`, `name`, `key_id`, `serving`, `params`, `limits`, and `hf_revision` where applicable. The helper forces `test: false`. |
| `live_approval` | Exact reviewed API body. Include `provider`, `model_id`, `uses: ["agent"]`, `per_run_cap_usd`, `total_cap_usd`, `price_in_per_mtok_usd`, `price_out_per_mtok_usd`, `prices_note`, timezone-bearing `expires_at`, and applicable additional prices or `hf_revision`. |
| `replace_approval_id` | Only for a reviewed replacement. Pin the current exact active approval the new approval will supersede. |

For launch, pin `project_id`, `suite_version_id`, `suite_sha256`, `environment_version`, `scope` (`pilot`, `selected`, or `full`), exact ordered `case_ids`, and `trust_and_safety: false`. Pin `dataset: {"alias": ..., "version": ...}` when the case-set readback exposes the authored dataset fixtures, as in UC1. Pin `models`, each with `system_id`, `system_version`, `provider`, `model_id`, optional `hf_revision`, `config_sha256`, `approval_id`, `approval_per_run_cap_usd`, and `approval_total_cap_usd`. Include `attempts`, `episode_timeout_min`, `infra_retries`, `budget_usd`, and a stable unique `run_name`. Optional `report_scope` defaults to `summary`. Use `all` or `failed` for an explicitly authorized case appendix.

Use the final plan's SHA-256 when asking the owner to approve the specific launch. Use `budget_usd: 0` for an estimate-only inspect before the owner specifies a cap. Gym should report the missing budget among admission checks in that mode. Before start, inspect with the final budget and require every admission item to pass. The helper rechecks the latest resolved model approvals, safety setting, planned case order, episode expansion, queue capacity and hard agent-call budget. It also checks Gym's proportionally scaled per-lane caps, including the reviewed deployment's hosted endpoint wake and idle reserve. Live judge charges have separate approval caps, so this launcher stops if admission shows a live judge. For hourly serving, disclose provider charges outside Gym's measured run before requesting approval. If any approved pin changes, reconcile and obtain fresh approval for the changed plan.

A start uses `POST /runs` once, then it reads the frozen manifest and validates the exact approved inputs. The native Start API re-resolves the newest Live Approval, and it has no expected-approval precondition. Coordinate a launch window with the approval owner so approvals and runner settings stay stable between the final check and Start. A missing response is ambiguous. Read back by the unique name and exact input pins, using the same plan and actor. The same operation uses the same idempotency key. Inspect any refusal and preserve its run ID. Only the owner authorizes a replacement job. Status polling reads the pinned run and waits for both execution completion and the newest non-draft scoring pass. Watch for canceled/refused/failed or all-error/no-evidence results and report the actual end state.

## Reporting and delivery

- Use `GET /runs/:id/report/benchmark` and native Gym result tabs for metrics and costs. The standard Gym PDF contains the complete 11-section report. The helper requests the render, downloads its exact revision, verifies the byte digest, and checks that the scoring pass stayed fixed. Add an all-case or failed-case appendix only when the run's intended audience is allowed to receive that detail.
- Compare within the same run only after verifying common case and attempt exposure. Include assigned/completed/graded denominators and separate provider refusals, runtime failures and rubric failures. Use the official pass mark and critical controls. Compare wall-clock/tokens/cost using like-for-like denominators. Use actual spend from the ledger where available, and identify estimates separately. Avoid calling unmeasured metrics zero or making a ranking from incomplete/incomparable evidence.
- Ask for the recipient or get an exact confirmed address from the invocation. Obtain explicit authorization for the analysis and the specific PDF to that recipient. Use the connected Gmail or Outlook connector with the verified local PDF attachment. Keep raw scorecards, keys, traces and credentials out of email. If the connector cannot attach or send the approved report, retain the local artifacts and state the specific delivery blocker. After an ambiguous send, check the draft or Sent folder before another attempt.

## Use from a phone

On ChatGPT mobile, use **Remote** and the connected host that can reach the local Gym endpoints and env file. Use the installed skill name or select it in the Remote composer when available. The host keeps the local session and runs the commands. For Claude, separately install the skill in the host's Claude Code configuration and use Claude Code Remote Control from Claude mobile. Claude does not inherit a Codex installation. A cloud-only execution environment needs its own authorized connectivity, files and authentication.
