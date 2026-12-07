# M2 RL Gym assumptions

- Authority: shared ANSWERS.md:103–105 starts Phase 2. A-21 and A-22 at lines 107–114 set the eight-fixture gate, scorecard, evaluator and pull-by-SHA contracts. The protocol-ref wire shape still awaits clarification.
- M2-T9 uses `services/backend/src/anvil/rlgym/plugins/contract.py:11–19` for identifiers and evidence inputs, `plugins/runner.py:98–120` for the isolated verifier runner, `scoring/kinds.py:39–41,2994–3015` for plugin selection and block mapping, and `scripts/local.py:270–322` for the pinned local image build.
- M2-T9 local plugin ABI uses `field` under `output` and `from_key` under `case_reference`. Each side is an array of unique instances with `id` and a set of member identifiers. The vendored M1 UC2 trace at `contracts/studio-v3/fixtures/v3/aml-uc2/trace.pass.json:143–150` carries a scalar label. It cannot qualify instance or member equality. Keep that fixture unchanged and validate Studio's M2 values separately.
