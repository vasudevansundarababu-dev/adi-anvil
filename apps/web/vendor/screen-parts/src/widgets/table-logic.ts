/** The Table's behaviour as plain functions, so each rule can be tested on its own. */
export interface Column {
  id: string;
  label: string;
  searchable?: boolean;
  sortable?: boolean;
  /** Numbers line up on the right and sort as numbers. */
  number?: boolean;
}
export interface Row {
  id: string;
  /** The value of each column, by column id. This is what is searched, sorted and shown. */
  values: Record<string, string | number>;
}
export interface Filter {
  /** The column it filters. */
  columnId: string;
  label: string;
  /** The values that may be picked. */
  options: string[];
}
export interface Sort {
  columnId: string;
  direction: 'ascending' | 'descending';
}

export const PAGE_SIZES = [10, 25, 50] as const;
export type PageSize = (typeof PAGE_SIZES)[number];

const text = (v: string | number | undefined) => (v === undefined ? '' : String(v));

export function searchRows(rows: Row[], columns: Column[], typed: string): Row[] {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return rows;
  const ids = columns.filter((c) => c.searchable).map((c) => c.id);
  return rows.filter((r) => words.every((w) => ids.some((id) => text(r.values[id]).toLowerCase().includes(w))));
}

export function filterRows(rows: Row[], picked: Record<string, string>): Row[] {
  const active = Object.entries(picked).filter(([, v]) => v !== '');
  return active.length ? rows.filter((r) => active.every(([id, v]) => text(r.values[id]) === v)) : rows;
}

export function sortRows(rows: Row[], sort: Sort | null): Row[] {
  if (!sort) return rows;
  const sign = sort.direction === 'ascending' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const [x, y] = [a.values[sort.columnId], b.values[sort.columnId]];
    if (typeof x === 'number' && typeof y === 'number') return (x - y) * sign;
    return text(x).localeCompare(text(y), 'en', { numeric: true, sensitivity: 'base' }) * sign;
  });
}

/** Pressing a column's heading: ascending, then descending, then back to the default order. */
export function nextSort(current: Sort | null, columnId: string): Sort | null {
  if (!current || current.columnId !== columnId) return { columnId, direction: 'ascending' };
  return current.direction === 'ascending' ? { columnId, direction: 'descending' } : null;
}

export function pageRows(rows: Row[], page: number, size: PageSize): Row[] {
  return rows.slice((page - 1) * size, page * size);
}

export const pageCount = (total: number, size: PageSize) => Math.max(1, Math.ceil(total / size));

/** "21 to 30 of 143". */
export function countText(total: number, page: number, size: PageSize): string {
  if (total === 0) return '0 of 0';
  const from = (page - 1) * size + 1;
  return `${from} to ${Math.min(page * size, total)} of ${total}`;
}
