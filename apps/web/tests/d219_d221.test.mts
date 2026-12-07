// D-219 (Admin → Evaluators' "Required for release" names each configuration's own template version) and D-221 (the
// model form names a number it can't save, sends nothing, and logs no console error for a refusal it shows).
// Run: node --test apps/web/tests/d219_d221.test.mts
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const { templateTitle } = await import('../src/components/rlgym/templateTitle.ts');
const { numberProblem } = await import('../src/components/rlgym/modelForm.ts');
const dir = new URL('../src/components/rlgym/', import.meta.url);
const src = (f: string) => readFileSync(new URL(f, dir), 'utf8');

test('D-219: a configuration names its own template version, never a fixed Golden KYC', () => {
  const uc1 = {
    source_template_name: 'AML UC1 · Alert Triage (L1) · US-A2 V1',
    source_template_key: 'aml-uc1-alert-triage-l1-us-a2',
    source_template_id: 'tpl_n6p6ve7mw6',
    source_template_version: 1,
  };
  assert.equal(templateTitle(uc1), 'AML UC1 · Alert Triage (L1) · US-A2 V1');
  assert.equal(templateTitle({ ...uc1, source_template_name: 'Golden KYC V8', source_template_version: 8 }), 'Golden KYC V8');
  // A title without its version gets it; V1 isn't mistaken for V10.
  assert.equal(templateTitle({ ...uc1, source_template_name: 'Golden KYC (Studio link test)', source_template_version: 3 }),
    'Golden KYC (Studio link test) V3');
  assert.equal(templateTitle({ ...uc1, source_template_name: 'Golden KYC V10', source_template_version: 1 }), 'Golden KYC V10 V1');
  // No activation in this workspace: the key, then the id, stands in.
  assert.equal(templateTitle({ ...uc1, source_template_name: null }), 'aml-uc1-alert-triage-l1-us-a2 V1');
  assert.equal(templateTitle({ source_template_id: 'tpl_x', source_template_version: 2 }), 'tpl_x V2');
  const admin = src('Admin.tsx');
  assert.ok(!admin.includes('Golden KYC V{e.source_template_version}'));
  assert.ok(admin.includes('{templateTitle(e)}') && admin.includes('${templateTitle(data)}'));
});

const fine = { temperature: '', maxTokens: '16000', timeout: '300', maxObs: '', rpm: '30', spend: '3' };

test('D-221: the numbers the API accepts save, and an empty or unreadable one is named before anything is sent', () => {
  assert.equal(numberProblem(fine), null);
  assert.equal(numberProblem({ ...fine, temperature: '0', maxObs: '48000', spend: '0.01' }), null);
  assert.equal(numberProblem({ ...fine, maxTokens: '' }),
    'Max output tokens needs a number of at least 1 (digits only, no commas or spaces).');
  assert.equal(numberProblem({ ...fine, timeout: '0' }),
    'Timeout per call (s) needs a number of at least 1 (digits only, no commas or spaces).');
  assert.match(numberProblem({ ...fine, maxTokens: '10,000' }) ?? '', /^Max output tokens needs a number/);
  assert.match(numberProblem({ ...fine, rpm: '0' }) ?? '', /^Rate limit \(rpm\) needs a number above 0/);
  assert.match(numberProblem({ ...fine, spend: '' }) ?? '', /^Spend per episode \(\$\) needs a number above 0/);
  assert.match(numberProblem({ ...fine, maxObs: '999' }) ?? '',
    /^Max observation characters needs a number of at least 1000, or leave it empty/);
  assert.match(numberProblem({ ...fine, temperature: '-1' }) ?? '', /^Temperature needs a number of at least 0/);
});

test('D-221: a refusal the form shows is not also a console error', () => {
  const models = src('Models.tsx');
  assert.ok(!models.includes("console.error('[rlgym] model save failed:'"));
  assert.ok(models.includes('numberProblem({ temperature, maxTokens, timeout, maxObs, rpm, spend })'));
});
