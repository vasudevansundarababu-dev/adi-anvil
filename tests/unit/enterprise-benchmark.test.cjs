const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { createRequire } = require('node:module');
const { resolve } = require('node:path');
const { test } = require('node:test');

const requireWeb = createRequire(resolve('apps/web/package.json'));
const React = requireWeb('react');
const { renderToStaticMarkup } = requireWeb('react-dom/server');
const ts = requireWeb('typescript');

function component() {
  const path = 'apps/web/src/components/rlgym/EnterpriseBenchmark.tsx';
  const source = readFileSync(path, 'utf8');
  const code = ts.transpileModule(source, {
    compilerOptions: {
      jsx: ts.JsxEmit.ReactJSX,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
    fileName: path,
  }).outputText;
  const compiled = { exports: {} };
  new Function('require', 'exports', 'module', code)(requireWeb, compiled.exports, compiled);
  return compiled.exports;
}

test('REQ-RP2 web shows the common enterprise chart data and unavailable states in report order', () => {
  const names = [{ system_id: 'm', name: 'Test partner', version: 1 }];
  const figures = [
    {
      id: '1',
      title: 'Reliability',
      kind: 'grouped_bar',
      status: 'measured',
      series: [{ id: 'm', label: 'Model', points: [{ x: 'Pass^4', y: 78 }] }],
    },
    {
      id: '6A',
      title: 'Scaffold gain',
      kind: 'stacked_bar',
      status: 'not_run',
      reason: 'No minimal harness',
      series: [],
    },
  ];
  const view = {
    schema_version: 'adi.enterprise-presentation.v1',
    models: names,
    executive: {
      k: 4,
      pass_sla_pct: 70,
      pvr_sla_pct: 1,
      leaders: [{ system_id: 'm', pass_pct: 78, pvr_pct: 0 }],
      top_failure_causes: [{ code: 'proof', label: 'Missing proof', count: 3, share_pct: 60 }],
      approval_notes: ['SME sign-off delegated; independent SME review pending'],
    },
    pillars: [
      {
        id: 'A',
        title: 'Task reliability',
        rows: [
          {
            id: 'E01',
            label: 'Pass@1',
            unit: '%',
            target: null,
            cells: {
              m: {
                status: 'measured',
                value: 78,
                denominator: 50,
                numerator: 39,
                reason: 'Qualified fixture observations',
              },
            },
          },
        ],
      },
    ],
    figures,
    use_case_slices: { status: 'unavailable', reason: 'No pinned run set', rows: [] },
  };
  const html = renderToStaticMarkup(
    React.createElement(component().EnterpriseBenchmark, { data: view }),
  );
  const sequence = [
    'Executive summary',
    'Unified scorecard',
    'Figure 1.',
    'Figure 6A.',
    'Use-case comparison',
  ];
  const positions = sequence.map((title) => html.indexOf(title));
  assert.deepEqual(
    positions,
    [...positions].sort((a, b) => a - b),
  );
  assert.ok(positions.every((position) => position >= 0));
  assert.match(html, /role="img"[^>]*aria-label="Reliability"/);
  assert.match(html, /Missing proof/);
  assert.match(html, /60%/);
  assert.match(html, /Qualified fixture observations/);
  assert.match(html, /independent SME review pending/);
  assert.match(html, /Not run/);
  assert.match(html, /No minimal harness/);
  assert.match(html, /No pinned run set/);
  assert.equal((html.match(/<svg/g) || []).length, 1);
});

test('REQ-RP4 pilot comparison preserves the exact source and approved chart rollup', () => {
  const receipt = {
    view: {
      schema_version: 'adi.pilot-rollup.v1',
      attempts: 4,
      synthetic_control: true,
      models: [{ system_id: 'm', name: 'Test model', version: 1 }],
      sources: [
        { run_id: 'run-001', manifest_sha256: 'a'.repeat(64), view_sha256: 'b'.repeat(64) },
      ],
      figures: [
        {
          id: '3',
          title: 'Capability scatter',
          status: 'unavailable',
          kind: 'scatter',
          reason: 'Too few paired observations',
          series: [],
        },
      ],
      use_case_slices: {
        status: 'measured',
        rows: [
          {
            use_case: 'AML UC1',
            cases: 16,
            leader: 'm',
            capability: 'Correction',
            pass_pct: 75,
            pvr_pct: 0,
            average_cost_usd: null,
          },
        ],
      },
    },
    view_sha256: 'c'.repeat(64),
  };
  const html = renderToStaticMarkup(
    React.createElement(component().EnterprisePilotComparison, { receipt }),
  );
  assert.match(html, /Scripted fixture evidence/);
  assert.match(html, /Too few paired observations/);
  assert.match(html, /AML UC1/);
  assert.match(html, /75%/);
  assert.match(html, /Test model/);
  assert.ok(html.includes(receipt.view_sha256));
  assert.ok(html.includes(receipt.view.sources[0].manifest_sha256));
  assert.doesNotMatch(html, /0 USD/);
});
