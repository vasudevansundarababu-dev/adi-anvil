// D-221 (owner, 2 Dec 2026): the model form checks its numbers before it saves. An empty or unreadable number box (a
// browser's number box reads "10,000" as empty) is named here, in the form, and nothing is sent; before, the save went
// out, the API refused it ("max_output_tokens must be a number ≥ 1") and the page logged a console error. The rules are
// the API's own (systems/service.py), so the form never refuses what the API accepts; the API still checks them.
export type ModelNumbers = {
  temperature: string;
  maxTokens: string;
  timeout: string;
  maxObs: string;
  rpm: string;
  spend: string;
};

type Rule = {
  key: keyof ModelNumbers;
  label: string;
  min: number;
  above?: boolean;
  optional?: boolean;
};

const RULES: Rule[] = [
  { key: 'temperature', label: 'Temperature', min: 0, optional: true },
  { key: 'maxTokens', label: 'Max output tokens', min: 1 },
  { key: 'timeout', label: 'Timeout per call (s)', min: 1 },
  { key: 'maxObs', label: 'Max observation characters', min: 1000, optional: true },
  { key: 'rpm', label: 'Rate limit (rpm)', min: 0, above: true },
  { key: 'spend', label: 'Spend per episode ($)', min: 0, above: true },
];

/** The first number the form can't save, in the form's own words; null when every number is fine. */
export function numberProblem(values: ModelNumbers): string | null {
  for (const r of RULES) {
    const raw = String(values[r.key] ?? '').trim();
    if (raw === '' && r.optional) continue;
    const n = Number(raw);
    const fine = raw !== '' && Number.isFinite(n) && (r.above ? n > r.min : n >= r.min);
    if (!fine)
      return `${r.label} needs a number ${r.above ? 'above' : 'of at least'} ${r.min}${
        r.optional ? ', or leave it empty' : ''
      } (digits only, no commas or spaces).`;
  }
  return null;
}

// Owner, 3 Dec 2026: a Together model is served serverless (api.together.xyz) or on a dedicated endpoint, which answers
// only at Together's dedicated inference host (api-inference.together.ai). The API keeps both URLs fixed; the form sends
// only "dedicated", so a serverless model's settings, and its config hash, stay as they were.
export function hostedServing(
  provider: string,
  endpoint: string,
): { mode: 'hosted_api'; endpoint: 'dedicated' } | undefined {
  return provider === 'together' && endpoint === 'dedicated'
    ? { mode: 'hosted_api', endpoint: 'dedicated' }
    : undefined;
}
