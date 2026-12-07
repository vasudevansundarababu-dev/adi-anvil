// E-023 (owner, 2 Dec 2026: "a task is the job and the cases are the queue"): a suite whose tasks bring their own
// cases can run only some of them, for a pilot. The selection is either the first N cases of each variation, in
// Authoring's order, or listed case ids. The API applies the same rules (runs/sampling.py).

export type OwnMode = 'all' | 'per_variant' | 'case_ids' | 'ordered_case_ids';

export const PER_VARIANT_MAX = 1000;
export const CASE_IDS_MAX = 2000;

export function ownModeOf(sel: any): OwnMode {
  if (sel && typeof sel.per_variant === 'number') return 'per_variant';
  if (sel && Array.isArray(sel.case_ids)) return 'case_ids';
  if (sel && Array.isArray(sel.ordered_case_ids)) return 'ordered_case_ids';
  return 'all';
}

// Case ids typed or pasted: separated by commas, spaces or new lines, each kept once (ignoring case), in order.
export function parseCaseIds(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of text.split(/[\s,;]+/)) {
    const id = raw.trim();
    if (!id || seen.has(id.toLowerCase())) continue;
    seen.add(id.toLowerCase());
    out.push(id);
  }
  return out;
}

// The data plan's `own_cases` for the chosen mode: null for every case, or the reason it can't be sent.
export function ownSelection(
  mode: OwnMode,
  perVariant: string,
  ids: string,
): { value: any; problem: string | null } {
  if (mode === 'all') return { value: null, problem: null };
  if (mode === 'per_variant') {
    const text = perVariant.trim();
    const n = Number(text);
    if (!/^\d+$/.test(text) || n < 1 || n > PER_VARIANT_MAX) {
      return {
        value: undefined,
        problem: `Cases per variation is a whole number from 1 to ${PER_VARIANT_MAX}`,
      };
    }
    return { value: { per_variant: n }, problem: null };
  }
  const ordered = mode === 'ordered_case_ids';
  const list = ordered ? ids.split(/[\s,;]+/).filter(Boolean) : parseCaseIds(ids);
  if (list.length === 0) return { value: undefined, problem: 'List at least one case id' };
  if (list.length > CASE_IDS_MAX)
    return { value: undefined, problem: `List at most ${CASE_IDS_MAX} case ids` };
  if (ordered && new Set(list.map((id) => id.toLowerCase())).size !== list.length) {
    return { value: undefined, problem: 'List each case id once (ignoring case)' };
  }
  return { value: { [mode]: list }, problem: null };
}

// The selection in words (the API's checklist says the same).
export function ownSelectionLabel(sel: any): string {
  const mode = ownModeOf(sel);
  if (mode === 'per_variant') {
    const n = sel.per_variant;
    return `the first ${n} case${n === 1 ? '' : 's'} of each variation`;
  }
  if (mode === 'case_ids') {
    const n = sel.case_ids.length;
    return `${n} listed case${n === 1 ? '' : 's'}`;
  }
  if (mode === 'ordered_case_ids') return `${sel.ordered_case_ids.length} cases in listed order`;
  return 'every case each task brings';
}
