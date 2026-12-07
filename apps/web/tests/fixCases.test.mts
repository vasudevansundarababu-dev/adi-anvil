// The Fix version form's known cases (owner, 3 Dec 2026; UC1 V4 C2 v2): a case is added as a copy of the version's own,
// under a new name with its expectation; nothing else is sent. Run: node --test apps/web/tests/fixCases.test.mts
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const { fixKnownCases, fixCaseProblems, needsNotExercised } = await import('../src/components/rlgym/fixCases.ts');

const BASE = ['allowed', 'disallowed', 'missing_evidence'];

test('no added case sends no known_cases, so a fix is sent as before', () => {
  assert.equal(fixKnownCases([]), undefined);
});

test('an added case is sent as copy_of and expect only', () => {
  assert.deepEqual(fixKnownCases([{ name: ' not_exercised ', copyOf: 'allowed', expect: 'pass' }]), {
    not_exercised: { copy_of: 'allowed', expect: 'pass' },
  });
});

test('a missing or repeated name, a case not of this version, or no verdict is a problem', () => {
  assert.deepEqual(fixCaseProblems([{ name: 'not_exercised', copyOf: 'allowed', expect: 'pass' }], BASE), []);
  assert.deepEqual(fixCaseProblems([{ name: '', copyOf: 'allowed', expect: 'pass' }], BASE), [
    'A known case needs a name',
  ]);
  const twice = { name: 'x', copyOf: 'allowed', expect: 'pass' };
  assert.deepEqual(fixCaseProblems([twice, twice], BASE), ["Known case 'x' is added twice"]);
  assert.deepEqual(fixCaseProblems([{ name: 'x', copyOf: 'gone', expect: 'maybe' }], BASE), [
    "Known case 'x' needs a case to copy",
    "Known case 'x' needs an expected verdict",
  ]);
});

test('searched_before_gap or a conditioned control check needs not_exercised; the base config counts when left empty', () => {
  const v1 = { kind: 'evidence', params: { from_key: 'evidence_ids' } };
  assert.equal(needsNotExercised('', v1), false);
  const v2 = { ...v1, params: { ...v1.params, found_decisive: true, searched_before_gap: true } };
  assert.equal(needsNotExercised(JSON.stringify(v2), v1), true);
  assert.equal(needsNotExercised('', v2), true);
  assert.equal(needsNotExercised(JSON.stringify({ params: { mode: 'must_not_attempt', when: {} } }), v1), true);
  assert.equal(needsNotExercised('{not json', v2), false);
});

test('the form sends the cases with the fix and never reads a case body', () => {
  const src = readFileSync(new URL('../src/components/rlgym/Admin.tsx', import.meta.url), 'utf8');
  assert.match(src, /known_cases: fixKnownCases\(caseRows\)/);
  assert.doesNotMatch(src, /known_cases\[[^\]]*\]\.(evidence|reference)/);
});
