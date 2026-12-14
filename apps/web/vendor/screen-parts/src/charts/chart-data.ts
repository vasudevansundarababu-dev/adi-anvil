import { Refused } from '../controls/control-for';
import { KINDS, type CatalogueSpec, type KindId } from './kinds';
import { checkSeries, isList, isNum, isText, type ListData, type TableData } from './kit';

/**
 * 5.13 Chart. The first five kinds, and the kinds of the Data Visualisation Catalogue the owner added to the widget
 * library on 12 Dec 2026 (charts/kinds). A kind that is in neither list still needs the owner's approval.
 */
export const FIRST_FIVE = ['bars', 'dot_plot', 'scatter', 'stacked_bar', 'heat_map'] as const;
export type FirstFiveKind = (typeof FIRST_FIVE)[number];
export const CHART_KINDS: readonly string[] = [...FIRST_FIVE, ...Object.keys(KINDS)];
export type ChartKind = FirstFiveKind | KindId;
export const MAX_SERIES = 8;

/** Bars, dot plot and stacked bar: rows down the side, one value per row for each series, all on one scale. */
export interface SeriesData {
  rows: string[];
  series: Array<{ name: string; values: number[] }>;
  /** The unit after each value: "%", " cases". */
  unit?: string;
  /** The one scale's ends. Worked out from the values when left out. */
  from?: number;
  to?: number;
}
/** Scatter: two measures against each other, one point per thing. */
export interface ScatterData {
  points: Array<{ name: string; x: number; y: number }>;
  xLabel: string;
  yLabel: string;
  xUnit?: string;
  yUnit?: string;
}
/** Heat map: a grid of rows by columns. A cell with nothing to show is null. */
export interface HeatData {
  rows: string[];
  columns: string[];
  values: Array<Array<number | null>>;
  unit?: string;
  from?: number;
  to?: number;
}

export type FirstFiveSpec =
  | { kind: 'bars' | 'dot_plot' | 'stacked_bar'; title: string; data: SeriesData }
  | { kind: 'scatter'; title: string; data: ScatterData }
  | { kind: 'heat_map'; title: string; data: HeatData };
export type ChartSpec = FirstFiveSpec | CatalogueSpec;
export const isFirstFive = (spec: { kind: string }): spec is FirstFiveSpec => (FIRST_FIVE as readonly string[]).includes(spec.kind);
const kindOf = (kind: string) => (KINDS as Record<string, { name: string; needs: string; check: (d: never) => string | null; table: (d: never) => TableData | ListData; legend?: (d: never) => string[] }>)[kind];

/** Refuses anything that is not one of the five kinds, a chart without a title, and more series than the theme has colours. */
/** What is wrong with the data given to one of the first five kinds, in plain words, or null. */
function firstFiveProblem(kind: string, data: unknown): string | null {
  const d = (data ?? {}) as Record<string, unknown>;
  if (kind === 'bars' || kind === 'dot_plot') return checkSeries(d as unknown as SeriesData);
  if (kind === 'stacked_bar') return checkSeries(d as unknown as SeriesData, { notNegative: true });
  if (kind === 'scatter') {
    if (!isText(d.xLabel) || !isText(d.yLabel)) return 'A scatter needs a name for each of its two measures.';
    if (!isList(d.points) || d.points.length === 0) return 'A scatter needs a list of things, each with a name and its two measures.';
    for (const p of d.points as Array<Record<string, unknown>>) { if (!p || !isText(p.name)) return 'Every point needs a name.'; if (!isNum(p.x) || !isNum(p.y)) return `"${String(p.name)}" needs both measures as numbers.`; }
    return null;
  }
  if (kind === 'heat_map') {
    if (!isList(d.rows) || !isList(d.columns) || !isList(d.values) || d.rows.length === 0 || d.columns.length === 0) return 'A heat map needs its rows, its columns, and a value (or nothing) for every cell.';
    if (!(d.rows as unknown[]).every(isText) || !(d.columns as unknown[]).every(isText)) return 'Every row and column needs a name.';
    if ((d.values as unknown[]).length !== d.rows.length || (d.values as unknown[]).some((r) => !isList(r) || r.length !== (d.columns as unknown[]).length)) return 'A heat map needs one value (or nothing) for every row and column.';
    if ((d.values as unknown[][]).some((r) => r.some((v) => v !== null && !isNum(v)))) return 'A heat map cell holds something that is not a number.';
    if (!(d.values as unknown[][]).flat().some(isNum)) return 'Every cell is empty, so there is nothing to draw.';
    return null;
  }
  return null;
}

