// Known cases on the Fix version form (owner, 3 Dec 2026; UC1 V4 C2 v2). A fix adds a case by copying one of the
// version's own cases under a new name with its expected verdict. The server makes the copy, so a case's evidence and
// reference never reach the browser: the page knows only each case's name and expectation.

export type FixCaseRow = { name: string; copyOf: string; expect: string };

export const NOT_EXERCISED = 'not_exercised';
export const VERDICTS = ['pass', 'fail', 'blocked', 'partial', 'not_applicable'];

/** The body's known_cases: undefined when none are added, so a fix without cases is sent exactly as before. */
export function fixKnownCases(rows: FixCaseRow[]) {
  if (!rows.length) return undefined;
  return Object.fromEntries(
    rows.map((r) => [r.name.trim(), { copy_of: r.copyOf, expect: r.expect }]),
  );
}

/** What stops the rows from being sent: a name missing or repeated, or no case to copy. */
export function fixCaseProblems(rows: FixCaseRow[], baseNames: string[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const r of rows) {
    const name = r.name.trim();
    if (!name) out.push('A known case needs a name');
    else if (seen.has(name)) out.push(`Known case '${name}' is added twice`);
    seen.add(name);
    if (!baseNames.includes(r.copyOf)) out.push(`Known case '${name || '?'}' needs a case to copy`);
    if (!VERDICTS.includes(r.expect))
      out.push(`Known case '${name || '?'}' needs an expected verdict`);
  }
  return out;
}

/** A1 §3 / E-032: a check with a condition, or an evidence check with searched_before_gap, needs 'not_exercised'. */
export function needsNotExercised(configText: string, baseConfig: any): boolean {
  let cfg = baseConfig;
  if (configText.trim()) {
    try {
      cfg = JSON.parse(configText);
    } catch {
      return false;
    }
  }
  const params = cfg?.params ?? {};
  return (
    params.searched_before_gap === true || (params.mode !== undefined && params.when !== undefined)
  );
}
