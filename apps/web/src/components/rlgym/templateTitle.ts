// D-219 (owner, 2 Dec 2026): an evaluator configuration names its own source template version, by the title its
// activation gives it (e.g. "AML UC1 · Alert Triage (L1) · US-A2 V1"), never a fixed "Golden KYC". The version is added
// only when the title doesn't already end with it; without an activation the template's key or id stands in.
export type TemplateSource = {
  source_template_name?: string | null;
  source_template_key?: string | null;
  source_template_id?: string | null;
  source_template_version?: number | string | null;
};

export function templateTitle(row: TemplateSource): string {
  const title = (
    row.source_template_name ||
    row.source_template_key ||
    row.source_template_id ||
    'Template'
  ).trim();
  const v = row.source_template_version;
  if (v === null || v === undefined || String(v) === '') return title;
  return title.endsWith(` V${v}`) ? title : `${title} V${v}`;
}
