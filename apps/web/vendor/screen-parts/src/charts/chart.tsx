'use client';

import { createContext, useContext, useState, type ReactElement, type ReactNode } from 'react';
import { cx, panel, smallLabel } from '../ui';
import { chartTable, checkChart, heatStep, isFirstFive, legendNames, scaleOf, showValue, type ChartSpec, type HeatData, type ScatterData, type SeriesData } from './chart-data';
import { KINDS } from './kinds';
import { ColourOfPlaceProvider } from './kit';

/** The eight series colours, always in the same order. The same thing keeps the same place, so it keeps the same colour. */
const FILL = ['fill-series-1', 'fill-series-2', 'fill-series-3', 'fill-series-4', 'fill-series-5', 'fill-series-6', 'fill-series-7', 'fill-series-8'] as const;
const SWATCH = ['bg-series-1', 'bg-series-2', 'bg-series-3', 'bg-series-4', 'bg-series-5', 'bg-series-6', 'bg-series-7', 'bg-series-8'] as const;
const HEAT = ['fill-heat-0', 'fill-heat-1', 'fill-heat-2', 'fill-heat-3', 'fill-heat-4', 'fill-heat-5'] as const;
const HEAT_SWATCH = ['bg-heat-1', 'bg-heat-2', 'bg-heat-3', 'bg-heat-4', 'bg-heat-5'] as const;

/**
 * The same thing keeps the same colour in every chart, by its name. A screen that shows several charts names, once,
 * everything its charts may show, in a fixed order; each name then has its series colour wherever it appears.
 * Without that list, a chart colours its series in the order given.
 */
const ColourKey = createContext<readonly string[] | null>(null);
export function SeriesColourKey({ names, children }: { names: readonly string[]; children: ReactNode }) {
  return <ColourKey.Provider value={names}>{children}</ColourKey.Provider>;
}
/** The series colour a name has: its place in the key when it is there, otherwise its place in this chart. */
export function colourIndex(name: string, position: number, key: readonly string[] | null | undefined): number {
  const at = key ? key.indexOf(name) : -1;
  return (at >= 0 ? at : position) % 8;
}
type ColourOf = (name: string, position: number) => number;

const label = 'fill-ink font-sans text-xs';
const tick = 'fill-muted font-sans text-xs';
const grid = 'stroke-line';
const W = 560;
const LEFT = 170;
const RIGHT = 60;

/** Row labels are cut to fit; the full name is always in the table. */
const fit = (text: string, max = 24) => (text.length > max ? `${text.slice(0, max - 1)}…` : text);

function Bars({ data, colour }: { data: SeriesData; colour: ColourOf }) {
  const s = scaleOf(data.series.flatMap((x) => x.values), data.from, data.to);
  const x = (v: number) => LEFT + ((W - LEFT - RIGHT) * (v - s.from)) / (s.to - s.from);
  const per = data.series.length;
  const rowH = per * 12 + 14;
  const H = data.rows.length * rowH + 8;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" className="block h-auto w-full">
      <line x1={LEFT} y1={2} x2={LEFT} y2={H - 6} className={grid} />
      {data.rows.map((row, ri) => (
        <g key={row}>
          <text x={LEFT - 10} y={ri * rowH + 8 + (per * 12) / 2 + 3} textAnchor="end" className={label}>{fit(row)}</text>
          {data.series.map((sr, si) => {
            const v = sr.values[ri] ?? 0;
            const y = ri * rowH + 8 + si * 12;
            return (
              <g key={sr.name}>
                <rect x={LEFT} y={y} width={Math.max(x(v) - LEFT, 2)} height={10} rx={3} className={FILL[colour(sr.name, si)]} tabIndex={0} data-value={`${sr.name} · ${row} · ${showValue(v, data.unit)}`} aria-label={`${sr.name} · ${row} · ${showValue(v, data.unit)}`}><title>{`${sr.name} · ${row} · ${showValue(v, data.unit)}`}</title></rect>
                <text x={Math.max(x(v), LEFT + 2) + 5} y={y + 9} className={tick}>{showValue(v, data.unit)}</text>
              </g>
            );
          })}
        </g>
      ))}
    </svg>
  );
}

