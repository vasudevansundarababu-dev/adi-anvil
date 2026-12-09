# M4 report addendum — test accounting (A-58 FX-M4-2)

The reviewed M4 report remains at SHA-256 `8fcaa0ad8245be4abd06fffefbe8668b296ecaf971ac80fe692d5d915fa8a8c2`. This addendum reconciles the independently captured snapshot from M2 code `403a524` to the M4 backend test head `f8bcaf2`. The subsequent archived-label and report commits changed no backend test selection.

## Pre-existing exceptions

| Test | Recorded reason | Introduced |
|---|---|---|
| `tests/contract/test_req_b2_archive.py::test_req_b2_archive_migration_preserves_rows_and_is_idempotent` | The main unit/contract run used an already migrated current DB. This test requires a separate PostgreSQL database at Alembic 094 through `ANVIL_M1_ARCHIVE_TEST_DSN`. Hosted CI treats the missing fixture as a failure. The separate local 094 run passed. | `9d39a8e641c77289ff72078f4dddb05655e4d443` |
| `tests/unit/test_rlgym_help_pack_unit.py::test_offline_bot_answers_from_the_page_pack[run-new-I approved the model, why can't I start the run myself?-NEW RUN: Two people]` | Strict xfail. The local keyword stand-in ranks the live-model approval paragraph above the requested paragraph. | `9ad49bfe042e313d26a67059e003b6d0032d2f2e` |
| `tests/unit/test_rlgym_help_pack_unit.py::test_offline_bot_answers_from_the_page_pack[run-episodes-What does sealed mean for an episode?-EPISODES: Sealed]` | Strict xfail. The local keyword stand-in ranks the episode-states paragraph above the sealed-evidence paragraph. | `9ad49bfe042e313d26a67059e003b6d0032d2f2e` |
| `tests/unit/test_rlgym_help_pack_unit.py::test_offline_bot_answers_from_the_page_pack[admin-evaluators-How do I make a fix version of a grader?-EVALUATORS: Fix version]` | Strict xfail. The local keyword stand-in discards the word “fix” and selects another paragraph. | `9ad49bfe042e313d26a67059e003b6d0032d2f2e` |

Git history and the M2 comparison show all four marker conditions predate M4 and have unchanged scope. No test was newly skipped, quarantined, or marked xfail in M4.

`bash /private/tmp/verify-gym-m4-test-accounting.sh` exited 0. It runs `services/backend/.venv/bin/python -m pytest -q -rxXs -p no:cacheprovider services/backend/tests/contract services/backend/tests/unit` with disposable PostgreSQL.

```text
=========================== short test summary info ============================
XFAIL services/backend/tests/unit/test_rlgym_help_pack_unit.py::test_offline_bot_answers_from_the_page_pack[run-new-I approved the model, why can't I start the run myself?-NEW RUN: Two people] - LocalAssistant keyword limit
XFAIL services/backend/tests/unit/test_rlgym_help_pack_unit.py::test_offline_bot_answers_from_the_page_pack[run-episodes-What does sealed mean for an episode?-EPISODES: Sealed] - LocalAssistant keyword limit
XFAIL services/backend/tests/unit/test_rlgym_help_pack_unit.py::test_offline_bot_answers_from_the_page_pack[admin-evaluators-How do I make a fix version of a grader?-EVALUATORS: Fix version] - LocalAssistant keyword limit
SKIPPED [1] services/backend/tests/contract/test_req_b2_archive.py:254: Supply the disposable baseline-094 PostgreSQL fixture
2574 passed, 1 skipped, 3 xfailed, 3 warnings in 11.94s
```

`bash /private/tmp/verify-gym-m4-archive094.sh` exited 0. It creates a separate disposable database, upgrades it to 094 and runs the archived migration test with `ANVIL_M1_ARCHIVE_TEST_DSN`.

