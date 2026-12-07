// E-020 / E-022: the suite page treats a suite as per-task only when every one of its tasks brings its own cases.
// Run: node --test apps/web/tests/suiteCases.test.mts
import assert from 'node:assert/strict';
import { test } from 'node:test';

const { perTaskSuite } = await import('../src/components/rlgym/suiteCases.ts');

test('every task brings its own cases: per-task', () => {
  assert.equal(perTaskSuite({ tasks: { count: 2, own_cases: { 'T-I01': ['C-01'], 'T-I02': ['C-01'] } } }), true);
});

test('a task that samples catalog cases, no tasks, or no data: not per-task', () => {
  assert.equal(perTaskSuite({ tasks: { count: 2, own_cases: { 'T-I01': ['C-01'] } } }), false);
  assert.equal(perTaskSuite({ tasks: { count: 0, own_cases: {} } }), false);
  assert.equal(perTaskSuite({}), false);
  assert.equal(perTaskSuite(null), false);
});