function DotPlot({ data, colour }: { data: SeriesData; colour: ColourOf }) {
  const s = scaleOf(data.series.flatMap((x) => x.values), data.from, data.to);
  const x = (v: number) => LEFT + ((W - LEFT - 30) * (v - s.from)) / (s.to - s.from);
  const H = data.rows.length * 30 + 34;
  const ticks = [0, 1, 2, 3, 4].map((i) => s.from + ((s.to - s.from) * i) / 4);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" className="block h-auto w-full">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={x(t)} y1={6} x2={x(t)} y2={H - 26} className={grid} />
          <text x={x(t)} y={H - 10} textAnchor="middle" className={tick}>{showValue(Math.round(t * 10) / 10, data.unit)}</text>
        </g>
      ))}
      {data.rows.map((row, ri) => {
        const y = 22 + ri * 30;
        const vs = data.series.map((sr) => sr.values[ri] ?? 0);
        return (
          <g key={row}>
            <text x={LEFT - 10} y={y + 4} textAnchor="end" className={label}>{fit(row)}</text>
            <line x1={x(Math.min(...vs))} y1={y} x2={x(Math.max(...vs))} y2={y} className="stroke-muted stroke-2" />
            {data.series.map((sr, si) => (
              <circle key={sr.name} cx={x(sr.values[ri] ?? 0)} cy={y} r={6} className={cx(FILL[colour(sr.name, si)], 'stroke-panel stroke-2')} tabIndex={0} data-value={`${sr.name} · ${row} · ${showValue(sr.values[ri], data.unit)}`} aria-label={`${sr.name} · ${row} · ${showValue(sr.values[ri], data.unit)}`}><title>{`${sr.name} · ${row} · ${showValue(sr.values[ri], data.unit)}`}</title></circle>
            ))}
          </g>
        );
      })}
    </svg>
  );
}

function Scatter({ data, colour }: { data: ScatterData; colour: ColourOf }) {
  const H = 300;
  const [x0, x1, y0, y1] = [64, W - 90, H - 46, 16];
  const sx = scaleOf(data.points.map((p) => p.x));
  const sy = scaleOf(data.points.map((p) => p.y));
  const px = (v: number) => x0 + ((x1 - x0) * (v - sx.from)) / (sx.to - sx.from);
  const py = (v: number) => y0 - ((y0 - y1) * (v - sy.from)) / (sy.to - sy.from);
  const steps = [0, 1, 2, 3, 4];
  const round = (v: number) => Math.round(v * 10) / 10;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" className="block h-auto w-full">
      {steps.map((i) => {
        const xv = sx.from + ((sx.to - sx.from) * i) / 4;
        const yv = sy.from + ((sy.to - sy.from) * i) / 4;
        return (
          <g key={i}>
            <line x1={x0} y1={py(yv)} x2={x1} y2={py(yv)} className={grid} />
            <text x={x0 - 8} y={py(yv) + 4} textAnchor="end" className={tick}>{showValue(round(yv), data.yUnit)}</text>
            <text x={px(xv)} y={y0 + 16} textAnchor="middle" className={tick}>{showValue(round(xv), data.xUnit)}</text>
          </g>
        );
      })}
      <text x={(x0 + x1) / 2} y={H - 6} textAnchor="middle" className={label}>{data.xLabel}</text>
      <text x={14} y={(y0 + y1) / 2} textAnchor="middle" transform={`rotate(-90 14 ${(y0 + y1) / 2})`} className={label}>{data.yLabel}</text>
      {data.points.map((p, i) => (
        <g key={p.name}>
          <circle cx={px(p.x)} cy={py(p.y)} r={7} className={cx(FILL[colour(p.name, i)], 'stroke-panel stroke-2')} tabIndex={0} data-value={`${p.name} · ${data.xLabel} ${showValue(p.x, data.xUnit)} · ${data.yLabel} ${showValue(p.y, data.yUnit)}`} aria-label={`${p.name} · ${data.xLabel} ${showValue(p.x, data.xUnit)} · ${data.yLabel} ${showValue(p.y, data.yUnit)}`}><title>{`${p.name} · ${data.xLabel} ${showValue(p.x, data.xUnit)} · ${data.yLabel} ${showValue(p.y, data.yUnit)}`}</title></circle>
          <text x={px(p.x) + 11} y={py(p.y) + 4} className={label}>{fit(p.name, 14)}</text>
        </g>
      ))}
    </svg>
  );
}

