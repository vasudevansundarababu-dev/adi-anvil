import type { ReactElement, ReactNode } from 'react';
import type { SeriesData } from './chart-data';

/** What every chart kind beyond the first five is made of: what it needs, its check, its table or list, its legend and its drawing. */
export interface KindDef<D> {
  /** The kind's id, as a screen or an agent names it. */
  id: string;
  /** Its name in the Data Visualisation Catalogue. */
  name: string;
  /** The data it needs, in plain words. */
  needs: string;
  /** Why the data does not fit, in plain words, or null when it fits. */
  check: (data: D) => string | null;
  /** The same data as a table; or, where a kind has no natural table, as a plain list. */
  table: (data: D) => TableData | ListData;
  /** The names that need a legend: more than one series. */
  legend?: (data: D) => string[];
  /** Set when shade, lighter to darker, carries the value: the chart then shows the lower-to-higher scale. */
  scale?: boolean;
  Draw: (props: { data: D }) => ReactElement;
}
export interface TableData { head: string[]; rows: string[][] }
export interface ListData { list: string[] }

/** The eight series colours, always in the same order. Status colours are never a series. */
export const FILL = ['fill-series-1', 'fill-series-2', 'fill-series-3', 'fill-series-4', 'fill-series-5', 'fill-series-6', 'fill-series-7', 'fill-series-8'] as const;
export const STROKE = ['stroke-series-1', 'stroke-series-2', 'stroke-series-3', 'stroke-series-4', 'stroke-series-5', 'stroke-series-6', 'stroke-series-7', 'stroke-series-8'] as const;
export const HEAT = ['fill-heat-0', 'fill-heat-1', 'fill-heat-2', 'fill-heat-3', 'fill-heat-4', 'fill-heat-5'] as const;
export const MAX_SERIES = 8;
export const fillOf = (i: number) => FILL[i % MAX_SERIES]!;
export const strokeOf = (i: number) => STROKE[i % MAX_SERIES]!;
// The colour context is browser-only, so it lives in its own client file; server pages can then load the shared parts.
export { ColourOfPlaceProvider, useSeries } from './colour-of-place';

export const label = 'fill-ink font-sans text-xs';
export const tick = 'fill-muted font-sans text-xs';
export const grid = 'stroke-line';
export const axis = 'stroke-muted';
export const W = 560;

export const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
export const isText = (v: unknown): v is string => typeof v === 'string' && v.trim() !== '';
export const isList = (v: unknown): v is unknown[] => Array.isArray(v);
export const show = (v: number | null | undefined, unit = '') => (v === null || v === undefined ? 'n/a' : `${(Math.round(v * 100) / 100).toLocaleString('en-GB')}${unit}`);
/** Labels are cut to fit; the full name is always in the table. */
export const fit = (text: string, max = 24) => (text.length > max ? `${text.slice(0, Math.max(max - 1, 1))}…` : text);
export const sum = (list: number[]) => list.reduce((a, b) => a + b, 0);
/** The next round number at or above a value, so a scale ends on a figure that is easy to read. */
export function roundUp(v: number): number {
  if (v <= 0) return v;
  const power = 10 ** Math.floor(Math.log10(v));
  const step = [1, 2, 2.5, 4, 5, 8, 10].find((m) => m * power >= v - 1e-9) ?? 10;
  return step * power;
}
export const span = (values: number[], from?: number, to?: number) => {
  const lo = from ?? Math.min(0, ...values);
  const hi = to ?? roundUp(Math.max(...values, lo + 1));
  return { from: lo, to: hi === lo ? lo + 1 : hi };
};
/** Five evenly spaced marks along a scale. */
export const marks = (from: number, to: number, n = 4) => Array.from({ length: n + 1 }, (_, i) => from + ((to - from) * i) / n);
export const polar = (cx: number, cy: number, r: number, turn: number): [number, number] => [cx + r * Math.sin(turn * 2 * Math.PI), cy - r * Math.cos(turn * 2 * Math.PI)];
const n2 = (v: number) => Math.round(v * 100) / 100;

