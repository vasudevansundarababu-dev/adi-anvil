// Page help text (owner, 26 Nov 2026: "recheck every page help text ... I want to make it easy for them").
// Run: node --test apps/web/tests/help.test.mts
// Every screen has help; every term says what it is, why it matters and what to do; the stale lines found in the
// audit stay fixed.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const { HELP } = await import('../src/components/rlgym/helpText.ts');
const dir = new URL('../src/components/rlgym/', import.meta.url);
const src = (f: string) => readFileSync(new URL(f, dir), 'utf8');

const SCREENS = [
  'home',
  'projects',
  'project-tasks',
  'project-selection-rules',
  'project-suites',
  'project-runs',
  'project-exports',
  'runs',
  'run-new',
  'run-compare',
  'run-overview',
  'run-report',
  'run-episodes',
  'run-sme',
  'run-verification',
  'admin-models',
  'admin-model-sets',
  'admin-keys',
  'admin-live',
  'admin-environments',
  'admin-evaluators',
  'admin-templates',
  'admin-users',
];

test('every screen has help with a purpose and at least one term', () => {
  assert.deepEqual(Object.keys(HELP).sort(), [...SCREENS].sort());
  for (const [page, h] of Object.entries<any>(HELP)) {
    assert.ok(h.title && h.does.length > 20, page);
    assert.ok(h.terms.length >= 1, page);
  }
});

test('every term says what it is, why it matters and what to do next', () => {
  for (const [page, h] of Object.entries<any>(HELP)) {
    for (const t of h.terms) {
      for (const k of ['what', 'why', 'next'])
        assert.ok(String(t[k] ?? '').length > 10, `${page} · ${t.term} · ${k}`);
    }
  }
});

test('the terms the owner named are explained', () => {
  const all = JSON.stringify(HELP);
  for (const term of [
    'Live approval',
    'Uses (agent, judge, generator, probe, key_test)',
    'Per-run cap',
    'Test now',
    'Re-score',
    'Judge disagreement',
    'Blocked',
    'Refusal',
    'Sealed',
    'Uptime metering',
    'Wake',
  ]) {
    assert.ok(all.includes(term), term);
  }
});

test('every screen mounts its help', () => {
  const mounted = ['Home.tsx', 'Projects.tsx', 'Runs.tsx', 'Admin.tsx', 'Models.tsx']
    .map(src)
    .join('\n');
  for (const page of SCREENS)
    assert.ok(mounted.includes(`'${page}'`) || mounted.includes(`"${page}"`), page);
});

test('stale lines found in the audit stay fixed', () => {
  assert.ok(!src('Runs.tsx').includes('work\n              package 2.9'));
  assert.ok(!src('Admin.tsx').includes('Runs arrive with work package 2.7'));
  assert.ok(!src('Admin.tsx').includes('(local stub)'));
  assert.ok(!src('Live.tsx').includes('time since the episode&rsquo;s previous call'));
  assert.ok(!src('Models.tsx').includes('A TGI endpoint serving the pinned revision'));
});
