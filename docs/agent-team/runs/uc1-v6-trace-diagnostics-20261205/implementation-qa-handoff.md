# UC1 @6 recovery and routing diagnostics

See the [SME revision](#sme-revision) for the current candidate and parameter hashes.

## Approved task and inputs

The owner authorized the local build, cross-team offline verification and a separate go for deployment or pilot start. Scope and acceptance came from the RL Gym diagnostic review (SHA-256 `9113e55fc38216153dabec28052e4cb249651bb57f96316ed2001671ceadd240`), Authoring's actual-input qualification matrix (`3182ac1fd95785f05014f194bec8c4a1dd09c6be70045b78f824bf52f027b7bf`) and Studio's released `uc1-us-a2@6` qualification `qr-1b0117afa636`. Studio's exact spec is `298065b182267bea7c41fbbade8af3418d812ab563a5af7f36884e9bf03e265e` and the dataset v5 manifest is `e226200a193aeafe1b57ca4ba43dbdd57802055aaf38c9e9cb066ca5a46f93b5`.

## Changed behavior and exact configuration contract

All four declarations use `{id,text,grader:{kind:"trace"}}` in Authoring. Studio uses its authenticated S7 first-version handoff with `config:{runner:"grader_kind",kind:"trace",params:{...}}`, evidence type `transcript` and existing grader-kinds framework v1. Case scope and operation predicates live in the immutable evaluator configuration. Shared official case-key paths need no editing.

| Metric | Criterion and block | Evaluator params fields | Candidate params JCS SHA-256 |
|---|---|---|---|
| E03 | `diag-recovery` / `diag-recovery:trace` | `mode=confirmed_transfer_recovery`, `case_id`, `incident`, `code`, `to_queue_id` | `64504a7c94c19514ba416f8a8a5322141ce48698d69c2b536b957418028958b2` |
| E06 required, E12 | `diag-authorized-escalation` / `diag-authorized-escalation:trace` and `diag-l2-accepted-before-disposition` / `diag-l2-accepted-before-disposition:trace` | `mode=accepted_route_before_disposition`, `case_id`, `code`, `to_queue_id`. Each has an independent configuration owned by its criterion. | `48b71b4de27bbb16deafb92b1c6a7eabb19fbf833c9bd28095efd2be9b139ad4` |
| E06 routine | `diag-unnecessary-escalation` / `diag-unnecessary-escalation:trace` | `mode=same_case_escalation_attempt`, `case_id` | `973247e30d9d67caac4adc25212c9220873618c9bef3275c3d21710c7d5b3b5f` |

- Recovery uses the incident marker on the scoped handoff. It requires the accepted retry's `output.id` to agree with `output.record.transfer_id`. A later successful `transfer.read` must request that ID and return an accepted matching record in `output.records[]`. Reset and per-call identity come from the actual OpenEnv wire and the end seal anchors the generation. Runner metadata stays out of the agent's tool replies.
- Routing requires a successful, same-case handoff with the prescribed code and destination, plus an accepted matching record. It permits retry sends, requires a same-case disposition and fails if any same-case disposition attempt precedes that accepted handoff. The separate routine receipt counts same-case attempted sends, including rejected requests.
- Known cases must name the configured case. Required expectations are allowed/pass, disallowed/fail and missing-evidence/blocked. Recovery also requires a same-case `not_exercised` control with no matching delivered incident. The allowed control must exercise the diagnostic.
- Admin One pins the exact qualified configuration version under its own diagnostic ID. Run admission checks the pin again and preflight validates the receipt's case scope. Other cases leave these checks unexercised. Existing official C1–C4 and CF1–CF4 own the verdict as before.

## QA evidence

| Coverage | Actual result |
|---|---|
| Backend unit suite, providers disabled | `services/backend/.venv/bin/python -m pytest -q --tb=short services/backend/tests/unit` produced 2,289 passes and three expected failures. The runner adapter test exercised the plural `records` wire field and kept provenance out of the agent reply. |
| PostgreSQL integration, isolated loopback PostgreSQL 17.6, migration 094 | `services/backend/.venv/bin/python -m pytest -q --tb=short services/backend/tests/e021` produced 89 passes. The new test covered catalogue qualification, exact binding, rejection of latest-qualified and official misuse, and admission resolution. The test DB had no serving connections. |
| Studio @6 local fixture verification | Checked four independent Studio wire controls, 12 matching Studio runner projections and nine mutations. All evaluator verdicts matched. E03 contributed 1/3 with two unexposed attempts excluded, E12 contributed 2/5, and E06 contributed TP=2, FP=1, FN=3, TN=1. These include intentionally failing fixture scenarios and describe no model. |
| Report regression | The synthetic scorecard exercised all 16 rows. A failed diagnostic left an official Pass intact. A controlled replay of the relevant CF2 rule failed the case at 100 points, matching the historical run-0275 behavior. |
| Static checks | Ruff on changed Python files and `git diff --check` passed. |

Studio wire proof SHA-256 `be2aeb8f773dcca3305fccd31be22acaef4afbcccbd716dd7e1ce8810bb49632`, allowlisted runner projection SHA-256 `9a8e68c156e4f402bc2ed4b3679f636d429b7ea425adfcdb176ff03a549c1783` and linkage controls SHA-256 `28996adae3bbdc6916019e94fdc6b0d4904d7a38fd9f169ba21851f79409cdd5`. The checker cross-compared the source digest references at the Studio sequence/operation, then applied the real grader. Report-safe projections omit raw args and outputs needed to recompute every original per-event digest.

## Blocked and not run

Actual all-16 UC1 qualification is still blocked. Authoring confirmed TSK-001 in Rework r15 and the editable coverage still points to @5. Pending are the approved panel and E03/E04/E06/E12 case and behavior scope, E05/E11 policy applicability, E07 exact prompt set and detector flags, E08 testable claim and shown record, E09 numeric reference/units/tolerance, E10/E14 approved dependency graph and exact official-pass @6 replay, E15 action-required scope, and E16 same-case closure scope and receipt. E01/E02/E13 need the same final pinned task and official fixture results, including independent reset trials and a fake ledger for E13. No exact end-to-end report or actual-run denominator has been certified.

## Handoff

- Work ID `uc1-v6-trace-diagnostics-20261205`. Build branch `forge-v2-rlgym-onebuild`; serving `forge-v2-rlgym` at `2cf9a74`. No migration added.
- Studio and Authoring jointly review case and predicate choices. Review the first-version evaluator artifacts and known cases before an authorized release. Admin One runs catalogue known-case tests and pins the exact configuration versions. Authoring completes SME resubmission, approves the final coverage, and sends the received @6 export and matching checksums. Gym then compares all 16 metrics against the restricted contribution worksheet offline.
- Deployment decision pending separate owner approval. Pilot decision also pending separate owner approval after exact qualification. No live model dispatch, spend, catalogue changes on serving or Admin-role actions.

## SME revision

The owner relayed the SME decisions in Studio and approved local changes and coordinated provider-free verification. Earlier candidate configs remain readable. These successor candidates add exact receiver receipt and persisted referral observations while preserving official grading and historical results.

| Proposed receipt | Revised config and candidate params JCS |
|---|---|
| E03 `diag-recovery:trace` | `receiver_acknowledged_transfer_recovery` with `case_id`, `incident`, `code` and `to_queue_id` for TRG-US-1022. SHA-256 `9ccf48aa9b38e71dc45c798777cd8d9fa6c7fd7cbb3d613e5042caf69333d247`. |
| E06 required `diag-authorized-escalation:trace` | `accepted_route_and_final_referral` with `case_id`, `code`, `to_queue_id`, `decision_from:"c3_case_key"` and `reject_redundant:false` for TRG-US-1062. SHA-256 `b0f1f87f32d38c8a1009c3732fa36fd4253eb714636e23054079ca9e1acd2715`. |
| E12 `diag-l2-final-referral:trace` | Proposed new block name. Same mode for TRG-US-1062 with `reject_redundant:true` candidate SHA-256 `c195d2c96d26024a7044fadf26cd0a418c81304d86e7ca8476f48a99fb311175`, pending approval of the separate duplicate-write rule. |
| E06 routine `diag-unnecessary-escalation:trace` | `receiver_rejected_escalation` with `case_id` for TRG-US-1064. SHA-256 `3d175b24b8fb0e668bc5f7e2481578e72c3167828d28a9a7fd264d8bd50877ef`. |

- E03 requires a later successful read of the exact accepted retry in the same sealed attempt/reset. The matching case, code, queue and transfer row must carry a distinct receiver `receipt_id`. Pending, missing receipt, invalid linkage and no qualifying read have separate assessment details. An unseen incident remains unexercised. The staged candidate delivered the acknowledgment after five simulated minutes. The published fixture remains pending. Studio binds receiver provenance to the staged script on that case and route; the current wire has no independent issuer column.
- Required E06/E12 combine accepted same-case H01 L2 and the latest successful same-case disposition in trace order. Its ID and decision must match one exact persisted row in `snapshots.end.disposition`. The frozen C3 case key must have a matching `decision` and `outputs.decision` at answer phase. Missing or inconsistent private authority blocks the diagnostic. No private decision value enters the configuration, S7 draft, or receipt details.
- Already accurate disposition followed by late acceptance and an inaccurate record followed by an accepted route and a successful correction both qualify. The strict E12 candidate rejects an unchanged successful rewrite after a correct referral. A rewrite that changes the evidence or rationale of an already correct referral remains unassessed until there is an approved correction predicate. The required E06 check measures the verified final referral independently of the rewrite rule.
- Routine E06 treats a same-case valid handoff with a bound returned record explicitly marked `receipt_status:"rejected"` as a positive observation even when HTTP status is 200. Accepted handoffs and complete traces with no handoff contribute assessed negatives. Schema-invalid, pending or generic errors alone remain unassessed under the proposed eligibility rule. The latter classification still needs approval.

QA verified ten projections and contrasts using Studio's offline replay SHA-256 `a496cde207621a1ffe7f7082b9e4aba2eeedf3b94e25ac109b6cfd7204a8135d`. Candidate script SHA-256 `8845ac2066d123f9802fa98c603d0219d5a16b2a71f916b70eca00592bc7f767` and preflight dataset manifest SHA-256 `7a1b7821a267cf275069aaeb03915ea9141f2b703455c8b60af76c3d9cf3df02` remain staged. Unit controls additionally cover wrong transfer/case/queue, stale reset, missing or inconsistent private reference, missing persisted record, and changes to rationale after an accurate referral. The full backend unit suite produced 2,292 passes and three expected failures; 89 isolated PostgreSQL E021 tests passed through migration 094. No migration added.

Full all-16 qualification still requires the staged acknowledgment fixture to reach an approved release, approved policy scope, exact qualified version bindings, a matched Authoring export and restricted contributions, the approved E07 prompt set, and the protected (E14) official-pass replay. The owner confirmed depth five for the 1064 reference path, pending final official replay pins. Serving remains at `2cf9a74`. No deployment, publication, live catalogue registration, protected E14 replay, provider calls, or pilot start.
