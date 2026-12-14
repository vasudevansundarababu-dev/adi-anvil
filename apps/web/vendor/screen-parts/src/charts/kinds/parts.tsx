import { pack, partition, treemap, type HierarchyCircularNode, type HierarchyRectangularNode } from 'd3-hierarchy';
import type { SeriesData } from '../chart-data';
import { arcPath, checkSeries, fit, isList, isNum, isText, label, polar, seriesLegend, seriesTable, show, Svg, sum, tick, W, type KindDef, type TableData, useSeries } from '../kit';
import { RadialColumns } from './compare';
import { branchIndex, checkTree, sized, totalOf, treeLegend, treeTable, type TreeData } from './tree-data';

/** Batch 2 of the catalogue: parts of a whole. */

/** Named amounts that together make a whole. */
export interface PartsData { parts: Array<{ name: string; value: number }>; unit?: string; /** For dot matrix and pictogram: how much one mark stands for. */ each?: number }

function checkParts(d: PartsData, want: { max?: number; marks?: number } = {}): string | null {
  if (!d || !isList(d.parts) || d.parts.length === 0) return 'This chart needs a list of parts, each with a name and a value.';
  if (d.parts.length > (want.max ?? 8)) return `This chart shows at most ${want.max ?? 8} parts, one for each series colour; it was given ${d.parts.length}.`;
  for (const p of d.parts) {
    if (!p || !isText(p.name)) return 'Every part needs a name.';
    if (!isNum(p.value)) return `The part "${p.name}" needs its value as a number.`;
    if (p.value < 0) return `The part "${p.name}" has a value below zero, which cannot be a part of a whole.`;
  }
  if (sum(d.parts.map((p) => p.value)) <= 0) return 'The parts add up to nothing, so there is no whole to show.';
  if (want.marks) {
    const each = d.each ?? 1;
    if (!isNum(each) || each <= 0) return 'What one mark stands for must be a number above zero.';
    for (const p of d.parts) if (Math.abs(p.value / each - Math.round(p.value / each)) > 1e-9) return `The part "${p.name}" (${p.value}) is not a whole number of marks when one mark stands for ${each}.`;
    const count = sum(d.parts.map((p) => p.value / each));
    if (count > want.marks) return `This chart would need ${Math.round(count)} marks; it shows at most ${want.marks}. Let one mark stand for more.`;
  }
  return null;
}
const share = (v: number, whole: number) => `${Math.round((v / whole) * 1000) / 10}%`;
const partsTable = (d: PartsData): TableData => { const whole = sum(d.parts.map((p) => p.value)); return { head: ['', 'Value', 'Share'], rows: d.parts.map((p) => [p.name, show(p.value, d.unit), share(p.value, whole)]) }; };
const partsLegend = (d: PartsData) => (d.parts.length > 1 ? d.parts.map((p) => p.name) : []);

function Pie({ data, hole = 0 }: { data: PartsData; hole?: number }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const whole = sum(data.parts.map((p) => p.value));
  const [cx, cy, r] = [W / 2, 150, 120];
  let at = 0;
  return (
    <Svg h={300}>
      {data.parts.map((p, i) => {
        const from = at;
        at += p.value / whole;
        if (p.value === 0) return null;
        const [lx, ly] = polar(cx, cy, r + 14, (from + at) / 2);
        return (
          <g key={p.name}>
            <path d={arcPath(cx, cy, hole, r, from, at)} className={`${fillOf(i)} stroke-panel stroke-2`} tabIndex={0} data-value={`${p.name} · ${show(p.value, data.unit)} · ${share(p.value, whole)}`} aria-label={`${p.name} · ${show(p.value, data.unit)} · ${share(p.value, whole)}`}><title>{`${p.name} · ${show(p.value, data.unit)} · ${share(p.value, whole)}`}</title></path>
            <text x={lx} y={ly + 4} textAnchor={lx < cx - 5 ? 'end' : lx > cx + 5 ? 'start' : 'middle'} className={label}>{fit(p.name, 14)} {share(p.value, whole)}</text>
          </g>
        );
      })}
      {hole ? <text x={cx} y={cy + 5} textAnchor="middle" className={label}>{show(whole, data.unit)}</text> : null}
    </Svg>
  );
}

