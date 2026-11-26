// D-079 and the "JSON not valid" error (26 Nov 2026). Run: node --test apps/web/tests/api.test.mts
// The owner clicked Re-score; the dev proxy cut the 70 s request at 30 s and answered a plain-text 500. The client
// called JSON.parse on it and showed "... is not valid JSON". A write must never surface a raw parse error, every
// write reports busy → done/error, and a retry after an ambiguous failure reuses its Idempotency-Key.
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

(globalThis as any).document = { cookie: 'anvil_csrf=t' };
const api = await import('../src/components/rlgym/api.ts');
const { GymApiError, get, send, onActivity } = api;

let calls: { url: string; init: any }[] = [];
let answer: () => Promise<Response> = async () => new Response('{}');
(globalThis as any).fetch = async (url: string, init: any) => {
  calls.push({ url, init });
  return answer();
};
const events: any[] = [];
onActivity((e: any) => events.push(e));

beforeEach(() => {
  calls = [];
  events.length = 0;
});

test('a plain-text 500 (proxy cut the request) is a readable GymApiError, not a SyntaxError', async () => {
  answer = async () => new Response('Internal Server Error', { status: 500, statusText: 'Internal Server Error' });
  await assert.rejects(get('/x'), (e: any) => {
    assert.ok(e instanceof GymApiError, `got ${e?.constructor?.name}: ${e?.message}`);
    assert.equal(e.error.code, 'NO_ANSWER');
    assert.equal(e.error.status, 500);
    assert.doesNotMatch(e.message, /JSON/);
    return true;
  });
});

test('a write with no readable answer says it may still have finished', async () => {
  answer = async () => new Response('', { status: 504 });
  await assert.rejects(send('POST', '/w/runs/run-1/rescore', {}), (e: any) => {
    assert.equal(e.error.code, 'NO_ANSWER');
    assert.match(e.message, /may still have finished/);
    return true;
  });
});

test('a network failure is a readable GymApiError', async () => {
  answer = async () => {
    throw new TypeError('Failed to fetch');
  };
  await assert.rejects(send('POST', '/w/a', {}), (e: any) => e instanceof GymApiError && e.error.code === 'NO_ANSWER');
});

test("the server's own error message is kept", async () => {
  answer = async () =>
    new Response(JSON.stringify({ error: { code: 'CONFLICT', message: 'Only a finished run can be re-scored' } }), {
      status: 409,
    });
  await assert.rejects(send('POST', '/w/b', {}), (e: any) => e.message === 'Only a finished run can be re-scored');
});

test('a retry after an ambiguous failure reuses the Idempotency-Key; a new request after success does not', async () => {
  answer = async () => new Response('Internal Server Error', { status: 500 });
  await assert.rejects(send('POST', '/w/runs/run-2/rescore', { reason: 'r' }));
  answer = async () => new Response(JSON.stringify({ data: { id: 'run-2' } }));
  await send('POST', '/w/runs/run-2/rescore', { reason: 'r' });
  const [k1, k2] = calls.map((c) => c.init.headers['Idempotency-Key']);
  assert.equal(k1, k2);
  await send('POST', '/w/runs/run-2/rescore', { reason: 'r' });
  assert.notEqual(calls[2].init.headers['Idempotency-Key'], k2);
});

test('a definite server error does not pin the key', async () => {
  answer = async () => new Response(JSON.stringify({ error: { code: 'CONFLICT', message: 'no' } }), { status: 409 });
  await assert.rejects(send('POST', '/w/c', {}));
  await assert.rejects(send('POST', '/w/c', {}));
  assert.notEqual(calls[0].init.headers['Idempotency-Key'], calls[1].init.headers['Idempotency-Key']);
});

test('every write reports busy, then done with its data, or the error', async () => {
  answer = async () => new Response(JSON.stringify({ data: { id: 'run-0248' } }));
  await send('POST', '/w/runs/run-0248/rescore', {});
  assert.deepEqual(
    events.map((e) => e.phase),
    ['busy', 'done'],
  );
  assert.equal(events[1].data.id, 'run-0248');
  assert.equal(events[0].id, events[1].id);
  answer = async () => new Response('x', { status: 502 });
  await assert.rejects(send('POST', '/w/runs/run-0248/rescore', {}));
  assert.equal(events[3].phase, 'error');
  assert.equal(events[3].error.code, 'NO_ANSWER');
});

test('a quiet write (a check, not an action) reports nothing', async () => {
  answer = async () => new Response(JSON.stringify({ data: {} }));
  await send('POST', '/w/runs/admission-check', {}, undefined, { quiet: true });
  assert.equal(events.length, 0);
});
