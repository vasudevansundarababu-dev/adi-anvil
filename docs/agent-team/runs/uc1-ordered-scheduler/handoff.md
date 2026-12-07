# UC1 ordered Scheduler handoff

Built on serving base `36894811afa040f4733af95f5df650f95f7fd529` in `codex/uc1-ordered-scheduler`. The closed reporting worktree is separate.

## M0 · PASS

The exact r9 import `a35199f4-b9d8-42fc-93f9-de176d3d7a97` has 240 cases, with the eight signed case IDs present exactly once. Read-only readback agrees with Authoring's comparison SHA-256 `f3bd233ce6e8b41657c25669a8e80638ab32e2a9d8503fff147aab3f95aec476`.

- Signed order is TRG-US-1015, 1064, 1022, 1118, 1007, 1062, 1097, 1130. Its digest is `cba3b02f892e5bc1f79c7a487b287e78d50b3b07384ad9ed2c3bb3f0a525b7bb`.
- Native order is TRG-US-1007, 1015, 1022, 1062, 1064, 1097, 1118, 1130. Its digest is `4f1007fe8aaee93efca793026e52a4e3b14a3104001153b28f33938c740e3ca0`.
- Saved v12 stays native at `12f58233ca2b2a79f3a8942bedae919b28649bfcc482c18e71192a702770cfd2`. Run-0277's historical manifest digest remains `96e8ea7d102eae0d8d03024fe216a1b64c95adb091521aad5bf904906fd6b209`.
- M0 readback `output/uc1-ordered-scheduler-m0.json` has SHA-256 `36ef24e01edd4e0ce1aa116c8490529aea33958f7bb9a07f799eb507963fdbdc`. Run, live ledger, judge ledger and spend totals matched the M4 readback.

## M1 · PASS

The draft suite data-plan PATCH accepts the following shape.

```json
{
  "data_plan": {
    "own_cases": {"ordered_case_ids": ["Case-B", "Case-A"]}
  }
}
```

Resolve 1–2,000 nonblank strings against the one imported task captured by the suite. Matching trims input and ignores case. Preview and save use the canonical IDs from the import. Invalid input blocks ordered preview and save. Duplicate IDs after normalization, ambiguous imported matches, unknown IDs, multiple tasks, and mixing with another selection or untagged sampling are ineligible. The saved suite includes the order and its checksum in its hashed content. Admission revalidates the checksum through the frozen suite hash, verifies canonical order, and writes the matching list and digest to `manifest.data_plan`. Requests using `case_ids`, `per_variant`, or no selector use legacy import order and legacy digest structure.

The UI control is **Suites → Data plan → Own cases → Run case ids in listed order**. Apply the data plan and use **View case set** to review the canonical sequence before Save.

The targeted suite passed 90 tests. Coverage includes the 10,000-episode lexical boundary, invalid sequences, exact preview-to-manifest parity, and native compatibility. TypeScript, Ruff, and Git whitespace checks passed.

## M2 · PASS for provider-free Scheduler fixture

The disposable test exercised the actual case-set preview, save, ordered admission check, queue insert, lease and requeue paths. It supplied synthetic task, environment and model data. Both saved suites returned HTTP 200 from authenticated suite-detail and case-set routes. The fixture database was removed after the readback. Native and ordered mode each matched 32 ordinary and four E07 positions over two lanes and two planned repeats. Two expired leases requeued the same episode and planned repeat and advanced the infrastructure try from 1 to 2. The Studio prerequisite separately verified reset isolation for eight pairs and rejection of a stale generation on the pinned release.

- Queue and authenticated API readback receipt `output/uc1-ordered-scheduler-m2-queue.json` has SHA-256 `61cebc7b2064cd96e6b790b4f74d55fe3ab9f6f9dd253568e4ead8f21e741654`.
- Studio prerequisite SHA-256 `5a578fdbd32abf90b9195559a367bd99d3de0729909cbad3902518334fc82a94`.
- Reproduce with `zsh scripts/verify-uc1-scheduler-queue.sh <locked-Python> <Studio-prerequisite.json>`. Uses a cached local PostgreSQL image and temporary loopback instance.

## M3 · Skill Creator and Coordinator

Teach the setup skill to assert sequence equality for explicit `ordered_case_ids` only. The authenticated routes are `GET /api/v1/workspaces/{workspace}/suite-versions/{id}` for `data.plan.own_cases` and the same route suffixed with `/case-set` for `data.cases[].case_id` and `data.case_ids_sha256`. In ordered mode, compare against the canonical order and digest from preview and the frozen manifest. Compare case membership for legacy `case_ids` while retaining the native preview order. Preserve lane ordering through retries and report parallel completion separately. Coordinator can review the two offline fixture receipts before any separate approval for deployment or first use.
