import { Axes, fit, frame, grid, isList, isNum, isText, label, marks, pathOf, show, span, Svg, tick, W, type KindDef, type TableData, useSeries } from '../kit';
import { binValues, density, fiveNumbers, stemsAndLeaves } from './stats';

/** Batch 3 of the catalogue: how values are spread. */

/** One or more named groups of raw values. */
export interface ValuesData { groups: Array<{ name: string; values: number[] }>; unit?: string; /** For a histogram: how many bins. */ bins?: number }

function checkValues(d: ValuesData, want: { exactly?: number; atLeast: number; whole?: boolean }): string | null {
  if (!d || !isList(d.groups) || d.groups.length === 0) return 'This chart needs one or more named groups, each with a list of values.';
  if (want.exactly !== undefined && d.groups.length !== want.exactly) return `This chart needs exactly ${want.exactly} group of values; it was given ${d.groups.length}.`;
  if (d.groups.length > 8) return `This chart shows at most 8 groups, one for each series colour; it was given ${d.groups.length}.`;
  for (const g of d.groups) {
    if (!g || !isText(g.name)) return 'Every group needs a name.';
    if (!isList(g.values) || !g.values.every(isNum)) return `The group "${g.name}" holds something that is not a number.`;
    if (g.values.length < want.atLeast) return `The group "${g.name}" has ${g.values.length} values. This chart needs at least ${want.atLeast} to show a spread.`;
    if (want.whole && g.values.some((v) => v < 0 || !Number.isInteger(v))) return `The group "${g.name}" holds a value that is not a whole number of zero or more.`;
  }
  return null;
}
const all = (d: ValuesData) => d.groups.flatMap((g) => g.values);
const valuesLegend = (d: ValuesData) => (d.groups.length > 1 ? d.groups.map((g) => g.name) : []);
const fiveTable = (d: ValuesData): TableData => ({ head: ['', 'Values', 'Lowest', 'Lower quarter', 'Middle', 'Upper quarter', 'Highest'], rows: d.groups.map((g) => { const f = fiveNumbers(g.values); return [g.name, String(g.values.length), show(f.lowest, d.unit), show(f.lowerQuarter, d.unit), show(f.middle, d.unit), show(f.upperQuarter, d.unit), show(f.highest, d.unit)]; }) });
/**
 * The curves the two shape kinds draw, worked out once and used both for the drawing and for what is reported, so the
 * peak in the table and in the value is the peak that is drawn. The density plot draws every group on one shared
 * range; the violin draws each group from its lowest value to its highest.
 */
export function densityCurves(d: ValuesData) {
  const values = d.groups.flatMap((g) => g.values);
  const [lo, hi] = [Math.min(...values), Math.max(...values)];
  const pad = (hi - lo) * 0.1 || 1;
  return { from: lo - pad, to: hi + pad, curves: d.groups.map((g) => density(g.values, lo - pad, hi + pad)) };
}
export const violinCurve = (values: number[]) => density(values, Math.min(...values), Math.max(...values), 30);
const peakOf = (curve: Array<{ at: number; height: number }>) => curve.reduce((a, c) => (c.height > a.height ? c : a));
/** The five numbers, and where the drawn curve is highest, for the kinds that draw the shape of the spread. */
const shapeTable = (peaks: (d: ValuesData) => number[]) => (d: ValuesData): TableData => { const t = fiveTable(d); const at = peaks(d); return { head: [...t.head, 'Thickest near'], rows: t.rows.map((r, i) => [...r, show(at[i], d.unit)]) }; };
const densityPeaks = (d: ValuesData) => densityCurves(d).curves.map((c) => peakOf(c).at);
const violinPeaks = (d: ValuesData) => d.groups.map((g) => peakOf(violinCurve(g.values)).at);