```text
Resolved 92 packages in 15ms
Checked 89 packages in 11ms
.                                                                        [100%]
=============================== warnings summary ===============================
services/backend/src/anvil/auth.py:7
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/m4-checkpoint-verify/services/backend/src/anvil/auth.py:7: AuthlibDeprecationWarning: authlib.jose module is deprecated, please use joserfc instead.
  It will be compatible before version 2.0.0.
    from authlib.jose import JsonWebToken

services/backend/src/anvil/api.py:247
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/m4-checkpoint-verify/services/backend/src/anvil/api.py:247: DeprecationWarning:
          on_event is deprecated, use lifespan event handlers instead.

          Read more about it in the
          [FastAPI docs for Lifespan Events](https://fastapi.tiangolo.com/advanced/events/).

    @app.on_event("startup")

services/backend/.venv/lib/python3.12/site-packages/fastapi/applications.py:4681
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/m4-checkpoint-verify/services/backend/.venv/lib/python3.12/site-packages/fastapi/applications.py:4681: DeprecationWarning:
          on_event is deprecated, use lifespan event handlers instead.

          Read more about it in the
          [FastAPI docs for Lifespan Events](https://fastapi.tiangolo.com/advanced/events/).

    return self.router.on_event(event_type)  # ty: ignore[deprecated]

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
1 passed, 3 warnings in 3.13s
```

## Removed snapshot identifiers

60 old IDs disappeared. 39 were reparameterized, 3 were renamed and 18 were deleted with the retired behavior identified below. The source inventory is `comms/M4-EVIDENCE/SNAPSHOT/tests.txt.diff`.