function Marimekko({ data }: { data: SeriesData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const totals = data.rows.map((_, ri) => sum(data.series.map((s) => s.values[ri] ?? 0)));
  const whole = sum(totals);
  const [x0, x1, y0, y1] = [10, W - 10, 250, 20];
  let x = x0;
  return (
    <Svg h={280}>
      {data.rows.map((row, ri) => {
        const w = ((x1 - x0) * totals[ri]!) / whole;
        const left = x;
        x += w;
        let y = y0;
        return (
          <g key={row}>
            {data.series.map((sr, si) => {
              const h = totals[ri] ? ((y0 - y1) * (sr.values[ri] ?? 0)) / totals[ri]! : 0;
              y -= h;
              return h > 0 ? (
                <g key={sr.name}>
                  <rect x={left + 1} y={y + 1} width={Math.max(w - 2, 1)} height={Math.max(h - 2, 1)} className={fillOf(si)} tabIndex={0} data-value={`${row} · ${sr.name} · ${show(sr.values[ri], data.unit)} (${share(sr.values[ri] ?? 0, totals[ri]!)} of ${row})`} aria-label={`${row} · ${sr.name} · ${show(sr.values[ri], data.unit)} (${share(sr.values[ri] ?? 0, totals[ri]!)} of ${row})`}><title>{`${row} · ${sr.name} · ${show(sr.values[ri], data.unit)} (${share(sr.values[ri] ?? 0, totals[ri]!)} of ${row})`}</title></rect>
                  {w > 44 && h > 16 ? <text x={left + w / 2} y={y + h / 2 + 4} textAnchor="middle" className="fill-panel font-sans text-xs">{show(sr.values[ri], data.unit)}</text> : null}
                </g>
              ) : null;
            })}
            <text x={left + w / 2} y={y0 + 16} textAnchor="middle" className={label}>{fit(row, Math.max(2, Math.floor(w / 7)))}</text>
            <text x={left + w / 2} y={y1 - 6} textAnchor="middle" className={tick}>{share(totals[ri]!, whole)}</text>
          </g>
        );
      })}
    </Svg>
  );
}

function DotMatrix({ data }: { data: PartsData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const each = data.each ?? 1;
  const dots = data.parts.flatMap((p, i) => Array.from({ length: Math.round(p.value / each) }, () => i));
  const perRow = 25;
  const size = (W - 20) / perRow;
  return (
    <Svg h={Math.ceil(dots.length / perRow) * size + 28}>
      {dots.map((part, i) => <circle key={i} cx={10 + (i % perRow) * size + size / 2} cy={Math.floor(i / perRow) * size + size / 2} r={size / 2 - 2.5} className={fillOf(part)} tabIndex={0} data-value={`${data.parts[part]!.name}`} aria-label={`${data.parts[part]!.name}`}><title>{`${data.parts[part]!.name}`}</title></circle>)}
      <text x={10} y={Math.ceil(dots.length / perRow) * size + 18} className={tick}>One dot stands for {show(each, data.unit)}. {data.parts.map((p) => `${p.name}: ${show(p.value, data.unit)}`).join(' · ')}</text>
    </Svg>
  );
}

function Pictogram({ data }: { data: PartsData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const each = data.each ?? 1;
  const [x0, size] = [150, 18];
  return (
    <Svg h={data.parts.length * 34 + 24}>
      {data.parts.map((p, i) => {
        const y = 4 + i * 34;
        const count = Math.round(p.value / each);
        return (
          <g key={p.name} tabIndex={0} data-value={`${p.name} · ${show(p.value, data.unit)}`} aria-label={`${p.name} · ${show(p.value, data.unit)}`}>
            <title>{`${p.name} · ${show(p.value, data.unit)}`}</title>
            <text x={x0 - 10} y={y + 18} textAnchor="end" className={label}>{fit(p.name, 20)}</text>
            {Array.from({ length: count }, (_, k) => (
              <g key={k} className={fillOf(i)}>
                <circle cx={x0 + k * size + 7} cy={y + 5} r={4} />
                <path d={`M${x0 + k * size + 1},${y + 26} v-9 a6,6 0 0 1 12,0 v9 z`} />
              </g>
            ))}
            <text x={x0 + count * size + 6} y={y + 18} className={tick}>{show(p.value, data.unit)}</text>
          </g>
        );
      })}
      <text x={x0} y={data.parts.length * 34 + 18} className={tick}>One figure stands for {show(each, data.unit)}.</text>
    </Svg>
  );
}

function ProportionalArea({ data }: { data: PartsData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const top = Math.max(...data.parts.map((p) => p.value));
  const slot = (W - 20) / data.parts.length;
  const rMax = Math.min(slot / 2 - 4, 90);
  /** The area of the circle, not its width, carries the value. */
  const radius = (v: number) => rMax * Math.sqrt(v / top);
  return (
    <Svg h={rMax * 2 + 50}>
      {data.parts.map((p, i) => (
        <g key={p.name}>
          <circle cx={10 + slot * (i + 0.5)} cy={rMax + 6} r={Math.max(radius(p.value), 1)} className={fillOf(i)} tabIndex={0} data-value={`${p.name} · ${show(p.value, data.unit)}`} aria-label={`${p.name} · ${show(p.value, data.unit)}`}><title>{`${p.name} · ${show(p.value, data.unit)}`}</title></circle>
          <text x={10 + slot * (i + 0.5)} y={rMax * 2 + 24} textAnchor="middle" className={label}>{fit(p.name, Math.max(3, Math.floor(slot / 7)))}</text>
          <text x={10 + slot * (i + 0.5)} y={rMax * 2 + 40} textAnchor="middle" className={tick}>{show(p.value, data.unit)}</text>
        </g>
      ))}
    </Svg>
  );
}

function Treemap({ data }: { data: TreeData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const H = 340;
  const root = treemap<TreeData>().size([W, H]).paddingInner(2).paddingTop((n) => (n.depth === 1 ? 16 : 0)).round(true)(sized(data));
  const nodes = root.descendants() as Array<HierarchyRectangularNode<TreeData>>;
  return (
    <Svg h={H}>
      {nodes.filter((n) => n.depth === 1).map((n) => <text key={`b-${n.data.name}`} x={n.x0 + 2} y={n.y0 + 12} className={label}>{fit(n.data.name, Math.max(2, Math.floor((n.x1 - n.x0) / 7)))}</text>)}
      {nodes.filter((n) => !n.children).map((n, i) => (
        <g key={`${i}-${n.data.name}`}>
          <rect x={n.x0} y={n.y0} width={Math.max(n.x1 - n.x0, 1)} height={Math.max(n.y1 - n.y0, 1)} rx={2} className={fillOf(branchIndex(n, data))} tabIndex={0} data-value={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`} aria-label={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`}><title>{`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`}</title></rect>
          {n.x1 - n.x0 > 50 && n.y1 - n.y0 > 30 ? <><text x={n.x0 + 4} y={n.y0 + 14} className="fill-panel font-sans text-xs">{fit(n.data.name, Math.floor((n.x1 - n.x0 - 6) / 7))}</text><text x={n.x0 + 4} y={n.y0 + 28} className="fill-panel font-sans text-xs">{show(n.value, data.unit)}</text></> : null}
        </g>
      ))}
    </Svg>
  );
}

function Sunburst({ data }: { data: TreeData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const root = partition<TreeData>().size([1, 1])(sized(data));
  const nodes = root.descendants() as Array<HierarchyRectangularNode<TreeData>>;
  const [cx, cy, r] = [W / 2, 170, 160];
  const rings = root.height + 1;
  return (
    <Svg h={340}>
      {nodes.filter((n) => n.depth > 0).map((n, i) => {
        const [r0, r1] = [(n.depth / rings) * r, ((n.depth + 1) / rings) * r];
        const [lx, ly] = polar(cx, cy, (r0 + r1) / 2, (n.x0 + n.x1) / 2);
        return (
          <g key={`${i}-${n.data.name}`}>
            <path d={arcPath(cx, cy, r0, r1, n.x0, n.x1)} className={`${fillOf(branchIndex(n, data))} stroke-panel ${n.depth > 1 ? 'opacity-75' : ''}`} tabIndex={0} data-value={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`} aria-label={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`}><title>{`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`}</title></path>
            {n.x1 - n.x0 > 0.06 ? <text x={lx} y={ly + 4} textAnchor="middle" className="fill-panel font-sans text-xs">{fit(n.data.name, 9)}</text> : null}
          </g>
        );
      })}
      <text x={cx} y={cy + 4} textAnchor="middle" className={label}>{fit(data.name, 10)}</text>
    </Svg>
  );
}

function CirclePacking({ data }: { data: TreeData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const H = 360;
  const root = pack<TreeData>().size([W, H]).padding(4)(sized(data));
  const nodes = root.descendants() as Array<HierarchyCircularNode<TreeData>>;
  return (
    <Svg h={H}>
      {nodes.map((n, i) => (
        <g key={`${i}-${n.data.name}`}>
          <circle cx={n.x} cy={n.y} r={Math.max(n.r, 1)} className={n.children ? 'fill-heat-0 stroke-line' : fillOf(branchIndex(n, data))} tabIndex={0} data-value={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`} aria-label={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`}><title>{`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')} · ${show(n.value, data.unit)}`}</title></circle>
          {!n.children && n.r > 20 ? <text x={n.x} y={n.y + 4} textAnchor="middle" className="fill-panel font-sans text-xs">{fit(n.data.name, Math.floor((n.r * 2) / 7))}</text> : null}
        </g>
      ))}
    </Svg>
  );
}

const withValues = { values: true } as const;
export const PARTS = {
  pie: { id: 'pie', name: 'Pie Chart', needs: 'Two to eight parts, each with a name and a value that is not below zero, adding up to more than nothing.', check: (d) => checkParts(d) ?? (d.parts.length < 2 ? 'A whole needs at least two parts to compare.' : null), table: partsTable, legend: partsLegend, Draw: Pie } satisfies KindDef<PartsData>,
  donut: { id: 'donut', name: 'Donut Chart', needs: 'Two to eight parts, each with a name and a value that is not below zero. The total is shown in the middle.', check: (d) => checkParts(d) ?? (d.parts.length < 2 ? 'A whole needs at least two parts to compare.' : null), table: partsTable, legend: partsLegend, Draw: ({ data }) => <Pie data={data} hole={64} /> } satisfies KindDef<PartsData>,
  marimekko: { id: 'marimekko', name: 'Marimekko Chart', needs: 'Rows, each drawn as a column as wide as its total, and two to eight series of amounts that are not below zero, stacked inside each column.', check: (d) => checkSeries(d, { min: 2, notNegative: true }) ?? (sum(d.series.flatMap((s) => s.values)) <= 0 ? 'The amounts add up to nothing, so there is no whole to show.' : null), table: seriesTable, legend: seriesLegend, Draw: Marimekko } satisfies KindDef<SeriesData>,
  dot_matrix: { id: 'dot_matrix', name: 'Dot Matrix Chart', needs: 'Up to eight parts with whole-number counts, and how much one dot stands for. At most 500 dots.', check: (d) => checkParts(d, { marks: 500 }), table: partsTable, legend: partsLegend, Draw: DotMatrix } satisfies KindDef<PartsData>,
  pictogram: { id: 'pictogram', name: 'Pictogram Chart', needs: 'Up to eight parts with whole-number counts, and how much one figure stands for. At most 20 figures for a part.', check: (d) => checkParts(d, { marks: 160 }) ?? (d.parts.some((p) => p.value / (d.each ?? 1) > 20) ? 'A part would need more than 20 figures. Let one figure stand for more.' : null), table: partsTable, legend: partsLegend, Draw: Pictogram } satisfies KindDef<PartsData>,
  proportional_area: { id: 'proportional_area', name: 'Proportional Area Chart', needs: 'Up to eight things, each with a name and a value above zero. The area of each circle carries its value.', check: (d) => checkParts(d) ?? (d.parts.some((p) => p.value <= 0) ? 'Every value must be above zero to have an area.' : null), table: partsTable, legend: partsLegend, Draw: ProportionalArea } satisfies KindDef<PartsData>,
  nightingale_rose: { id: 'nightingale_rose', name: 'Nightingale Rose Chart', needs: 'Three to twelve rows around the circle, and one series of amounts that are not below zero. The area of each wedge carries its value.', check: (d) => checkSeries(d, { exactly: 1, notNegative: true, minRows: 3 }) ?? (d.rows.length > 12 ? `A rose shows at most 12 rows; it was given ${d.rows.length}.` : null), table: seriesTable, Draw: ({ data }) => <RadialColumns data={data} rose /> } satisfies KindDef<SeriesData>,
  treemap: { id: 'treemap', name: 'Treemap', needs: 'One whole with up to eight parts, which may have parts of their own (four levels at most). Each lowest part has a value above zero.', check: (d) => checkTree(d, withValues), table: treeTable, legend: treeLegend, Draw: Treemap } satisfies KindDef<TreeData>,
  sunburst: { id: 'sunburst', name: 'Sunburst Diagram', needs: 'One whole with up to eight parts, which may have parts of their own (four levels at most). Each lowest part has a value above zero.', check: (d) => checkTree(d, withValues), table: treeTable, legend: treeLegend, Draw: Sunburst } satisfies KindDef<TreeData>,
  circle_packing: { id: 'circle_packing', name: 'Circle Packing', needs: 'One whole with up to eight parts, which may have parts of their own (four levels at most). Each lowest part has a value above zero.', check: (d) => checkTree(d, withValues), table: treeTable, legend: treeLegend, Draw: CirclePacking } satisfies KindDef<TreeData>,
};
export { totalOf };
