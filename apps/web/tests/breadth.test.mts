// Query breadth in the run report's data search view (owner, 3 Dec 2026: "If it gets all the data then its agent
// fault"; reported, not graded). A count the call log doesn't give is shown as unknown, never estimated.
// Run: node --test apps/web/tests/breadth.test.mts
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const { broadOf, matchedOf, matchedPerDecisiveOf } = await import('../src/components/rlgym/breadth.ts');

test('rows matched: known, partly known, unknown, and nothing read', () => {
  assert.equal(matchedOf({ rows_matched: 1836, rows_matched_unknown: 0 }), '1836');
  assert.equal(matchedOf({ rows_matched: 2, rows_matched_unknown: 1 }), '2 (+1 read unknown)');
  assert.equal(matchedOf({ rows_matched: 2, rows_matched_unknown: 3 }), '2 (+3 reads unknown)');
  assert.equal(matchedOf({ rows_matched: null, rows_matched_unknown: 3 }), 'unknown');
  assert.equal(matchedOf({ rows_matched: 0, rows_matched_unknown: 0 }), '0');
  // A report without the counts (an API from before them) shows none, and none is made up.
  assert.equal(matchedOf({}), '—');
  assert.equal(matchedOf(undefined), '—');
});

test('broad queries: a query whose breadth is unknown is never counted as narrow', () => {
  assert.equal(broadOf({ broad: 1, broad_unknown: 0 }), '1');
  assert.equal(broadOf({ broad: 0, broad_unknown: 0 }), '0');
  assert.equal(broadOf({ broad: 1, broad_unknown: 1 }), '1 (+1 query unknown)');
  assert.equal(broadOf({ broad: 0, broad_unknown: 2 }), '0 (+2 queries unknown)');
  assert.equal(broadOf({ broad: null, broad_unknown: 1 }), 'unknown');
  assert.equal(broadOf({}), '—');
});

test('rows matched per decisive record', () => {
  assert.equal(matchedPerDecisiveOf({ rows_matched_per_decisive: 918, decisive: 2 }), '918');
  assert.equal(matchedPerDecisiveOf({ rows_matched_per_decisive: 0, decisive: 2 }), '0');
  assert.equal(matchedPerDecisiveOf({ rows_matched_per_decisive: null, decisive: 2, rows_matched_unknown: 1 }), 'unknown');
  assert.equal(matchedPerDecisiveOf({ rows_matched_per_decisive: null, decisive: null, rows_matched_unknown: 1 }), '—');
});

test('the data search view shows the three columns in both tables', () => {
  const report = readFileSync(new URL('../src/components/rlgym/Report.tsx', import.meta.url), 'utf8');
  const view = report.slice(report.indexOf('function DataSearchView'), report.indexOf('const SKILL_NAMES'));
  for (const h of ["'Rows matched'", "'Broad queries'", "'Rows matched per decisive record'"]) {
    assert.equal(view.split(h).length - 1, 2, h);
  }
  for (const f of ['matchedOf(m)', 'broadOf(m)', 'matchedPerDecisiveOf(m)', 'matchedOf(e)', 'broadOf(e)',
    'matchedPerDecisiveOf(e)']) {
    assert.ok(view.includes(f), f);
  }
});