| Old test ID | Disposition | Evidence |
|---|---|---|
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-actions-body3]` | Deleted | Retired background action `draft_rescore`; workbench background action removal in `REMOVED.md`. See `REMOVED.md` §M4-T9. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-comparisons-body5]` | Reparameterized | Same method, route and body. Pytest body index is now `body4`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-episodes/run-1001-e0001/inbox-items-body6]` | Reparameterized | Same method, route and body. Pytest body index is now `body5`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-grader-drafts/draft-fixture/propose-body7]` | Deleted | Retired draft proposal handler; its replacement refusal returns 404. See `REMOVED.md` §M4-T9. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-grader-promotions/promotion-fixture/decide-body8]` | Deleted | Retired draft promotion decision handler; its replacement refusal returns 404. See `REMOVED.md` §M4-T9. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-inbox-items-body10]` | Reparameterized | Same method, route and body. Pytest body index is now `body7`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-inbox-items-body9]` | Reparameterized | Same method, route and body. Pytest body index is now `body6`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-packages-body11]` | Reparameterized | Same method, route and body. Pytest body index is now `body8`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-projects/prj_archive/exports-body12]` | Reparameterized | Same method, route and body. Pytest body index is now `body9`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-projects/prj_archive/grader-drafts-body13]` | Deleted | Retired project grader-draft write handler; its replacement refusal returns 404. See `REMOVED.md` §M4-T9. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-projects/prj_archive/suites-body14]` | Reparameterized | Same method, route and body. Pytest body index is now `body10`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-rule-overrides-body15]` | Reparameterized | Same method, route and body. Pytest body index is now `body11`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-rule-overrides/ov-0001/decision-body16]` | Reparameterized | Same method, route and body. Pytest body index is now `body12`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-rule-overrides/ov-0001/remove-body17]` | Reparameterized | Same method, route and body. Pytest body index is now `body13`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs-body18]` | Reparameterized | Same method, route and body. Pytest body index is now `body14`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs-body19]` | Reparameterized | Same method, route and body. Pytest body index is now `body15`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/cancel-body20]` | Reparameterized | Same method, route and body. Pytest body index is now `body16`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/draft-rescore-body21]` | Deleted | Retired run draft re-score handler; its replacement refusal returns 404. See `REMOVED.md` §M4-T9. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/report/jobs-body22]` | Reparameterized | Same method, route and body. Pytest body index is now `body17`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/report/jobs/00000000-0000-0000-0000-000000000003/cancel-body23]` | Reparameterized | Same method, route and body. Pytest body index is now `body18`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/report/pdf-body24]` | Reparameterized | Same method, route and body. Pytest body index is now `body19`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/rescore-body25]` | Reparameterized | Same method, route and body. Pytest body index is now `body20`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/sme-review-batches-body26]` | Reparameterized | Same method, route and body. Pytest body index is now `body21`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-runs/run-1001/verification-body27]` | Reparameterized | Same method, route and body. Pytest body index is now `body22`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-sme-review-batches/smr-0001/decisions-body28]` | Reparameterized | Same method, route and body. Pytest body index is now `body23`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-sme-review-items/item-fixture/grader-fix-body29]` | Reparameterized | Same method, route and body. Pytest body index is now `body24`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-sme-review-items/item-fixture/validation-run-body30]` | Reparameterized | Same method, route and body. Pytest body index is now `body25`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/bulletin-blind-run-body31]` | Reparameterized | Same method, route and body. Pytest body index is now `body26`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/edge-variants-body32]` | Reparameterized | Same method, route and body. Pytest body index is now `body27`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/edge-variants/sample/recipe-body33]` | Reparameterized | Same method, route and body. Pytest body index is now `body28`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/lookup-run-body34]` | Reparameterized | Same method, route and body. Pytest body index is now `body29`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/more-data-body35]` | Reparameterized | Same method, route and body. Pytest body index is now `body30`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/probe-invents-run-body36]` | Reparameterized | Same method, route and body. Pytest body index is now `body31`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/reference-run-body37]` | Reparameterized | Same method, route and body. Pytest body index is now `body32`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/save-body38]` | Reparameterized | Same method, route and body. Pytest body index is now `body33`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/suggestions/bindings-body39]` | Reparameterized | Same method, route and body. Pytest body index is now `body34`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/ts/approve-body40]` | Reparameterized | Same method, route and body. Pytest body index is now `body35`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/ts/generate-body41]` | Reparameterized | Same method, route and body. Pytest body index is now `body36`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suite-versions/00000000-0000-0000-0000-000000000003/ts/review-body42]` | Reparameterized | Same method, route and body. Pytest body index is now `body37`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-suites/sample/drafts-body43]` | Reparameterized | Same method, route and body. Pytest body index is now `body38`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[POST-task-imports/00000000-0000-0000-0000-000000000003/reference-confirmation-body44]` | Reparameterized | Same method, route and body. Pytest body index is now `body39`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[PUT-episodes/run-1001-e0001/diagnosis-body45]` | Reparameterized | Same method, route and body. Pytest body index is now `body40`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[PUT-episodes/run-1001-e0001/suspected-cause-body46]` | Reparameterized | Same method, route and body. Pytest body index is now `body41`. |
| `tests/contract/test_req_b2_archive.py::test_req_b2_archived_write_refused_and_active_path_unchanged[PUT-projects/prj_archive/evaluator-rules/decision-body47]` | Reparameterized | Same method, route and body. Pytest body index is now `body42`. |
| `tests/e017/test_automatic_report.py::test_worker_renders_real_eleven_page_pdf_for_a_finalized_run[False]` | Renamed | `test_req_rp1_report_endpoint_and_real_pdf_share_view_hash[False]` retains real PDF rendering and checks the shared hash with dynamic page counts. |
| `tests/e017/test_automatic_report.py::test_worker_renders_real_eleven_page_pdf_for_a_finalized_run[True]` | Renamed | `test_req_rp1_report_endpoint_and_real_pdf_share_view_hash[True]` retains real PDF rendering and checks the shared hash with dynamic page counts. |
| `tests/integration/test_rlgym_v2_live.py::test_admission_needs_the_flag_an_approval_and_a_second_person` | Renamed | `test_req_i6_admission_needs_the_flag_and_approval_and_allows_the_same_admin` retains flag and approval checks and verifies the authorized same-Admin behavior (REQ-I6). |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_a_promoted_version_carries_its_overrides_in_the_configuration` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_overrides_change_only_the_named_block` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_passes_are_never_the_reported_pass` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_validation[settings0]` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_validation[settings1]` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_validation[settings2]` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_validation[settings3]` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_validation[settings4]` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_validation[settings5]` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_draft_validation[settings6]` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_promotion_needs_a_second_person` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_e004_workbench_unit.py::test_valid_draft` | Deleted | Retired grader workbench draft validation, overrides, draft-only scoring pass or promotions. See `REMOVED.md` §M4-T9. |
| `tests/unit/test_rlgym_help_pack_unit.py::test_offline_bot_answers_from_the_page_pack[admin-templates-How do I ask Studio for a new case kind?-TEMPLATES: Send to Studio inbox]` | Deleted | Retired template edge-case authoring help. The maintained page now tests the separate compiled-scoring question. See `REMOVED.md` §M4-T9. |
