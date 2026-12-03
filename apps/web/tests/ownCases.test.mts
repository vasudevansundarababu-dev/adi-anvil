// E-023 (owner, 2 Dec 2026: "a task is the job and the cases are the queue"): the suite page's own-case selection for a
// pilot — every case, the first N of each variation, or listed case ids — sent as the data plan's `own_cases`.
// Run: node --test apps/web/tests/ownCases.test.mts
import assert from 'node:assert/strict';
import { test } from 'node:test';

const { ownModeOf, ownSelection, ownSelectionLabel, parseCaseIds } = await import('../src/components/rlgym/ownCases.ts');

test('the saved selection picks the mode', () => {
  assert.equal(ownModeOf(null), 'all');
  assert.equal(ownModeOf(undefined), 'all');
  assert.equal(ownModeOf({ per_variant: 10 }), 'per_variant');
  assert.equal(ownModeOf({ case_ids: ['C-01'] }), 'case_ids');
});

test('every case sends null', () => {
  assert.deepEqual(ownSelection('all', '10', 'C-01'), { value: null, problem: null });
});

test('the first N of each variation is a whole number from 1 to 1000', () => {
  assert.deepEqual(ownSelection('per_variant', ' 10 ', ''), { value: { per_variant: 10 }, problem: null });
  for (const bad of ['', '0', '1001', '2.5', '-1', 'ten']) {
    const out = ownSelection('per_variant', bad, '');
    assert.equal(out.value, undefined, bad);
    assert.match(String(out.problem), /whole number from 1 to 1000/);
  }
});

test('listed case ids: split on commas, spaces or lines, each once ignoring case, in order', () => {
  assert.deepEqual(parseCaseIds('C-01, c-01\nC-02;C-03  C-02'), ['C-01', 'C-02', 'C-03']);
  assert.deepEqual(ownSelection('case_ids', '', 'C-02\nC-01'), { value: { case_ids: ['C-02', 'C-01'] }, problem: null });
  assert.equal(ownSelection('case_ids', '', ' \n ').problem, 'List at least one case id');
  const many = Array.from({ length: 2001 }, (_, i) => `C-${i}`).join('\n');
  assert.equal(ownSelection('case_ids', '', many).problem, 'List at most 2000 case ids');
});

test('the selection in words matches the API checklist', () => {
  assert.equal(ownSelectionLabel(null), 'every case each task brings');
  assert.equal(ownSelectionLabel({ per_variant: 1 }), 'the first 1 case of each variation');
  assert.equal(ownSelectionLabel({ per_variant: 10 }), 'the first 10 cases of each variation');
  assert.equal(ownSelectionLabel({ case_ids: ['C-01'] }), '1 listed case');
  assert.equal(ownSelectionLabel({ case_ids: ['C-01', 'C-02'] }), '2 listed cases');
});
