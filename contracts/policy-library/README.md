# Policy library contracts (RL Gym copy)

- `policy-library.v1.1.schema.json`, `clause-condition.v1.schema.json`, `fact-catalog.v1.schema.json`,
  `common.v1.schema.json`: copies of Studio's contracts (`adi-BenchmarkUtil`, `contracts/schemas`, branch
  `automation/v3-build`, 20 Dec 2026), so the RL Gym can validate without Studio. The fact catalog adds optional
  grading metadata for private result facts.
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

## Private Stage A value tables

On a v1.4 case rule version, use `condition: null` and a `value_table` with the output's catalog fact ID and
ordered `rows`. Each row supplies a literal enum `value` and an optional clause-condition `when`. Omitting
`when` makes it a fallback. An unknown higher-priority predicate prevents a lower-priority row from deciding.
The catalog marks the output as a single `case_data` enum with `grading_source: "rule_result"`. Bind it in
the fact map using `{"from":"rule_result","rule":"RULE-ID@1"}`.

Arrival compiles and self-tests the table against the predicate reference evaluator. Stage A runs the table
before grading consumers. Its verified result is saved in the private case answer's optional `rule_results`
object, keyed by output fact ID, with the exact rule version, table digest, matched row and value. Dataset ready
refuses a missing binding or unresolved value. Use application fields, case-level derived facts and Setup
arguments as producer inputs. A value table creates no agent tool or scored rule obligation.

An `episode_evidence` boolean may declare
`"run_fact": {"method":"equals_pinned_rule_result","expected_fact":"expected_band","proposed_fact":"proposed_band"}`.
The proposed fact is a single episode enum mapped from a step record or sealed episode rows. The comparison reads
the verified answer, and the grader evaluates it after the episode. Consumer tables in `rule.run` still evaluate
the inputs supplied by the agent.