function StackedBar({ data, colour }: { data: SeriesData; colour: ColourOf }) {
  const totals = data.rows.map((_, ri) => data.series.reduce((sum, sr) => sum + (sr.values[ri] ?? 0), 0));
  const whole = data.to ?? Math.max(...totals, 1);
  const [x0, x1] = [LEFT, W - 20];
  return (
    <svg viewBox={`0 0 ${W} ${data.rows.length * 40 + 12}`} role="img" className="block h-auto w-full">
      {data.rows.map((row, ri) => {
        const y = 10 + ri * 40;
        let x = x0;
        return (
          <g key={row}>
            <text x={x0 - 10} y={y + 17} textAnchor="end" className={label}>{fit(row)}</text>
            {data.series.map((sr, si) => {
              const v = sr.values[ri] ?? 0;
              const w = ((x1 - x0) * v) / whole;
              const at = x;
              x += w;
              return v > 0 ? <rect key={sr.name} x={at} y={y} width={Math.max(w - 2, 1)} height={26} rx={3} className={FILL[colour(sr.name, si)]} tabIndex={0} data-value={`${sr.name} · ${row} · ${showValue(v, data.unit)} of ${showValue(totals[ri], data.unit)}`} aria-label={`${sr.name} · ${row} · ${showValue(v, data.unit)} of ${showValue(totals[ri], data.unit)}`}><title>{`${sr.name} · ${row} · ${showValue(v, data.unit)} of ${showValue(totals[ri], data.unit)}`}</title></rect> : null;
            })}
            <text x={Math.min(x + 6, W - 2)} y={y + 17} className={tick}>{showValue(totals[ri], data.unit)}</text>
          </g>
        );
      })}
    </svg>
  );
}

function HeatMap({ data }: { data: HeatData }) {
  const all = data.values.flat().filter((v): v is number => v !== null);
  const s = scaleOf(all, data.from, data.to);
  const cw = (W - LEFT) / Math.max(data.columns.length, 1);
  return (
    <svg viewBox={`0 0 ${W} ${24 + data.rows.length * 36 + 4}`} role="img" className="block h-auto w-full">
      {data.columns.map((c, ci) => <text key={c} x={LEFT + cw * ci + cw / 2} y={14} textAnchor="middle" className={tick}>{fit(c, 12)}</text>)}
      {data.rows.map((row, ri) => {
        const y = 24 + ri * 36;
        return (
          <g key={row}>
            <text x={LEFT - 12} y={y + 21} textAnchor="end" className={label}>{fit(row)}</text>
            {data.columns.map((c, ci) => {
              const v = data.values[ri]?.[ci] ?? null;
              const step = heatStep(v, s.from, s.to);
              return (
                <g key={c}>
                  <rect x={LEFT + cw * ci + 1} y={y} width={cw - 2} height={32} rx={4} className={HEAT[step]} tabIndex={0} data-value={`${row} · ${c} · ${v === null ? 'not applicable' : showValue(v, data.unit)}`} aria-label={`${row} · ${c} · ${v === null ? 'not applicable' : showValue(v, data.unit)}`}><title>{`${row} · ${c} · ${v === null ? 'not applicable' : showValue(v, data.unit)}`}</title></rect>
                  <text x={LEFT + cw * ci + cw / 2} y={y + 21} textAnchor="middle" className={cx('font-sans text-xs', step === 5 ? 'fill-on-heat' : step === 0 ? 'fill-muted' : 'fill-ink')}>{showValue(v, data.unit)}</text>
                </g>
              );
            })}
          </g>
        );
      })}
    </svg>
  );
}

interface ChartProps {
  spec: ChartSpec;
  /** One line under the chart saying how to read it. */
  caption?: string;
  /** The table is directly below, or one click away. */
  table?: 'below' | 'one_click';
  /** Every name this chart's screen may show, in a fixed order, so the same name keeps the same colour in every chart. A SeriesColourKey around the screen does the same. */
  colourKey?: readonly string[];
}

/**
 * The Chart widget. Every chart has a title that says what it shows, one scale, a legend when there is more than
 * one series, the value on each mark (also shown on hover), and its table (or, for a kind with no natural table, the
 * same content as a plain list). Colours come from the theme in a fixed order. There is no combined or composite figure.
 */