/** A ring segment between two radii, from one share of a full turn to another (0 is the top, clockwise). */
export function arcPath(cx: number, cy: number, r0: number, r1: number, from: number, to: number): string {
  const end = Math.min(to, from + 0.9999);
  const big = end - from > 0.5 ? 1 : 0;
  const [ax, ay] = polar(cx, cy, r1, from);
  const [bx, by] = polar(cx, cy, r1, end);
  const [cx2, cy2] = polar(cx, cy, r0, end);
  const [dx, dy] = polar(cx, cy, r0, from);
  return `M${n2(ax)},${n2(ay)} A${n2(r1)},${n2(r1)} 0 ${big} 1 ${n2(bx)},${n2(by)} L${n2(cx2)},${n2(cy2)} A${n2(r0)},${n2(r0)} 0 ${big} 0 ${n2(dx)},${n2(dy)} Z`;
}
export const pathOf = (points: Array<[number, number]>, close = false) => points.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${n2(x)},${n2(y)}`).join(' ') + (close ? ' Z' : '');

export function Svg({ h, w = W, children }: { h: number; w?: number; children: ReactNode }) {
  return <svg viewBox={`0 0 ${w} ${Math.max(Math.round(h), 10)}`} role="img" className="block h-auto w-full">{children}</svg>;
}

/** A plot with rows along the bottom and one scale up the side. */
export function frame(rowCount: number, scale: { from: number; to: number }, h = 300) {
  const [x0, x1, y0, y1] = [52, W - 12, h - 40, 14];
  const band = (x1 - x0) / Math.max(rowCount, 1);
  return {
    x0, x1, y0, y1, band, h,
    x: (i: number) => x0 + band * (i + 0.5),
    y: (v: number) => y0 - ((y0 - y1) * (v - scale.from)) / (scale.to - scale.from),
  };
}
export function Axes({ f, scale, rows, unit, every }: { f: ReturnType<typeof frame>; scale: { from: number; to: number }; rows: string[]; unit?: string; every?: number }) {
  const step = every ?? Math.max(1, Math.ceil(rows.length / 12));
  return (
    <g>
      {marks(scale.from, scale.to).map((m) => (
        <g key={m}>
          <line x1={f.x0} y1={f.y(m)} x2={f.x1} y2={f.y(m)} className={grid} />
          <text x={f.x0 - 6} y={f.y(m) + 4} textAnchor="end" className={tick}>{show(m, unit)}</text>
        </g>
      ))}
      {rows.map((r, i) => (i % step === 0 ? <text key={`${r}-${i}`} x={f.x(i)} y={f.y0 + 16} textAnchor="middle" className={label}>{fit(r, Math.max(3, Math.floor((f.band * step) / 7)))}</text> : null))}
    </g>
  );
}

/** Checks the shape shared by most kinds: rows down or along, and one value per row for each series. */
export function checkSeries(d: SeriesData, want: { min?: number; max?: number; exactly?: number; notNegative?: boolean; minRows?: number } = {}): string | null {
  if (!d || !isList(d.rows) || !isList(d.series)) return 'This chart needs a list of rows and a list of series, each series with one value for every row.';
  if (d.rows.length < (want.minRows ?? 1)) return `This chart needs at least ${want.minRows ?? 1} ${(want.minRows ?? 1) === 1 ? 'row' : 'rows'}; it was given ${d.rows.length}.`;
  if (!d.rows.every(isText)) return 'Every row needs a name.';
  if (want.exactly !== undefined && d.series.length !== want.exactly) return `This chart needs exactly ${want.exactly} ${want.exactly === 1 ? 'series' : 'series'}; it was given ${d.series.length}.`;
  if (d.series.length < (want.min ?? 1)) return `This chart needs at least ${want.min ?? 1} series; it was given ${d.series.length}.`;
  if (d.series.length > (want.max ?? MAX_SERIES)) return `This chart shows at most ${want.max ?? MAX_SERIES} series, one for each series colour; it was given ${d.series.length}.`;
  for (const s of d.series) {
    if (!s || !isText(s.name)) return 'Every series needs a name.';
    if (!isList(s.values) || s.values.length !== d.rows.length) return `The series "${s.name}" has ${isList(s.values) ? s.values.length : 0} values for ${d.rows.length} rows. It needs one value for every row.`;
    if (!s.values.every(isNum)) return `The series "${s.name}" holds something that is not a number.`;
    if (want.notNegative && s.values.some((v) => v < 0)) return `The series "${s.name}" holds a value below zero, which this chart cannot show.`;
  }
  if ((d as { y2?: unknown }).y2 !== undefined || (d as { secondScale?: unknown }).secondScale !== undefined) return 'A chart has one scale, never two.';
  return null;
}
export const seriesTable = (d: SeriesData): TableData => ({ head: ['', ...d.series.map((s) => s.name)], rows: d.rows.map((r, i) => [r, ...d.series.map((s) => show(s.values[i], d.unit))]) });
export const seriesLegend = (d: SeriesData) => (d.series.length > 1 ? d.series.map((s) => s.name) : []);
export const allValues = (d: SeriesData) => d.series.flatMap((s) => s.values);
