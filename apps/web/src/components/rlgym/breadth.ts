// Query breadth (owner, 3 Dec 2026: "If it gets all the data then its agent fault"; reported, not graded, no threshold).
// From the environment's call log, never shown to the agent: the rows the reads' SQL or filters matched in all (each read
// once), and the queries that matched more rows than they returned (cut at the row cap). A count the call log doesn't
// give (an older environment, or one the engine's time limit cut) is shown as unknown, never estimated.
export type Breadth = {
  rows_matched?: number | null;
  rows_matched_unknown?: number | null;
  rows_matched_per_decisive?: number | null;
  broad?: number | null;
  broad_unknown?: number | null;
  decisive?: number | null;
};

function known(n: number | null | undefined, unknown: number, what: [string, string]): string {
  if (n === null || n === undefined) return unknown > 0 ? 'unknown' : '—';
  return unknown > 0 ? `${n} (+${unknown} ${unknown === 1 ? what[0] : what[1]} unknown)` : `${n}`;
}

// Rows matched: "1834", "1834 (+1 read unknown)" when some reads don't say, "unknown" when none does.
export function matchedOf(x: Breadth | null | undefined): string {
  return known(x?.rows_matched, x?.rows_matched_unknown ?? 0, ['read', 'reads']);
}

// Broad queries: "1", "1 (+2 queries unknown)", "unknown" when no query's breadth is known.
export function broadOf(x: Breadth | null | undefined): string {
  return known(x?.broad, x?.broad_unknown ?? 0, ['query', 'queries']);
}

// Rows matched per decisive record: unknown when the key names decisive records and a read doesn't say what it matched;
// — when the key names none.
export function matchedPerDecisiveOf(x: Breadth | null | undefined): string {
  const v = x?.rows_matched_per_decisive;
  if (v !== null && v !== undefined) return `${v}`;
  return (x?.decisive ?? 0) > 0 && (x?.rows_matched_unknown ?? 0) > 0 ? 'unknown' : '—';
}