function Histogram({ data }: { data: ValuesData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const bins = binValues(data.groups[0]!.values, data.bins);
  const s = span(bins.map((b) => b.count));
  const f = frame(bins.length, s);
  return (
    <Svg h={f.h}>
      <Axes f={f} scale={s} rows={bins.map((b) => show(b.from))} every={Math.ceil(bins.length / 8)} />
      {bins.map((b, i) => (
        <g key={i}>
          <rect x={f.x(i) - f.band / 2 + 0.5} y={f.y(b.count)} width={f.band - 1} height={Math.max(f.y0 - f.y(b.count), 0)} className={fillOf(0)} tabIndex={0} data-value={`${show(b.from, data.unit)} to ${show(b.to, data.unit)} · ${b.count} values`} aria-label={`${show(b.from, data.unit)} to ${show(b.to, data.unit)} · ${b.count} values`}><title>{`${show(b.from, data.unit)} to ${show(b.to, data.unit)} · ${b.count} values`}</title></rect>
          {b.count ? <text x={f.x(i)} y={f.y(b.count) - 3} textAnchor="middle" className={tick}>{b.count}</text> : null}
        </g>
      ))}
    </Svg>
  );
}

function Boxes({ data, violin = false }: { data: ValuesData; violin?: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const s = span(all(data), Math.min(...all(data)) >= 0 ? undefined : Math.min(...all(data)));
  const f = frame(data.groups.length, s);
  const half = Math.min(f.band * 0.32, 44);
  return (
    <Svg h={f.h}>
      <Axes f={f} scale={s} rows={data.groups.map((g) => g.name)} unit={data.unit} />
      {data.groups.map((g, i) => {
        const n = fiveNumbers(g.values);
        const x = f.x(i);
        const tip = `${g.name} · lowest ${show(n.lowest, data.unit)}, lower quarter ${show(n.lowerQuarter, data.unit)}, middle ${show(n.middle, data.unit)}, upper quarter ${show(n.upperQuarter, data.unit)}, highest ${show(n.highest, data.unit)}`;
        if (violin) {
          const curve = violinCurve(g.values);
          const top = Math.max(...curve.map((c) => c.height)) || 1;
          const shapeTip = `${tip}; thickest near ${show(peakOf(curve).at, data.unit)}`;
          const right = curve.map((c) => [x + (half * c.height) / top, f.y(c.at)] as [number, number]);
          const left = curve.map((c) => [x - (half * c.height) / top, f.y(c.at)] as [number, number]).reverse();
          return (
            <g key={g.name}>
              <path d={pathOf([...right, ...left], true)} className={`${fillOf(i)} opacity-75`} tabIndex={0} data-value={shapeTip} aria-label={shapeTip}><title>{shapeTip}</title></path>
              <line x1={x} y1={f.y(n.upperQuarter)} x2={x} y2={f.y(n.lowerQuarter)} className="stroke-ink stroke-2" />
              <circle cx={x} cy={f.y(n.middle)} r={4} className="fill-panel stroke-ink stroke-2" />
              <text x={x + half + 4} y={f.y(n.middle) + 4} className={tick}>{show(n.middle, data.unit)}</text>
            </g>
          );
        }
        return (
          <g key={g.name}>
            <line x1={x} y1={f.y(n.highest)} x2={x} y2={f.y(n.lowest)} className="stroke-ink" />
            <line x1={x - half / 2} y1={f.y(n.highest)} x2={x + half / 2} y2={f.y(n.highest)} className="stroke-ink" />
            <line x1={x - half / 2} y1={f.y(n.lowest)} x2={x + half / 2} y2={f.y(n.lowest)} className="stroke-ink" />
            <rect x={x - half} y={f.y(n.upperQuarter)} width={half * 2} height={Math.max(f.y(n.lowerQuarter) - f.y(n.upperQuarter), 1)} className={`${fillOf(i)} stroke-ink`} tabIndex={0} data-value={`${tip}`} aria-label={`${tip}`}><title>{`${tip}`}</title></rect>
            <line x1={x - half} y1={f.y(n.middle)} x2={x + half} y2={f.y(n.middle)} className="stroke-ink stroke-2" />
            <text x={x + half + 4} y={f.y(n.middle) + 4} className={tick}>{show(n.middle, data.unit)}</text>
          </g>
        );
      })}
    </Svg>
  );
}

function Density({ data }: { data: ValuesData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const [lo, hi] = [Math.min(...all(data)), Math.max(...all(data))];
  const { curves } = densityCurves(data);
  const pad = (hi - lo) * 0.1 || 1;
  const top = Math.max(...curves.flat().map((c) => c.height)) || 1;
  const [x0, x1, y0, y1] = [20, W - 20, 250, 16];
  const x = (v: number) => x0 + ((x1 - x0) * (v - (lo - pad))) / (hi - lo + 2 * pad);
  return (
    <Svg h={290}>
      {marks(lo, hi).map((m) => <g key={m}><line x1={x(m)} y1={y1} x2={x(m)} y2={y0} className={grid} /><text x={x(m)} y={y0 + 16} textAnchor="middle" className={tick}>{show(m, data.unit)}</text></g>)}
      {curves.map((curve, i) => {
        const pts = curve.map((c) => [x(c.at), y0 - ((y0 - y1) * c.height) / top] as [number, number]);
        const peak = peakOf(curve);
        const near = peak.at;
        return (
          <g key={data.groups[i]!.name}>
            <path d={`${pathOf(pts)} L${x1},${y0} L${x0},${y0} Z`} className={`${fillOf(i)} opacity-30`} />
            <path d={pathOf(pts)} className={`fill-none stroke-2 ${strokeOf(i)}`} tabIndex={0} data-value={`${data.groups[i]!.name} · ${data.groups[i]!.values.length} values, thickest near ${show(near, data.unit)}`} aria-label={`${data.groups[i]!.name} · ${data.groups[i]!.values.length} values, thickest near ${show(near, data.unit)}`}><title>{`${data.groups[i]!.name} · ${data.groups[i]!.values.length} values, thickest near ${show(near, data.unit)}`}</title></path>
            <text x={x(peak.at)} y={y0 - ((y0 - y1) * peak.height) / top - 4} textAnchor="middle" data-peak={show(near, data.unit)} className={label}>{fit(data.groups[i]!.name, 14)}</text>
          </g>
        );
      })}
      <line x1={x0} y1={y0} x2={x1} y2={y0} className="stroke-muted" />
    </Svg>
  );
}

/** A stem and leaf plot is made of figures, so it is drawn as text, not as a picture. */
function StemAndLeaf({ data }: { data: ValuesData }) {
  const rows = stemsAndLeaves(data.groups[0]!.values);
  return (
    <div data-text-plot className="w-full overflow-x-auto">
      <table className="border-collapse font-mono text-base tabular-nums text-ink">
        <thead><tr><th scope="col" className="border-b border-line px-3 py-1 text-right font-sans text-xs font-semibold uppercase text-muted">Stem</th><th scope="col" className="border-b border-line px-3 py-1 text-left font-sans text-xs font-semibold uppercase text-muted">Leaf</th></tr></thead>
        <tbody>{rows.map((r) => { const words = `Stem ${r.stem}: ${r.leaves.length ? r.leaves.map((l) => show(r.stem * 10 + l, data.unit)).join(', ') : 'no values'}`; return <tr key={r.stem} tabIndex={0} data-value={words} title={words} aria-label={words}><th scope="row" className="border-r border-ink px-3 py-0.5 text-right font-semibold">{r.stem}</th><td className="px-3 py-0.5 text-left tracking-widest">{r.leaves.join(' ') || ' '}</td></tr>; })}</tbody>
      </table>
      <p className="pt-2 font-sans text-sm text-muted">Key: {rows.find((r) => r.leaves.length)?.stem ?? 0} | {rows.find((r) => r.leaves.length)?.leaves[0] ?? 0} means {show((rows.find((r) => r.leaves.length)?.stem ?? 0) * 10 + (rows.find((r) => r.leaves.length)?.leaves[0] ?? 0), data.unit)}.</p>
    </div>
  );
}

/** Things counted one by one. */
export interface TallyData { counts: Array<{ name: string; count: number }> }
function Tally({ data }: { data: TallyData }) {
  const x0 = 150;
  return (
    <Svg h={data.counts.length * 34 + 6}>
      {data.counts.map((c, i) => {
        const y = 6 + i * 34;
        return (
          <g key={c.name} tabIndex={0} data-value={`${c.name} · ${c.count}`} aria-label={`${c.name} · ${c.count}`}>
            <title>{`${c.name} · ${c.count}`}</title>
            <text x={x0 - 10} y={y + 18} textAnchor="end" className={label}>{fit(c.name, 20)}</text>
            <g className="stroke-ink stroke-2">
              {Array.from({ length: c.count }, (_, k) => {
                const [five, inFive] = [Math.floor(k / 5), k % 5];
                const gx = x0 + five * 38;
                return inFive < 4 ? <line key={k} x1={gx + inFive * 6} y1={y + 2} x2={gx + inFive * 6} y2={y + 24} /> : <line key={k} x1={gx - 4} y1={y + 20} x2={gx + 22} y2={y + 6} />;
              })}
            </g>
            <text x={x0 + Math.ceil(c.count / 5) * 38 + 4} y={y + 18} className={tick}>{c.count}</text>
          </g>
        );
      })}
    </Svg>
  );
}

/** Things placed by two measures, with a third shown by the size of the bubble. */
export interface BubbleData { points: Array<{ name: string; x: number; y: number; size: number }>; xLabel: string; yLabel: string; sizeLabel: string; xUnit?: string; yUnit?: string; sizeUnit?: string }
function Bubbles({ data }: { data: BubbleData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const H = 320;
  const [x0, x1, y0, y1] = [64, W - 40, H - 46, 30];
  const sx = span(data.points.map((p) => p.x));
  const sy = span(data.points.map((p) => p.y));
  const top = Math.max(...data.points.map((p) => p.size));
  const px = (v: number) => x0 + ((x1 - x0) * (v - sx.from)) / (sx.to - sx.from);
  const py = (v: number) => y0 - ((y0 - y1) * (v - sy.from)) / (sy.to - sy.from);
  return (
    <Svg h={H}>
      {marks(sy.from, sy.to).map((m) => <g key={`y${m}`}><line x1={x0} y1={py(m)} x2={x1} y2={py(m)} className={grid} /><text x={x0 - 8} y={py(m) + 4} textAnchor="end" className={tick}>{show(m, data.yUnit)}</text></g>)}
      {marks(sx.from, sx.to).map((m) => <text key={`x${m}`} x={px(m)} y={y0 + 16} textAnchor="middle" className={tick}>{show(m, data.xUnit)}</text>)}
      <text x={(x0 + x1) / 2} y={H - 6} textAnchor="middle" className={label}>{data.xLabel}</text>
      <text x={14} y={(y0 + y1) / 2} textAnchor="middle" transform={`rotate(-90 14 ${(y0 + y1) / 2})`} className={label}>{data.yLabel}</text>
      {[...data.points].sort((a, b) => b.size - a.size).map((p) => (
        <g key={p.name}>
          <circle cx={px(p.x)} cy={py(p.y)} r={Math.max(28 * Math.sqrt(p.size / top), 2)} className={`${fillOf(0)} stroke-panel opacity-75`} tabIndex={0} data-value={`${p.name} · ${data.xLabel} ${show(p.x, data.xUnit)} · ${data.yLabel} ${show(p.y, data.yUnit)} · ${data.sizeLabel} ${show(p.size, data.sizeUnit)}`} aria-label={`${p.name} · ${data.xLabel} ${show(p.x, data.xUnit)} · ${data.yLabel} ${show(p.y, data.yUnit)} · ${data.sizeLabel} ${show(p.size, data.sizeUnit)}`}><title>{`${p.name} · ${data.xLabel} ${show(p.x, data.xUnit)} · ${data.yLabel} ${show(p.y, data.yUnit)} · ${data.sizeLabel} ${show(p.size, data.sizeUnit)}`}</title></circle>
          <text x={px(p.x)} y={py(p.y) + 4} textAnchor="middle" className={label}>{fit(p.name, 12)}</text>
        </g>
      ))}
      <text x={x1} y={14} textAnchor="end" className={tick}>The area of a bubble shows {data.sizeLabel.toLowerCase()}.</text>
    </Svg>
  );
}

export const DISTRIBUTION = {
  histogram: { id: 'histogram', name: 'Histogram', needs: 'One named group of at least five values. They are counted into equal bins, from the lowest value to the highest.', check: (d) => checkValues(d, { exactly: 1, atLeast: 5 }) ?? (d.bins !== undefined && (!Number.isInteger(d.bins) || d.bins < 3 || d.bins > 20) ? 'The number of bins must be a whole number from 3 to 20.' : null), table: (d) => ({ head: ['From', 'To', 'Values'], rows: binValues(d.groups[0]!.values, d.bins).map((b) => [show(b.from, d.unit), show(b.to, d.unit), String(b.count)]) }), Draw: Histogram } satisfies KindDef<ValuesData>,
  box_whisker: { id: 'box_whisker', name: 'Box and Whisker Plot', needs: 'One to eight named groups, each of at least five values. The box runs from the lower quarter to the upper quarter, with the middle marked; the whiskers reach the lowest and highest values.', check: (d) => checkValues(d, { atLeast: 5 }), table: fiveTable, legend: valuesLegend, Draw: Boxes } satisfies KindDef<ValuesData>,
  violin: { id: 'violin', name: 'Violin Plot', needs: 'One to eight named groups, each of at least five values. The width shows how thickly the values lie; the middle and the quarters are marked.', check: (d) => checkValues(d, { atLeast: 5 }), table: shapeTable(violinPeaks), legend: valuesLegend, Draw: ({ data }) => <Boxes data={data} violin /> } satisfies KindDef<ValuesData>,
  density: { id: 'density', name: 'Density Plot', needs: 'One to eight named groups, each of at least five values, all measured in the same unit.', check: (d) => checkValues(d, { atLeast: 5 }), table: shapeTable(densityPeaks), legend: valuesLegend, Draw: Density } satisfies KindDef<ValuesData>,
  stem_and_leaf: { id: 'stem_and_leaf', name: 'Stem and Leaf Plot', needs: 'One named group of at least two whole numbers of zero or more, at most 200 of them, no more than 30 tens apart.', check: (d) => checkValues(d, { exactly: 1, atLeast: 2, whole: true }) ?? (d.groups[0]!.values.length > 200 ? `A stem and leaf plot shows at most 200 values; it was given ${d.groups[0]!.values.length}.` : Math.floor(Math.max(...d.groups[0]!.values) / 10) - Math.floor(Math.min(...d.groups[0]!.values) / 10) > 30 ? 'The values are more than 30 tens apart, which is too many stems to read.' : null), table: (d) => ({ head: ['Stem', 'Leaves', 'Values'], rows: stemsAndLeaves(d.groups[0]!.values).map((r) => [String(r.stem), r.leaves.join(' '), String(r.leaves.length)]) }), Draw: StemAndLeaf } satisfies KindDef<ValuesData>,
  tally: {
    id: 'tally', name: 'Tally Chart', needs: 'Up to twelve things, each with a name and a whole-number count from 0 to 50.',
    check: (d) => {
      if (!d || !isList(d.counts) || d.counts.length === 0) return 'This chart needs a list of things, each with a name and a count.';
      if (d.counts.length > 12) return `A tally chart shows at most 12 things; it was given ${d.counts.length}.`;
      for (const c of d.counts) { if (!c || !isText(c.name)) return 'Every thing counted needs a name.'; if (!Number.isInteger(c.count) || c.count < 0) return `The count for "${c.name}" must be a whole number of zero or more.`; if (c.count > 50) return `The count for "${c.name}" is ${c.count}. A tally chart shows counts up to 50; use a bar chart for more.`; }
      return null;
    },
    table: (d) => ({ head: ['', 'Count'], rows: d.counts.map((c) => [c.name, String(c.count)]) }), Draw: Tally,
  } satisfies KindDef<TallyData>,
  bubble: {
    id: 'bubble', name: 'Bubble Chart', needs: 'Up to thirty things, each with a name, two measures that place it, and a third measure above zero shown by the area of its bubble; and a name for each of the three measures.',
    check: (d) => {
      if (!d || !isList(d.points) || d.points.length === 0) return 'This chart needs a list of things, each with a name and three measures.';
      if (!isText(d.xLabel) || !isText(d.yLabel) || !isText(d.sizeLabel)) return 'Each of the three measures needs a name: across, up, and the size of the bubble.';
      if (d.points.length > 30) return `A bubble chart shows at most 30 things; it was given ${d.points.length}.`;
      for (const p of d.points) { if (!p || !isText(p.name)) return 'Every bubble needs a name.'; if (!isNum(p.x) || !isNum(p.y) || !isNum(p.size)) return `"${p.name}" needs all three measures as numbers.`; if (p.size <= 0) return `"${p.name}" has a size of ${p.size}. The size must be above zero to have an area.`; }
      return null;
    },
    table: (d) => ({ head: ['', d.xLabel, d.yLabel, d.sizeLabel], rows: d.points.map((p) => [p.name, show(p.x, d.xUnit), show(p.y, d.yUnit), show(p.size, d.sizeUnit)]) }), Draw: Bubbles,
  } satisfies KindDef<BubbleData>,
};
