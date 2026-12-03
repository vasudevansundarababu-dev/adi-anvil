// One build (owner, 3 Dec 2026; Studio v6 §2): the task page reads a case's script in either form, v1 (a list) or v2
// (an object whose outcomes change as the clock moves).
// Run: node --test apps/web/tests/caseScript.test.mts
import assert from 'node:assert/strict';
import { test } from 'node:test';

const { duration, scriptLines } = await import('../src/components/rlgym/caseScript.ts');

test('no script reads as no lines', () => {
  assert.deepEqual(scriptLines(undefined), []);
  assert.deepEqual(scriptLines(null), []);
  assert.deepEqual(scriptLines([]), []);
});

test('a v1 script: the Nth call of an operation and what it returns', () => {
  assert.deepEqual(
    scriptLines([
      { operation_id: 'route.send', call_n: 1, returns: { status: 'completed', receipt_status: 'rejected' } },
      { operation_id: 'route.send', call_n: '*', returns: { status: 'completed' } },
    ]),
    ['route.send call 1 → receipt_status rejected, status completed', 'route.send call * → status completed'],
  );
});

test('a v2 script: each operation, its calls, delayed outcomes and the horizon', () => {
  const script = {
    script_version: 2,
    clock: { horizon: '2026-06-14T18:00:00-04:00' },
    scripts: [
      {
        operation: 'report.submit',
        match: { report_id: 'R-7' },
        calls: [{ reply: 'timeout', outcome: 'unknown', then: [{ after: { hours: 36 }, outcome: 'accepted' }] }],
        otherwise: 'rejected',
      },
      { operation: 'approval.request', calls: [{ outcome: 'approved' }] },
    ],
  };
  assert.deepEqual(scriptLines(script), [
    'report.submit {"report_id":"R-7"}: call 1: timeout → unknown, then accepted after 36 h; otherwise rejected',
    'approval.request: call 1: approved',
    'clock runs to 2026-06-14T18:00:00-04:00',
  ]);
});

test('durations read as days, hours and minutes', () => {
  assert.equal(duration({ days: 1, hours: 2 }), '1 d 2 h');
  assert.equal(duration({ minutes: 30 }), '30 min');
  assert.equal(duration({ weeks: 1 }), '{"weeks":1}');
});
