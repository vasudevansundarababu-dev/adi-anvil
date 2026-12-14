import type { SeriesData } from '../chart-data';
import { allValues, arcPath, Axes, axis, checkSeries, fit, frame, grid, isList, isNum, isText, label, marks, pathOf, polar, seriesLegend, seriesTable, show, span, Svg, sum, tick, W, type KindDef, useSeries } from '../kit';

/** Batch 1 of the catalogue: comparing amounts and showing trends. */

function Columns({ data }: { data: SeriesData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const s = span(allValues(data), data.from, data.to);
  const f = frame(data.rows.length, s);
  const per = data.series.length;
  const w = Math.min((f.band * 0.8) / per, 44);
  return (
    <Svg h={f.h}>
      <Axes f={f} scale={s} rows={data.rows} unit={data.unit} />
      {data.rows.map((row, ri) => data.series.map((sr, si) => {
        const v = sr.values[ri] ?? 0;
        const [top, bottom] = [f.y(Math.max(v, 0)), f.y(Math.min(v, 0))];
        const x = f.x(ri) - (w * per) / 2 + si * w;
        return (
          <g key={`${row}-${sr.name}`}>
            <rect x={x + 1} y={top} width={Math.max(w - 2, 1)} height={Math.max(bottom - top, 1)} rx={2} className={fillOf(si)} tabIndex={0} data-value={`${sr.name} · ${row} · ${show(v, data.unit)}`} aria-label={`${sr.name} · ${row} · ${show(v, data.unit)}`}><title>{`${sr.name} · ${row} · ${show(v, data.unit)}`}</title></rect>
            {per * data.rows.length <= 16 ? <text x={x + w / 2} y={top - 3} textAnchor="middle" className={tick}>{show(v, data.unit)}</text> : null}
          </g>
        );
      }))}
      <line x1={f.x0} y1={f.y(Math.max(s.from, 0))} x2={f.x1} y2={f.y(Math.max(s.from, 0))} className={axis} />
    </Svg>
  );
}

function Lines({ data, fillUnder = false }: { data: SeriesData; fillUnder?: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const s = span(allValues(data), data.from, data.to);
  const f = frame(data.rows.length, s);
  return (
    <Svg h={f.h}>
      <Axes f={f} scale={s} rows={data.rows} unit={data.unit} />
      {data.series.map((sr, si) => {
        const pts = sr.values.map((v, i) => [f.x(i), f.y(v)] as [number, number]);
        return (
          <g key={sr.name}>
            {fillUnder ? <path d={`${pathOf(pts)} L${f.x(pts.length - 1)},${f.y(Math.max(s.from, 0))} L${f.x(0)},${f.y(Math.max(s.from, 0))} Z`} className={`${fillOf(si)} opacity-30`} /> : null}
            <path d={pathOf(pts)} className={`fill-none stroke-2 ${strokeOf(si)}`} />
            {pts.map(([x, y], i) => <circle key={i} cx={x} cy={y} r={pts.length > 24 ? 2 : 4} className={`${fillOf(si)} stroke-panel`} tabIndex={0} data-value={`${sr.name} · ${data.rows[i]} · ${show(sr.values[i], data.unit)}`} aria-label={`${sr.name} · ${data.rows[i]} · ${show(sr.values[i], data.unit)}`}><title>{`${sr.name} · ${data.rows[i]} · ${show(sr.values[i], data.unit)}`}</title></circle>)}
            {data.series.length <= 4 ? <text x={Math.min(pts[pts.length - 1]![0] + 6, W - 4)} y={pts[pts.length - 1]![1] - 6} textAnchor="end" className={label}>{fit(sr.name, 14)}</text> : null}
          </g>
        );
      })}
    </Svg>
  );
}

/** Layers stacked on one another; `centre` puts the middle of the stack on a middle line, which is the stream graph. */
export function stackLayers(data: SeriesData, centre = false): Array<Array<[number, number]>> {
  const totals = data.rows.map((_, ri) => sum(data.series.map((s) => s.values[ri] ?? 0)));
  const base = totals.map((t) => (centre ? -t / 2 : 0));
  return data.series.map((s) => s.values.map((v, ri) => { const lo = base[ri]!; base[ri] = lo + v; return [lo, lo + v] as [number, number]; }));
}
function Stacked({ data, centre = false }: { data: SeriesData; centre?: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const layers = stackLayers(data, centre);
  const flat = layers.flat(2);
  const s = centre ? { from: Math.min(...flat), to: Math.max(...flat) === Math.min(...flat) ? Math.min(...flat) + 1 : Math.max(...flat) } : span(flat, data.from, data.to);
  const f = frame(data.rows.length, s);
  return (
    <Svg h={f.h}>
      {centre ? data.rows.map((r, i) => (i % Math.max(1, Math.ceil(data.rows.length / 12)) === 0 ? <text key={r} x={f.x(i)} y={f.y0 + 16} textAnchor="middle" className={label}>{fit(r, 8)}</text> : null)) : <Axes f={f} scale={s} rows={data.rows} unit={data.unit} />}
      {layers.map((layer, si) => {
        const top = layer.map(([, hi], i) => [f.x(i), f.y(hi)] as [number, number]);
        const bottom = layer.map(([lo], i) => [f.x(i), f.y(lo)] as [number, number]).reverse();
        return <path key={data.series[si]!.name} d={pathOf([...top, ...bottom], true)} className={`${fillOf(si)} stroke-panel`} tabIndex={0} data-value={`${data.series[si]!.name} · ${data.series[si]!.values.map((v, i) => `${data.rows[i]} ${show(v, data.unit)}`).join(', ')}`} aria-label={`${data.series[si]!.name} · ${data.series[si]!.values.map((v, i) => `${data.rows[i]} ${show(v, data.unit)}`).join(', ')}`}><title>{`${data.series[si]!.name} · ${data.series[si]!.values.map((v, i) => `${data.rows[i]} ${show(v, data.unit)}`).join(', ')}`}</title></path>;
      })}
    </Svg>
  );
}

function RadialBars({ data }: { data: SeriesData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const values = data.series[0]!.values;
  const s = span(values, data.from, data.to);
  const [cx, cy, r] = [W / 2, 170, 150];
  const ring = Math.min((r - 30) / values.length, 22);
  return (
    <Svg h={340}>
      {values.map((v, i) => {
        const r1 = r - i * ring;
        const share = Math.max(0, (v - s.from) / (s.to - s.from)) * 0.75;
        return (
          <g key={data.rows[i]}>
            <path d={arcPath(cx, cy, r1 - ring + 3, r1, 0, 0.75)} className="fill-heat-0" />
            {share > 0 ? <path d={arcPath(cx, cy, r1 - ring + 3, r1, 0, share)} className={fillOf(0)} tabIndex={0} data-value={`${data.rows[i]} · ${show(v, data.unit)}`} aria-label={`${data.rows[i]} · ${show(v, data.unit)}`}><title>{`${data.rows[i]} · ${show(v, data.unit)}`}</title></path> : null}
            <text x={cx - 8} y={cy - r1 + ring / 2 + 5} textAnchor="end" className={label}>{fit(data.rows[i]!, 22)} · {show(v, data.unit)}</text>
          </g>
        );
      })}
    </Svg>
  );
}

function RadialColumns({ data, rose = false }: { data: SeriesData; rose?: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const values = data.series[0]!.values;
  const s = span(values, rose ? 0 : data.from, data.to);
  const [cx, cy, r0, r1] = [W / 2, 180, rose ? 0 : 36, 140];
  const n = values.length;
  /** In a rose the area, not the radius, carries the value. */
  const radius = (v: number) => { const share = Math.max(0, (v - s.from) / (s.to - s.from)); return r0 + (r1 - r0) * (rose ? Math.sqrt(share) : share); };
  return (
    <Svg h={370}>
      {marks(s.from, s.to).slice(1).map((m) => <circle key={m} cx={cx} cy={cy} r={radius(m)} className={`fill-none ${grid}`} />)}
      {values.map((v, i) => {
        const pad = rose ? 0 : 0.1 / n;
        const [lx, ly] = polar(cx, cy, r1 + 16, (i + 0.5) / n);
        return (
          <g key={data.rows[i]}>
            <path d={arcPath(cx, cy, r0, Math.max(radius(v), r0 + 1), i / n + pad, (i + 1) / n - pad)} className={`${fillOf(0)} stroke-panel`} tabIndex={0} data-value={`${data.rows[i]} · ${show(v, data.unit)}`} aria-label={`${data.rows[i]} · ${show(v, data.unit)}`}><title>{`${data.rows[i]} · ${show(v, data.unit)}`}</title></path>
            <text x={lx} y={ly + 4} textAnchor={lx < cx - 5 ? 'end' : lx > cx + 5 ? 'start' : 'middle'} className={label}>{fit(data.rows[i]!, 12)}</text>
          </g>
        );
      })}
      <text x={cx + 4} y={cy - radius(s.to) - 2} className={tick}>{show(s.to, data.unit)}</text>
    </Svg>
  );
}

function Pyramid({ data }: { data: SeriesData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const top = Math.max(...allValues(data), 1);
  const [mid, gap, half] = [W / 2, 46, W / 2 - 46 - 44];
  const rowH = Math.min(26, 260 / data.rows.length);
  return (
    <Svg h={data.rows.length * rowH + 34}>
      {data.series.map((sr, si) => <text key={sr.name} x={si === 0 ? mid - gap : mid + gap} y={12} textAnchor={si === 0 ? 'end' : 'start'} className={label}>{fit(sr.name, 26)}</text>)}
      {data.rows.map((row, ri) => {
        const y = 20 + ri * rowH;
        return (
          <g key={row}>
            <text x={mid} y={y + rowH / 2 + 3} textAnchor="middle" className={label}>{fit(row, 12)}</text>
            {data.series.map((sr, si) => {
              const w = (half * (sr.values[ri] ?? 0)) / top;
              const x = si === 0 ? mid - gap - w : mid + gap;
              return (
                <g key={sr.name}>
                  <rect x={x} y={y + 2} width={Math.max(w, 1)} height={rowH - 4} rx={2} className={fillOf(si)} tabIndex={0} data-value={`${sr.name} · ${row} · ${show(sr.values[ri], data.unit)}`} aria-label={`${sr.name} · ${row} · ${show(sr.values[ri], data.unit)}`}><title>{`${sr.name} · ${row} · ${show(sr.values[ri], data.unit)}`}</title></rect>
                  <text x={si === 0 ? x - 4 : x + w + 4} y={y + rowH / 2 + 3} textAnchor={si === 0 ? 'end' : 'start'} className={tick}>{show(sr.values[ri], data.unit)}</text>
                </g>
              );
            })}
          </g>
        );
      })}
    </Svg>
  );
}

/** A value for each row with its low and high ends: span chart (from and to) and error bars (value with low and high). */
export interface RangeData { rows: Array<{ name: string; from: number; to: number; value?: number }>; unit?: string; scaleFrom?: number; scaleTo?: number }
function checkRanges(d: RangeData, needValue: boolean): string | null {
  if (!d || !isList(d.rows) || d.rows.length === 0) return `This chart needs a list of rows, each with a name, a low end and a high end${needValue ? ' and the value between them' : ''}.`;
  for (const r of d.rows) {
    if (!r || !isText(r.name)) return 'Every row needs a name.';
    if (!isNum(r.from) || !isNum(r.to)) return `The row "${r.name}" needs a low end and a high end, both numbers.`;
    if (r.from > r.to) return `The row "${r.name}" has its low end (${r.from}) above its high end (${r.to}).`;
    if (needValue && !isNum(r.value)) return `The row "${r.name}" needs its value as a number.`;
    if (needValue && (r.value! < r.from || r.value! > r.to)) return `The row "${r.name}" has a value (${r.value}) outside its own low and high ends.`;
  }
  return null;
}
function Ranges({ data, bars }: { data: RangeData; bars: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const s = span(data.rows.flatMap((r) => [r.from, r.to]), data.scaleFrom, data.scaleTo);
  const f = frame(data.rows.length, s);
  const w = Math.min(f.band * 0.5, 40);
  return (
    <Svg h={f.h}>
      <Axes f={f} scale={s} rows={data.rows.map((r) => r.name)} unit={data.unit} />
      {data.rows.map((r, i) => (bars ? (
        <g key={r.name}>
          <rect x={f.x(i) - w / 2} y={f.y(r.to)} width={w} height={Math.max(f.y(r.from) - f.y(r.to), 2)} rx={3} className={fillOf(0)} tabIndex={0} data-value={`${r.name} · ${show(r.from, data.unit)} to ${show(r.to, data.unit)}`} aria-label={`${r.name} · ${show(r.from, data.unit)} to ${show(r.to, data.unit)}`}><title>{`${r.name} · ${show(r.from, data.unit)} to ${show(r.to, data.unit)}`}</title></rect>
          <text x={f.x(i)} y={f.y(r.to) - 3} textAnchor="middle" className={tick}>{show(r.to, data.unit)}</text>
          <text x={f.x(i)} y={f.y(r.from) + 12} textAnchor="middle" className={tick}>{show(r.from, data.unit)}</text>
        </g>
      ) : (
        <g key={r.name}>
          <line x1={f.x(i)} y1={f.y(r.to)} x2={f.x(i)} y2={f.y(r.from)} className="stroke-ink stroke-2" />
          <line x1={f.x(i) - 7} y1={f.y(r.to)} x2={f.x(i) + 7} y2={f.y(r.to)} className="stroke-ink stroke-2" />
          <line x1={f.x(i) - 7} y1={f.y(r.from)} x2={f.x(i) + 7} y2={f.y(r.from)} className="stroke-ink stroke-2" />
          <circle cx={f.x(i)} cy={f.y(r.value ?? r.from)} r={5} className={`${fillOf(0)} stroke-panel stroke-2`} tabIndex={0} data-value={`${r.name} · ${show(r.value, data.unit)}, from ${show(r.from, data.unit)} to ${show(r.to, data.unit)}`} aria-label={`${r.name} · ${show(r.value, data.unit)}, from ${show(r.from, data.unit)} to ${show(r.to, data.unit)}`}><title>{`${r.name} · ${show(r.value, data.unit)}, from ${show(r.from, data.unit)} to ${show(r.to, data.unit)}`}</title></circle>
          <text x={f.x(i) + 10} y={f.y(r.value ?? r.from) + 4} className={tick}>{show(r.value, data.unit)}</text>
        </g>
      )))}
    </Svg>
  );
}

/** Bullet graph: a measure against its target, over up to three bands, every row on the one scale. */
export interface BulletData { rows: Array<{ name: string; value: number; target: number }>; bands?: Array<{ name: string; upTo: number }>; unit?: string; to?: number }
function Bullets({ data }: { data: BulletData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const bands = data.bands ?? [];
  const top = data.to ?? Math.max(...data.rows.flatMap((r) => [r.value, r.target]), ...bands.map((b) => b.upTo), 1);
  const [x0, x1] = [150, W - 16];
  const x = (v: number) => x0 + ((x1 - x0) * Math.min(Math.max(v, 0), top)) / top;
  return (
    <Svg h={data.rows.length * 44 + 30}>
      {data.rows.map((r, i) => {
        const y = 6 + i * 44;
        return (
          <g key={r.name}>
            <text x={x0 - 10} y={y + 20} textAnchor="end" className={label}>{fit(r.name, 20)}</text>
            <rect x={x0} y={y} width={x1 - x0} height={30} className="fill-heat-0" />
            {[...bands].reverse().map((b, bi) => <rect key={b.name} x={x0} y={y} width={x(b.upTo) - x0} height={30} className={['fill-heat-0', 'fill-heat-1', 'fill-heat-2'][Math.max(0, bands.length - 1 - bi)] ?? 'fill-heat-0'} tabIndex={0} data-value={`${b.name}: up to ${show(b.upTo, data.unit)}`} aria-label={`${b.name}: up to ${show(b.upTo, data.unit)}`}><title>{`${b.name}: up to ${show(b.upTo, data.unit)}`}</title></rect>)}
            <rect x={x0} y={y + 10} width={Math.max(x(r.value) - x0, 1)} height={10} className={fillOf(0)} tabIndex={0} data-value={`${r.name} · ${show(r.value, data.unit)} against a target of ${show(r.target, data.unit)}`} aria-label={`${r.name} · ${show(r.value, data.unit)} against a target of ${show(r.target, data.unit)}`}><title>{`${r.name} · ${show(r.value, data.unit)} against a target of ${show(r.target, data.unit)}`}</title></rect>
            <rect x={x(r.target) - 2} y={y + 3} width={4} height={24} className="fill-ink" />
            <text x={x0} y={y + 42} className={tick}>{show(r.value, data.unit)} · target {show(r.target, data.unit)}</text>
          </g>
        );
      })}
      {marks(0, top).map((m) => <text key={m} x={x(m)} y={data.rows.length * 44 + 22} textAnchor="middle" className={tick}>{show(m, data.unit)}</text>)}
    </Svg>
  );
}

export const COMPARE = {
  column: { id: 'column', name: 'Bar Chart', needs: 'Rows, and one series with a value for every row. Drawn as upright bars.', check: (d) => checkSeries(d, { exactly: 1 }), table: seriesTable, legend: seriesLegend, Draw: Columns } satisfies KindDef<SeriesData>,
  multi_set_bar: { id: 'multi_set_bar', name: 'Multi-set Bar Chart', needs: 'Rows, and two to eight series, each with a value for every row.', check: (d) => checkSeries(d, { min: 2 }), table: seriesTable, legend: seriesLegend, Draw: Columns } satisfies KindDef<SeriesData>,
  line: { id: 'line', name: 'Line Graph', needs: 'At least two rows in order (such as dates), and one to eight series, each with a value for every row.', check: (d) => checkSeries(d, { minRows: 2 }), table: seriesTable, legend: seriesLegend, Draw: Lines } satisfies KindDef<SeriesData>,
  area: { id: 'area', name: 'Area Graph', needs: 'At least two rows in order, and one series with a value for every row.', check: (d) => checkSeries(d, { exactly: 1, minRows: 2 }), table: seriesTable, legend: seriesLegend, Draw: ({ data }) => <Lines data={data} fillUnder /> } satisfies KindDef<SeriesData>,
  stacked_area: { id: 'stacked_area', name: 'Stacked Area Graph', needs: 'At least two rows in order, and two to eight series of amounts that are not below zero.', check: (d) => checkSeries(d, { min: 2, minRows: 2, notNegative: true }), table: seriesTable, legend: seriesLegend, Draw: Stacked } satisfies KindDef<SeriesData>,
  bullet: {
    id: 'bullet', name: 'Bullet Graph', needs: 'Rows, each with a name, a value and a target, all on one scale; and up to three named bands, each with where it ends.',
    check: (d) => {
      if (!d || !isList(d.rows) || d.rows.length === 0) return 'This chart needs a list of rows, each with a name, a value and a target.';
      for (const r of d.rows) { if (!r || !isText(r.name)) return 'Every row needs a name.'; if (!isNum(r.value) || !isNum(r.target)) return `The row "${r.name}" needs a value and a target, both numbers.`; if (r.value < 0 || r.target < 0) return `The row "${r.name}" holds a value below zero, which this chart cannot show.`; }
      if ((d.bands ?? []).length > 3) return `A bullet graph has at most three bands; it was given ${d.bands!.length}.`;
      if ((d.bands ?? []).some((b, i, all) => !isText(b.name) || !isNum(b.upTo) || (i > 0 && b.upTo <= all[i - 1]!.upTo))) return 'Each band needs a name and where it ends, and the bands must be in rising order.';
      return null;
    },
    table: (d) => ({ head: ['', 'Value', 'Target', ...(d.bands ?? []).map((b) => `${b.name} up to`)], rows: d.rows.map((r) => [r.name, show(r.value, d.unit), show(r.target, d.unit), ...(d.bands ?? []).map((b) => show(b.upTo, d.unit))]) }),
    Draw: Bullets,
  } satisfies KindDef<BulletData>,
  span: { id: 'span', name: 'Span Chart', needs: 'Rows, each with a name, a low end and a high end.', check: (d) => checkRanges(d, false), table: (d) => ({ head: ['', 'From', 'To'], rows: d.rows.map((r) => [r.name, show(r.from, d.unit), show(r.to, d.unit)]) }), Draw: ({ data }) => <Ranges data={data} bars /> } satisfies KindDef<RangeData>,
  radial_bar: { id: 'radial_bar', name: 'Radial Bar Chart', needs: 'Up to twelve rows, and one series of amounts that are not below zero.', check: (d) => checkSeries(d, { exactly: 1, notNegative: true }) ?? (d.rows.length > 12 ? `A radial bar chart shows at most 12 rows; it was given ${d.rows.length}.` : null), table: seriesTable, Draw: RadialBars } satisfies KindDef<SeriesData>,
  radial_column: { id: 'radial_column', name: 'Radial Column Chart', needs: 'At least three rows around the circle, and one series of amounts that are not below zero.', check: (d) => checkSeries(d, { exactly: 1, notNegative: true, minRows: 3 }), table: seriesTable, Draw: RadialColumns } satisfies KindDef<SeriesData>,
  population_pyramid: { id: 'population_pyramid', name: 'Population Pyramid', needs: 'Rows (such as age bands), and exactly two series of amounts that are not below zero, one drawn to each side.', check: (d) => checkSeries(d, { exactly: 2, notNegative: true }), table: seriesTable, legend: seriesLegend, Draw: Pyramid } satisfies KindDef<SeriesData>,
  error_bars: { id: 'error_bars', name: 'Error Bars', needs: 'Rows, each with a name, a value, and the low and high ends around it.', check: (d) => checkRanges(d, true), table: (d) => ({ head: ['', 'Value', 'Low', 'High'], rows: d.rows.map((r) => [r.name, show(r.value, d.unit), show(r.from, d.unit), show(r.to, d.unit)]) }), Draw: ({ data }) => <Ranges data={data} bars={false} /> } satisfies KindDef<RangeData>,
};
export { RadialColumns, Stacked };
