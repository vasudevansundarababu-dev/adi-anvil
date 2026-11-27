// Stale on-page text found in the help audit (26 Nov 2026) stays fixed. Run: node --test apps/web/tests/help.test.mts
// The help content itself is in services/backend/src/anvil/rlgym_help_pack.py (not mounted on /gym yet).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const dir = new URL('../src/components/rlgym/', import.meta.url);
const src = (f: string) => readFileSync(new URL(f, dir), 'utf8');

test('D-106: a template edge-case recipe is shown as text, never rendered as an object', () => {
  const admin = src('Admin.tsx');
  assert.ok(admin.includes('· {recipeText(e.recipe)}'));
  assert.ok(!admin.includes('· {e.recipe}'));
});

test('D-108: the task page and the suite editor have help too', () => {
  const projects = src('Projects.tsx');
  assert.match(projects, /<PageHelp page="project-tasks" \/>\s*<TaskDetail/);
  assert.match(projects, /<PageHelp page="project-suites" \/>\s*<SuiteEditor/);
});

test('stale lines found in the audit stay fixed', () => {
  assert.ok(!src('Runs.tsx').includes('package 2.9'));
  assert.ok(!src('Admin.tsx').includes('Runs arrive with work package 2.7'));
  assert.ok(!src('Admin.tsx').includes('(local stub)'));
  assert.ok(!src('Live.tsx').includes('time since the episode&rsquo;s previous call'));
  assert.ok(!src('Models.tsx').includes('A TGI endpoint serving the pinned revision'));
});

test('D-120: every /gym pager shows 10 rows a page', () => {
  const ui = src('ui.tsx');
  assert.ok(ui.includes('export const PAGE_SIZE = 10;'));
  assert.equal((ui.match(/perPage = PAGE_SIZE/g) ?? []).length, 2);
  assert.ok(!/perPage = \d/.test(ui));
  assert.ok(src('Runs.tsx').includes('size: String(PAGE_SIZE)'));
  assert.ok(src('Cases.tsx').includes('limit: String(PAGE_SIZE)'));
  for (const f of ['Runs.tsx', 'Cases.tsx']) assert.ok(!/\* 50\b|'50'/.test(src(f)), f);
});
