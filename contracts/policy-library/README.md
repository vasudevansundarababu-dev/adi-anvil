# Policy library contracts (RL Gym copy)

- `policy-library.v1.1.schema.json`, `clause-condition.v1.schema.json`, `fact-catalog.v1.schema.json`,
  `common.v1.schema.json`: copies of Studio's contracts (`adi-BenchmarkUtil`, `contracts/schemas`, branch
  `automation/v3-build`, 20 Dec 2026), unchanged, so the RL Gym can validate without Studio.
- `policy-library.v1.4.schema.json`: **proposed**. v1.1 plus an optional `requirement_check` on each rule version:

```json
"requirement_check": {
  "kind": "case | record | action",
  "when": { "optional clause-condition.v1 predicate: applies only when condition AND when hold" : "..." },
  "met": { "clause-condition.v1 predicate" : "..." },
  "judged": "the part a predicate cannot settle (optional)"
}
```

Why v1.4 and `requirement_check`: the RL Gym code already names policy-library v1.2 (adds `sops[]`) and v1.3
(adds `regulations[]`, `tables[]`, `implements_regulation`), and each version already has a `requirement` field
(the PM-approved wording, a string). v1.4 here extends v1.1 only; the v1.2 and v1.3 parts have no schema file yet
and need merging when they get one.

The RL Gym reads both forms (`anvil.rlgym.zen_grading.library`): v1.1 (or v1.2, v1.3) with the companion
requirements file keyed `rule_id@version`, and v1.4 with the checks inside each version. Authoring holding the
requirement checks itself is a separate change, not built here.
