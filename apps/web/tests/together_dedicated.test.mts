// Together dedicated endpoints (owner, 3 Dec 2026): the model form chooses a Together model's endpoint, serverless or
// dedicated; the API keeps both hosts fixed. Only "dedicated" is sent, so a serverless model's settings stay as before.
// Run: node --test apps/web/tests/together_dedicated.test.mts
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const { hostedServing } = await import('../src/components/rlgym/modelForm.ts');

test('a Together model sends dedicated only when it is one; no URL is ever sent', () => {
  assert.deepEqual(hostedServing('together', 'dedicated'), { mode: 'hosted_api', endpoint: 'dedicated' });
  assert.equal(hostedServing('together', 'serverless'), undefined);
  assert.equal(hostedServing('groq', 'dedicated'), undefined);
  assert.equal(hostedServing('huggingface', 'dedicated'), undefined);
});

test('the model form offers the choice for Together only and sends it with the model', () => {
  const form = readFileSync(new URL('../src/components/rlgym/Models.tsx', import.meta.url), 'utf8');
  assert.ok(form.includes(": hostedServing(provider, endpointKind),"));
  assert.ok(form.includes("{kind === 'open_weight' && provider === 'together' && ("));
  assert.ok(form.includes('Dedicated endpoint (api-inference.together.ai)'));
  assert.ok(!/https?:\/\/api-inference/.test(form), 'the form never holds a URL to send');
});
