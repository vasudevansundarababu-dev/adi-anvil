// D-082: a live-call action is queued as a job (POST /actions answers at once) and followed (GET /actions/{id}) until
// done (its result, with a link) or failed (the server's message and code). A second start of the same open action
// follows the open job. Run: node --test apps/web/tests/actions.test.mts
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

(globalThis as any).document = { cookie: 'anvil_csrf=t' };
const { startAction, followAction, onActivity, GymApiError } = await import('../src/components/rlgym/api.ts');

type Call = { method: string; url: string; body?: any };
let calls: Call[] = [];
let states: any[] = [];
let started: any = null;
(globalThis as any).fetch = async (url: string, init: any = {}) => {
  const method = init.method ?? 'GET';
  calls.push({ method, url, body: init.body && JSON.parse(init.body) });
  if (method === 'POST') return new Response(JSON.stringify({ data: started }), { status: 202 });
  const next = states.length > 1 ? states.shift() : states[0];
  return new Response(JSON.stringify({ data: next }));
};
const events: any[] = [];
onActivity((e: any) => events.push(e));

beforeEach(() => {
  calls = [];
  events.length = 0;
});

const job = (over: any = {}) => ({
  id: 'aj-1',
  kind: 'rescore',
  subject: 'run-0248',
  label: 'Re-score',
  state: 'queued',
  ...over,
});

test('a re-score is queued, followed, and ends done with a link to its pass', async () => {
  started = job();
  states = [
    job({ state: 'running' }),
    job({ state: 'done', result: { run_id: 'run-0248', pass: 3 }, href: '/gym/runs/run-0248/report' }),
  ];
  const out = await startAction('ws', 'rescore', 'run-0248', { reason: 'r' }, { pollMs: 1 });
  assert.deepEqual(out, { run_id: 'run-0248', pass: 3 });
  assert.equal(calls[0].method, 'POST');
  assert.match(calls[0].url, /\/workspaces\/ws\/actions$/);
  assert.deepEqual(calls[0].body, { kind: 'rescore', subject: 'run-0248', params: { reason: 'r' } });
  assert.ok(calls.slice(1).every((c) => c.method === 'GET' && c.url.endsWith('/actions/aj-1')));
  const phases = events.map((e) => e.phase);
  assert.equal(phases[0], 'busy');
  assert.equal(phases.at(-1), 'done');
  assert.equal(events.at(-1).href, '/gym/runs/run-0248/report');
  assert.equal(events.at(-1).label, 'Re-score run-0248');
});

test("a failed job rejects with the server's message and code", async () => {
  started = job();
  states = [job({ state: 'failed', error: 'Only a finished run can be re-scored', error_code: 'CONFLICT' })];
  await assert.rejects(startAction('ws', 'rescore', 'run-0248', {}, { pollMs: 1 }), (e: any) => {
    assert.ok(e instanceof GymApiError);
    assert.equal(e.error.code, 'CONFLICT');
    assert.equal(e.message, 'Only a finished run can be re-scored');
    return true;
  });
  assert.equal(events.at(-1).phase, 'error');
});

test('a second start of an open action follows that job and says so', async () => {
  started = job({ state: 'running', already_open: true });
  states = [job({ state: 'done', result: { pass: 3 }, href: '/gym/runs/run-0248/report' })];
  await startAction('ws', 'rescore', 'run-0248', {}, { pollMs: 1 });
  assert.match(events[0].label, /already running/);
});

test('a job already being followed is not followed twice (a reload, two buttons)', async () => {
  states = [job({ state: 'running' }), job({ state: 'done', result: {} })];
  const a = followAction('ws', job({ id: 'aj-9', state: 'running' }), { pollMs: 1 });
  const b = followAction('ws', job({ id: 'aj-9', state: 'running' }), { pollMs: 1 });
  assert.equal(a, b);
  await a;
  assert.equal(events.filter((e) => e.phase === 'busy').length, 1);
});

test('a poll that gets no answer keeps following instead of failing the action', async () => {
  started = job({ id: 'aj-2' });
  let n = 0;
  (globalThis as any).fetch = async (url: string, init: any = {}) => {
    if ((init.method ?? 'GET') === 'POST') return new Response(JSON.stringify({ data: started }), { status: 202 });
    n += 1;
    if (n === 1) return new Response('Bad Gateway', { status: 502 });
    return new Response(JSON.stringify({ data: job({ id: 'aj-2', state: 'done', result: { ok: true } }) }));
  };
  assert.deepEqual(await startAction('ws', 'rescore', 'run-1', {}, { pollMs: 1 }), { ok: true });
});

test('a server error while following (a 500 with JSON) keeps following; the job decides the outcome', async () => {
  started = job({ id: 'aj-3' });
  let n = 0;
  (globalThis as any).fetch = async (url: string, init: any = {}) => {
    if ((init.method ?? 'GET') === 'POST') return new Response(JSON.stringify({ data: started }), { status: 202 });
    n += 1;
    if (n <= 2)
      return new Response(JSON.stringify({ error: { code: 'internal_error', message: 'Unexpected server error' } }), {
        status: 500,
      });
    return new Response(JSON.stringify({ data: job({ id: 'aj-3', state: 'done', result: { pass: 3 } }) }));
  };
  assert.deepEqual(await startAction('ws', 'rescore', 'run-3', {}, { pollMs: 1 }), { pass: 3 });
});

test('following gives up after many failed polls and says to reload, not that the action failed', async () => {
  started = job({ id: 'aj-4' });
  (globalThis as any).fetch = async (url: string, init: any = {}) => {
    if ((init.method ?? 'GET') === 'POST') return new Response(JSON.stringify({ data: started }), { status: 202 });
    return new Response('Bad Gateway', { status: 502 });
  };
  await assert.rejects(startAction('ws', 'rescore', 'run-4', {}, { pollMs: 1 }), (e: any) => {
    assert.equal(e.error.code, 'LOST_TRACK');
    assert.match(e.message, /reload/);
    return true;
  });
});