export function checkChart(spec: { kind: string; title: string; data: unknown }): void {
  if (!CHART_KINDS.includes(spec.kind)) throw new Refused(`The chart kind "${spec.kind}" is refused: it is not one of the standard chart kinds. A new kind needs the owner's approval.`);
  if (typeof spec.title !== 'string' || !spec.title.trim()) throw new Refused('A chart is refused without a title that says what it shows.');
  const kind = kindOf(spec.kind);
  if (kind) {
    let why: string | null;
    try { why = kind.check(spec.data as never); } catch { why = 'The data is not in the shape this chart needs.'; }
    if (why) throw new Refused(`The chart "${spec.title}" is refused: ${why} What a ${kind.name} needs: ${kind.needs}`);
    return;
  }
  const why = firstFiveProblem(spec.kind, spec.data);
  if (why) throw new Refused(`The chart "${spec.title}" is refused: ${why}`);
  const d = spec.data as { series?: unknown[]; points?: unknown[]; y2?: unknown; secondScale?: unknown };
  if (d.y2 !== undefined || d.secondScale !== undefined) throw new Refused('A chart has one scale, never two.');
  const count = spec.kind === 'scatter' ? d.points?.length ?? 0 : d.series?.length ?? 0;
  if (spec.kind !== 'heat_map' && count > MAX_SERIES) throw new Refused(`A chart shows at most ${MAX_SERIES} things, one for each series colour. This one has ${count}.`);
}

/** The names that need a legend: more than one series. */
export function legendNames(spec: ChartSpec): string[] {
  if (!isFirstFive(spec)) return kindOf(spec.kind)?.legend?.(spec.data as never) ?? [];
  const names = spec.kind === 'scatter' ? spec.data.points.map((p) => p.name) : spec.kind === 'heat_map' ? [] : spec.data.series.map((s) => s.name);
  return names.length > 1 ? names : [];
}

const show = (v: number | null | undefined, unit = '') => (v === null || v === undefined ? 'n/a' : `${v.toLocaleString('en-GB')}${unit}`);

/** The table that goes with every chart: the same numbers, in words and figures. */
export function chartTable(spec: FirstFiveSpec): TableData;
export function chartTable(spec: ChartSpec): TableData | ListData;
export function chartTable(spec: ChartSpec): TableData | ListData {
  if (!isFirstFive(spec)) return kindOf(spec.kind)!.table(spec.data as never);
  if (spec.kind === 'scatter') {
    const d = spec.data;
    return { head: ['', d.xLabel, d.yLabel], rows: d.points.map((p) => [p.name, show(p.x, d.xUnit), show(p.y, d.yUnit)]) };
  }
  if (spec.kind === 'heat_map') {
    const d = spec.data;
    return { head: ['', ...d.columns], rows: d.rows.map((r, i) => [r, ...d.columns.map((_, j) => show(d.values[i]?.[j], d.unit))]) };
  }
  const d = spec.data;
  return { head: ['', ...d.series.map((s) => s.name)], rows: d.rows.map((r, i) => [r, ...d.series.map((s) => show(s.values[i], d.unit))]) };
}

/** The one scale for a chart: from zero (or the lowest value, if below zero) to the highest, unless stated. */
export function scaleOf(values: number[], from?: number, to?: number): { from: number; to: number } {
  const lo = from ?? Math.min(0, ...values);
  const hi = to ?? Math.max(...values, lo + 1);
  return { from: lo, to: hi === lo ? lo + 1 : hi };
}

/** Which of the five heat steps a value falls in, 1 (lowest) to 5 (highest); 0 for nothing to show. */
export function heatStep(value: number | null | undefined, from: number, to: number): 0 | 1 | 2 | 3 | 4 | 5 {
  if (value === null || value === undefined) return 0;
  const share = to === from ? 1 : (value - from) / (to - from);
  return Math.min(5, Math.max(1, Math.floor(share * 5) + 1)) as 1 | 2 | 3 | 4 | 5;
}

export { show as showValue };