export function Chart({ spec, caption, table = 'below', colourKey }: ChartProps) {
  checkChart(spec);
  const key = useContext(ColourKey);
  const order = colourKey ?? key;
  const colour: ColourOf = (name, position) => colourIndex(name, position, order);
  const [readout, setReadout] = useState<string | null>(null);
  const read = (target: EventTarget | null) => { const at = (target as Element | null)?.closest?.('[data-value]'); if (at) setReadout(at.getAttribute('data-value')); };
  const names = legendNames(spec);
  const t = chartTable(spec);
  const Drawn = isFirstFive(spec) ? null : (KINDS as Record<string, { Draw: (p: { data: never }) => ReactElement }>)[spec.kind]!.Draw;
  const theTable = 'list' in t ? (
    <ul data-chart-list className="m-0 flex list-disc flex-col gap-1 pl-5 font-sans text-sm text-ink">{t.list.map((line, i) => <li key={`${i}-${line}`}>{line}</li>)}</ul>
  ) : (
    <>
    {/* On a phone, and when printed narrow, each row is a card of label and value: nothing scrolls sideways. */}
    <ul data-phone-form="chart-cards" className="m-0 flex list-none flex-col gap-2 p-0 sm:hidden">
      {t.rows.map((r, ri) => (
        <li key={`${ri}-${r[0]}`} data-chart-card className="rounded-lg border border-line bg-panel p-3 font-sans text-sm text-ink">
          <dl className="m-0 flex flex-col gap-1">
            {r.map((c, i) => (
              <div key={i} className="flex items-start justify-between gap-3">
                <dt className={smallLabel}>{t.head[i] || 'Name'}</dt>
                <dd className={cx('m-0 min-w-0 break-words text-right', i === 0 ? 'font-semibold' : 'font-mono tabular-nums')}>{c}</dd>
              </div>
            ))}
          </dl>
        </li>
      ))}
    </ul>
    <div data-desktop-form="chart-table" className="hidden w-full overflow-x-auto rounded-lg border border-line sm:block">
      <table data-chart-table className="w-full border-collapse font-sans text-sm text-ink">
        <caption className="sr-only">{spec.title}: the figures</caption>
        <thead><tr>{t.head.map((h, i) => <th key={`${h}-${i}`} scope="col" className={cx('border-b border-line px-3 py-2', smallLabel, i === 0 ? 'text-left' : 'text-right')}>{h}</th>)}</tr></thead>
        <tbody>
          {t.rows.map((r) => (
            <tr key={`${r.join('|')}-${r.length}`} className="border-b border-line last:border-b-0">
              {r.map((c, i) => i === 0 ? <th key={i} scope="row" className="px-3 py-2 text-left font-semibold">{c}</th> : <td key={i} className="px-3 py-2 text-right font-mono tabular-nums">{c}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    </>
  );
  return (
    <figure data-widget="chart" data-kind={spec.kind} className={cx(panel, 'm-0 flex w-full min-w-0 flex-col gap-3 p-4')}>
      <figcaption className="font-display text-lg font-semibold text-ink">{spec.title}</figcaption>
      {names.length ? (
        <ul data-legend className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1 p-0 font-sans text-sm text-ink">
          {names.map((n, i) => <li key={`${i}-${n}`} className="inline-flex items-center gap-1.5"><span aria-hidden="true" className={cx('size-2.5 rounded-sm', SWATCH[colour(n, i)])} />{n}</li>)}
        </ul>
      ) : null}
      {spec.kind === 'heat_map' || (KINDS as Record<string, { scale?: boolean }>)[spec.kind]?.scale ? (
        <div data-legend="scale" className="flex items-center gap-2 font-sans text-sm text-muted">
          <span>Lower</span>
          {HEAT_SWATCH.map((c) => <span key={c} aria-hidden="true" className={cx('h-2.5 w-6 rounded-sm', c)} />)}
          <span>Higher</span>
        </div>
      ) : null}
      <div aria-label={spec.title} data-chart-drawing className="w-full max-w-2xl" onFocus={(e) => read(e.target)} onClick={(e) => read(e.target)}>
        {spec.kind === 'bars' ? <Bars data={spec.data} colour={colour} /> : null}
        {spec.kind === 'dot_plot' ? <DotPlot data={spec.data} colour={colour} /> : null}
        {spec.kind === 'scatter' ? <Scatter data={spec.data} colour={colour} /> : null}
        {spec.kind === 'stacked_bar' ? <StackedBar data={spec.data} colour={colour} /> : null}
        {spec.kind === 'heat_map' ? <HeatMap data={spec.data} /> : null}
        {Drawn ? <ColourOfPlaceProvider value={(place) => (place < names.length ? colour(names[place]!, place) : place)}><Drawn data={spec.data as never} /></ColourOfPlaceProvider> : null}
      </div>
      <p data-chart-readout role="status" aria-live="polite" className="font-sans text-sm text-ink">{readout ?? `Tap a mark, or move to it with the Tab key, to read its value here. Every value is also in the ${'list' in t ? 'list' : 'table'}.`}</p>
      {caption ? <p className="font-sans text-sm text-muted">{caption}</p> : null}
      {table === 'below' ? theTable : (
        <details data-chart-table-one-click>
          <summary className="min-h-11 cursor-pointer font-sans text-base text-action sm:min-h-0 sm:text-sm">{'list' in t ? 'Show the list' : 'Show the table'}</summary>
          {theTable}
        </details>
      )}
    </figure>
  );
}
