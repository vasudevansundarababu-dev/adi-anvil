# Removed Benchmark v3 surfaces in RL Gym

M1-T1 captured the baseline. No screens, routes, or tests were removed.

## M4-T9 REQ-B3 removal inventory

- Removed Gym UI components `apps/web/src/components/rlgym/Workbench.tsx`, `RubricViews.tsx`, `EdgeCase.tsx`, and `PolicyMap.tsx` and the controls that invoked them. The archived task detail still reads the stored task revision and expected result. Verification and Reference remain under A-40.
- Removed workbench-only API handlers from `services/backend/src/anvil/rlgym/runs/routes.py`: GET/POST project grader drafts, POST draft re-score, GET draft pass compare, POST draft proposal, and POST draft promotion decision. Removed `services/backend/src/anvil/rlgym/scoring/workbench.py` and the draft re-score background action. Historical tables, completed records, and regular run/episode comparison stay intact.
- Removed the template edge-case authoring help and revised the archived task reference label. Removed the workbench-only unit tests. `test_req_b3_retired_workbench_routes_return_404` exercises all six removed operations and the retained REQ-B2 archive tests exercise the unchanged preserved paths.
- Active-source search command (exit 1, empty output):

  ```sh
  rg -n "from ['\"][^'\"]*/(Workbench|RubricViews|EdgeCase|PolicyMap)['\"]|draft[-_]rescore|grader[-_]drafts|draft-passes|grader-promotions" apps/web/src/components/rlgym services/backend/src/anvil/rlgym
  ```
