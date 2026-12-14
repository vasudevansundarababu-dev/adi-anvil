import { chord as chordLayout, ribbon } from 'd3-chord';
import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, type SimulationLinkDatum, type SimulationNodeDatum } from 'd3-force';
import { tree as treeLayout, hierarchy } from 'd3-hierarchy';
import { sankey, sankeyLeft, sankeyLinkHorizontal, type SankeyLink, type SankeyNode } from 'd3-sankey';
import { arcPath, fit, isList, isNum, isText, label, polar, show, Svg, sum, tick, W, type KindDef, type ListData, type TableData, useSeries } from '../kit';
import { branchIndex, checkTree, everyNode, type TreeData } from './tree-data';

/** Batch 5 of the catalogue: links, flows and ideas. */

/** Things, and the links between them. A link's value is how much flows along it, or how strong it is. */
export interface LinksData { nodes: Array<{ id: string; name: string; group?: string }>; links: Array<{ from: string; to: string; value?: number }>; unit?: string }

function checkLinks(d: LinksData, want: { maxNodes: number; values: boolean; noLoops?: boolean }): string | null {
  if (!d || !isList(d.nodes) || !isList(d.links)) return 'This chart needs a list of things and a list of the links between them.';
  if (d.nodes.length < 2) return 'This chart needs at least two things to link.';
  if (d.nodes.length > want.maxNodes) return `This chart shows at most ${want.maxNodes} things; it was given ${d.nodes.length}.`;
  if (d.links.length === 0) return 'This chart needs at least one link.';
  const ids = new Set<string>();
  for (const n of d.nodes) { if (!n || !isText(n.id) || !isText(n.name)) return 'Every thing needs an id and a name.'; if (ids.has(n.id)) return `The id "${n.id}" is used for more than one thing.`; ids.add(n.id); }
  for (const l of d.links) {
    if (!l || !ids.has(l.from) || !ids.has(l.to)) return `A link names "${String(l?.from)}" and "${String(l?.to)}", and one of them is not in the list of things.`;
    if (l.from === l.to) return `"${l.from}" is linked to itself, which this chart cannot show.`;
    if (want.values && (!isNum(l.value) || l.value <= 0)) return `The link from "${l.from}" to "${l.to}" needs a value above zero.`;
  }
  if (want.noLoops) {
    const next = new Map<string, string[]>();
    for (const l of d.links) next.set(l.from, [...(next.get(l.from) ?? []), l.to]);
    const state = new Map<string, 1 | 2>();
    const loops = (id: string): boolean => { if (state.get(id) === 1) return true; if (state.get(id) === 2) return false; state.set(id, 1); const found = (next.get(id) ?? []).some(loops); state.set(id, 2); return found; };
    if (d.nodes.some((n) => loops(n.id))) return 'The links go round in a loop. A flow must run one way, from start to finish.';
  }
  return null;
}
const nameOf = (d: LinksData, id: string) => d.nodes.find((n) => n.id === id)?.name ?? id;
/** One row for each link; then one for each thing no link touches, so nothing drawn is missing from the table. */
const linksTable = (d: LinksData): TableData => {
  const valued = d.links.some((l) => l.value !== undefined);
  const linked = new Set(d.links.flatMap((l) => [l.from, l.to]));
  return {
    head: ['From', 'To', ...(valued ? ['Value'] : [])],
    rows: [
      ...d.links.map((l) => [nameOf(d, l.from), nameOf(d, l.to), ...(valued ? [show(l.value, d.unit)] : [])]),
      ...d.nodes.filter((n) => !linked.has(n.id)).map((n) => [n.name, 'No link', ...(valued ? [''] : [])]),
    ],
  };
};
/** A network: one row for each thing, with its group and what it is linked to. */
const networkTable = (d: LinksData): TableData => ({
  head: ['', ...(groupsOf(d).length ? ['Group'] : []), 'Linked to'],
  rows: d.nodes.map((n) => {
    const others = d.links.flatMap((l) => (l.from === n.id ? [l.to] : l.to === n.id ? [l.from] : [])).map((id) => nameOf(d, id));
    return [n.name, ...(groupsOf(d).length ? [n.group ?? ''] : []), others.length ? others.join(', ') : 'No link'];
  }),
});
const groupsOf = (d: LinksData) => [...new Set(d.nodes.map((n) => n.group ?? ''))].filter(Boolean);

type FlowNode = SankeyNode<{ id: string; name: string }, { value: number }>;
type FlowLink = SankeyLink<{ id: string; name: string }, { value: number }>;
function Flow({ data, heads }: { data: LinksData; heads?: string[] }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const H = 320;
  const top = heads ? 22 : 6;
  const laid = sankey<{ id: string; name: string }, { value: number }>().nodeId((n) => n.id).nodeAlign(sankeyLeft).nodeWidth(12).nodePadding(12).extent([[2, top], [W - 2, H - 6]])({
    nodes: data.nodes.map((n) => ({ id: n.id, name: n.name })),
    links: data.links.map((l) => ({ source: l.from, target: l.to, value: l.value ?? 1 })),
  });
  const path = sankeyLinkHorizontal();
  const columns = [...new Set(laid.nodes.map((n) => n.x0 ?? 0))].sort((a, b) => a - b);
  return (
    <Svg h={H}>
      {heads?.map((h, i) => <text key={h} x={Math.min(Math.max((columns[i] ?? 0) + 6, 4), W - 4)} y={12} textAnchor={i === 0 ? 'start' : i === heads.length - 1 ? 'end' : 'middle'} className={label}>{fit(h, 20)}</text>)}
      {(laid.links as FlowLink[]).map((l, i) => <path key={i} d={path(l) ?? ''} strokeWidth={Math.max(l.width ?? 1, 1)} className={`fill-none ${strokeOf(0)} opacity-40`} tabIndex={0} data-value={`${(l.source as FlowNode).name} to ${(l.target as FlowNode).name} · ${show(l.value, data.unit)}`} aria-label={`${(l.source as FlowNode).name} to ${(l.target as FlowNode).name} · ${show(l.value, data.unit)}`}><title>{`${(l.source as FlowNode).name} to ${(l.target as FlowNode).name} · ${show(l.value, data.unit)}`}</title></path>)}
      {(laid.nodes as FlowNode[]).map((n) => {
        const right = (n.x0 ?? 0) > W / 2;
        return (
          <g key={n.id}>
            <rect x={n.x0} y={n.y0} width={(n.x1 ?? 0) - (n.x0 ?? 0)} height={Math.max((n.y1 ?? 0) - (n.y0 ?? 0), 1)} className="fill-ink" tabIndex={0} data-value={`${n.name} · ${show(n.value, data.unit)}`} aria-label={`${n.name} · ${show(n.value, data.unit)}`}><title>{`${n.name} · ${show(n.value, data.unit)}`}</title></rect>
            <text x={right ? (n.x0 ?? 0) - 5 : (n.x1 ?? 0) + 5} y={((n.y0 ?? 0) + (n.y1 ?? 0)) / 2 + 4} textAnchor={right ? 'end' : 'start'} className={label}>{fit(n.name, 18)} {show(n.value, data.unit)}</text>
          </g>
        );
      })}
    </Svg>
  );
}

/** Things counted by several features at once: each row is one mix of categories, one for each feature, and how many have it. */
export interface SetsData { dimensions: string[]; rows: Array<{ path: string[]; value: number }>; unit?: string }
const setsAsLinks = (d: SetsData): LinksData => {
  const nodes = new Map<string, { id: string; name: string }>();
  const links = new Map<string, { from: string; to: string; value: number }>();
  for (const r of d.rows) r.path.forEach((category, i) => {
    nodes.set(`${i}:${category}`, { id: `${i}:${category}`, name: category });
    if (i > 0) { const key = `${i - 1}:${r.path[i - 1]}>${i}:${category}`; links.set(key, { from: `${i - 1}:${r.path[i - 1]}`, to: `${i}:${category}`, value: (links.get(key)?.value ?? 0) + r.value }); }
  });
  return { nodes: [...nodes.values()], links: [...links.values()], unit: d.unit };
};

function Chord({ data }: { data: LinksData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const index = new Map(data.nodes.map((n, i) => [n.id, i]));
  const matrix = data.nodes.map(() => data.nodes.map(() => 0));
  for (const l of data.links) matrix[index.get(l.from)!]![index.get(l.to)!]! += l.value ?? 1;
  const laid = chordLayout().padAngle(0.04)(matrix);
  const [cx, cy, r] = [W / 2, 170, 130];
  const band = ribbon().radius(r - 2);
  const turn = (a: number) => a / (2 * Math.PI);
  return (
    <Svg h={340}>
      <g transform={`translate(${cx} ${cy})`}>
        {laid.map((c, i) => <path key={i} d={String(band(c as never) ?? '')} className={`${fillOf(c.source.index)} opacity-60`} tabIndex={0} data-value={`${data.nodes[c.source.index]!.name} to ${data.nodes[c.target.index]!.name} · ${show(c.source.value, data.unit)}${c.target.value ? `; back · ${show(c.target.value, data.unit)}` : ''}`} aria-label={`${data.nodes[c.source.index]!.name} to ${data.nodes[c.target.index]!.name} · ${show(c.source.value, data.unit)}${c.target.value ? `; back · ${show(c.target.value, data.unit)}` : ''}`}><title>{`${data.nodes[c.source.index]!.name} to ${data.nodes[c.target.index]!.name} · ${show(c.source.value, data.unit)}${c.target.value ? `; back · ${show(c.target.value, data.unit)}` : ''}`}</title></path>)}
      </g>
      {laid.groups.map((g) => {
        const [lx, ly] = polar(cx, cy, r + 26, turn((g.startAngle + g.endAngle) / 2));
        return (
          <g key={g.index}>
            <path d={arcPath(cx, cy, r, r + 12, turn(g.startAngle), turn(g.endAngle))} className={fillOf(g.index)} tabIndex={0} data-value={`${data.nodes[g.index]!.name} · ${show(g.value, data.unit)}`} aria-label={`${data.nodes[g.index]!.name} · ${show(g.value, data.unit)}`}><title>{`${data.nodes[g.index]!.name} · ${show(g.value, data.unit)}`}</title></path>
            <text x={lx} y={ly + 4} textAnchor={lx < cx - 5 ? 'end' : lx > cx + 5 ? 'start' : 'middle'} className={label}>{fit(data.nodes[g.index]!.name, 14)}</text>
          </g>
        );
      })}
    </Svg>
  );
}

function Ring({ data }: { data: LinksData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const [cx, cy, r] = [W / 2, 170, 125];
  const n = data.nodes.length;
  const at = new Map(data.nodes.map((node, i) => [node.id, polar(cx, cy, r, i / n)]));
  return (
    <Svg h={340}>
      {data.links.map((l, i) => { const [a, b] = [at.get(l.from)!, at.get(l.to)!]; return <path key={i} d={`M${a[0]},${a[1]} Q${cx},${cy} ${b[0]},${b[1]}`} className={`fill-none ${strokeOf(0)} opacity-60`} tabIndex={0} data-value={`${nameOf(data, l.from)} to ${nameOf(data, l.to)}`} aria-label={`${nameOf(data, l.from)} to ${nameOf(data, l.to)}`}><title>{`${nameOf(data, l.from)} to ${nameOf(data, l.to)}`}</title></path>; })}
      {data.nodes.map((node, i) => {
        const [x, y] = at.get(node.id)!;
        const [lx, ly] = polar(cx, cy, r + 14, i / n);
        return <g key={node.id}><circle cx={x} cy={y} r={5} className="fill-ink" tabIndex={0} data-value={`${node.name}`} aria-label={`${node.name}`}><title>{`${node.name}`}</title></circle><text x={lx} y={ly + 4} textAnchor={lx < cx - 5 ? 'end' : lx > cx + 5 ? 'start' : 'middle'} className={label}>{fit(node.name, 14)}</text></g>;
      })}
    </Svg>
  );
}

function Arcs({ data }: { data: LinksData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const [x0, x1, base] = [56, W - 56, 250];
  const n = data.nodes.length;
  const x = new Map(data.nodes.map((node, i) => [node.id, x0 + ((x1 - x0) * i) / (n - 1)]));
  const top = Math.max(...data.links.map((l) => l.value ?? 1)) || 1;
  return (
    <Svg h={310}>
      {data.links.map((l, i) => { const [a, b] = [x.get(l.from)!, x.get(l.to)!]; const rad = Math.abs(b - a) / 2; return <path key={i} d={`M${Math.min(a, b)},${base} A${rad},${Math.min(rad, base - 14)} 0 0 1 ${Math.max(a, b)},${base}`} strokeWidth={1 + (5 * (l.value ?? 1)) / top} className={`fill-none ${strokeOf(0)} opacity-60`} tabIndex={0} data-value={`${nameOf(data, l.from)} to ${nameOf(data, l.to)}${l.value !== undefined ? ` · ${show(l.value, data.unit)}` : ''}`} aria-label={`${nameOf(data, l.from)} to ${nameOf(data, l.to)}${l.value !== undefined ? ` · ${show(l.value, data.unit)}` : ''}`}><title>{`${nameOf(data, l.from)} to ${nameOf(data, l.to)}${l.value !== undefined ? ` · ${show(l.value, data.unit)}` : ''}`}</title></path>; })}
      {data.nodes.map((node, i) => <g key={node.id}><circle cx={x.get(node.id)} cy={base} r={5} className="fill-ink" tabIndex={0} data-value={`${node.name}`} aria-label={`${node.name}`}><title>{`${node.name}`}</title></circle><text x={x.get(node.id)} y={base + (i % 2 ? 34 : 20)} textAnchor="middle" className={label}>{fit(node.name, Math.max(4, Math.floor(((x1 - x0) / n) * 2 / 7)))}</text></g>)}
    </Svg>
  );
}

/** Where each thing sits in a network: worked out by pushing linked things together and others apart, the same way every time. */
export function networkPlaces(d: LinksData, w = W, h = 340): Array<{ id: string; x: number; y: number }> {
  type Node = SimulationNodeDatum & { id: string };
  const nodes: Node[] = d.nodes.map((n) => ({ id: n.id }));
  const links: Array<SimulationLinkDatum<Node>> = d.links.map((l) => ({ source: l.from, target: l.to }));
  const sim = forceSimulation(nodes).force('link', forceLink<Node, SimulationLinkDatum<Node>>(links).id((n) => n.id).distance(70)).force('charge', forceManyBody().strength(-220)).force('centre', forceCenter(w / 2, h / 2)).force('apart', forceCollide(18)).stop();
  sim.tick(300);
  const [xs, ys] = [nodes.map((n) => n.x ?? 0), nodes.map((n) => n.y ?? 0)];
  const fitTo = (v: number, lo: number, hi: number, size: number) => 30 + ((size - 60) * (v - lo)) / (hi - lo || 1);
  return nodes.map((n) => ({ id: n.id, x: Math.round(fitTo(n.x ?? 0, Math.min(...xs), Math.max(...xs), w) * 10) / 10, y: Math.round(fitTo(n.y ?? 0, Math.min(...ys), Math.max(...ys), h) * 10) / 10 }));
}
function Network({ data }: { data: LinksData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const at = new Map(networkPlaces(data).map((p) => [p.id, p]));
  const groups = groupsOf(data);
  return (
    <Svg h={340}>
      {data.links.map((l, i) => <line key={i} x1={at.get(l.from)!.x} y1={at.get(l.from)!.y} x2={at.get(l.to)!.x} y2={at.get(l.to)!.y} className="stroke-muted" tabIndex={0} data-value={`${nameOf(data, l.from)} and ${nameOf(data, l.to)}`} aria-label={`${nameOf(data, l.from)} and ${nameOf(data, l.to)}`}><title>{`${nameOf(data, l.from)} and ${nameOf(data, l.to)}`}</title></line>)}
      {data.nodes.map((n) => <g key={n.id}><circle cx={at.get(n.id)!.x} cy={at.get(n.id)!.y} r={8} className={`${fillOf(Math.max(0, groups.indexOf(n.group ?? '')))} stroke-panel stroke-2`} tabIndex={0} data-value={`${n.name}${n.group ? ` · ${n.group}` : ''}`} aria-label={`${n.name}${n.group ? ` · ${n.group}` : ''}`}><title>{`${n.name}${n.group ? ` · ${n.group}` : ''}`}</title></circle><text x={at.get(n.id)!.x} y={at.get(n.id)!.y - 12} textAnchor="middle" className={label}>{fit(n.name, 14)}</text></g>)}
    </Svg>
  );
}

function TreeDiagram({ data }: { data: TreeData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const root = treeLayout<TreeData>().size([1, 1])(hierarchy(data));
  const count = root.leaves().length;
  const H = Math.max(count * 26 + 20, 120);
  const px = (y: number) => 10 + (W - 150) * y;
  const py = (x: number) => 10 + (H - 20) * x;
  return (
    <Svg h={H}>
      {root.links().map((l, i) => <path key={i} d={`M${px(l.source.y)},${py(l.source.x)} C${(px(l.source.y) + px(l.target.y)) / 2},${py(l.source.x)} ${(px(l.source.y) + px(l.target.y)) / 2},${py(l.target.x)} ${px(l.target.y)},${py(l.target.x)}`} className="fill-none stroke-muted" />)}
      {root.descendants().map((n, i) => <g key={i}><circle cx={px(n.y)} cy={py(n.x)} r={4} className={fillOf(0)} tabIndex={0} data-value={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')}`} aria-label={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')}`}><title>{`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')}`}</title></circle><text x={px(n.y) + 8} y={py(n.x) + (n.children ? -6 : 4)} className={label}>{fit(n.data.name, 18)}</text></g>)}
    </Svg>
  );
}

function Brainstorm({ data }: { data: TreeData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const root = treeLayout<TreeData>().size([1, 1]).separation((a, b) => (a.parent === b.parent ? 1 : 2) / Math.max(a.depth, 1))(hierarchy(data));
  const [cx, cy, r] = [W / 2, 190, 150];
  const at = (n: { x: number; y: number }) => polar(cx, cy, r * n.y, n.x);
  return (
    <Svg h={380}>
      {root.links().map((l, i) => { const [a, b] = [at(l.source), at(l.target)]; return <line key={i} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} className={`${strokeOf(branchIndex(l.target, data))} stroke-2`} />; })}
      {root.descendants().map((n, i) => {
        const [x, y] = at(n);
        return n.depth === 0
          ? <g key={i}><circle cx={x} cy={y} r={30} className="fill-ink" /><text x={x} y={y + 4} textAnchor="middle" className="fill-panel font-sans text-xs">{fit(n.data.name, 9)}</text></g>
          : <g key={i}><circle cx={x} cy={y} r={5} className={fillOf(branchIndex(n, data))} tabIndex={0} data-value={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')}`} aria-label={`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')}`}><title>{`${n.ancestors().reverse().map((a) => a.data.name).join(' › ')}`}</title></circle><text x={x + (x < cx ? -8 : 8)} y={y + 4} textAnchor={x < cx ? 'end' : 'start'} className={label}>{fit(n.data.name, 16)}</text></g>;
      })}
    </Svg>
  );
}

/** Steps and the arrows between them. A decision has more than one arrow out, each saying when it is taken. */
export interface FlowChartData { steps: Array<{ id: string; label: string; shape?: 'start' | 'step' | 'decision' | 'end' }>; arrows: Array<{ from: string; to: string; when?: string }> }
/** The row each step is drawn in: one further down than the step that first leads to it. */
export function flowRows(d: FlowChartData): Map<string, number> {
  const rows = new Map<string, number>([[d.steps[0]!.id, 0]]);
  const queue = [d.steps[0]!.id];
  while (queue.length) { const id = queue.shift()!; for (const a of d.arrows.filter((x) => x.from === id)) if (!rows.has(a.to)) { rows.set(a.to, rows.get(id)! + 1); queue.push(a.to); } }
  for (const s of d.steps) if (!rows.has(s.id)) rows.set(s.id, Math.max(...rows.values()) + 1);
  return rows;
}
function FlowChart({ data }: { data: FlowChartData }) {
  const rows = flowRows(data);
  const depth = Math.max(...rows.values()) + 1;
  const [bw, bh, rowH] = [150, 40, 78];
  const place = new Map<string, { x: number; y: number }>();
  for (let r = 0; r < depth; r++) { const inRow = data.steps.filter((s) => rows.get(s.id) === r); inRow.forEach((s, i) => place.set(s.id, { x: (W * (i + 1)) / (inRow.length + 1), y: 30 + r * rowH })); }
  return (
    <Svg h={depth * rowH + 10}>
      <defs><marker id="flow-arrow" viewBox="0 0 10 10" refX={9} refY={5} markerWidth={7} markerHeight={7} orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" className="fill-ink" /></marker></defs>
      {data.arrows.map((a, i) => {
        const [p, q] = [place.get(a.from)!, place.get(a.to)!];
        const down = q.y > p.y;
        const d = down ? `M${p.x},${p.y + bh / 2} L${q.x},${q.y - bh / 2}` : `M${p.x + bw / 2},${p.y} C${p.x + bw / 2 + 60},${p.y} ${q.x + bw / 2 + 60},${q.y} ${q.x + bw / 2},${q.y}`;
        return <g key={i}><path d={d} markerEnd="url(#flow-arrow)" className="fill-none stroke-ink" />{a.when ? <text x={down ? (p.x + q.x) / 2 + 6 : Math.max(p.x, q.x) + bw / 2 + 50} y={(p.y + q.y) / 2 + 4} textAnchor="start" className={tick}>{fit(a.when, 18)}</text> : null}</g>;
      })}
      {data.steps.map((s) => {
        const { x, y } = place.get(s.id)!;
        const shape = s.shape ?? 'step';
        return (
          <g key={s.id} tabIndex={0} data-value={`${s.label} · ${{ start: 'Start', step: 'Step', decision: 'Decision', end: 'End' }[shape]}`} aria-label={`${s.label} · ${{ start: 'Start', step: 'Step', decision: 'Decision', end: 'End' }[shape]}`}>
            <title>{`${s.label} · ${{ start: 'Start', step: 'Step', decision: 'Decision', end: 'End' }[shape]}`}</title>
            {shape === 'decision'
              ? <path d={`M${x},${y - bh / 2 - 6} L${x + bw / 2 + 8},${y} L${x},${y + bh / 2 + 6} L${x - bw / 2 - 8},${y} Z`} className="fill-panel stroke-ink" />
              : <rect x={x - bw / 2} y={y - bh / 2} width={bw} height={bh} rx={shape === 'step' ? 4 : 20} className={shape === 'step' ? 'fill-panel stroke-ink' : 'fill-ink stroke-ink'} />}
            <text x={x} y={y + 4} textAnchor="middle" className={shape === 'start' || shape === 'end' ? 'fill-panel font-sans text-xs' : label}>{fit(s.label, 22)}</text>
          </g>
        );
      })}
    </Svg>
  );
}

/** Two or three sets, how big each is, and how much they share. */
export interface VennData { sets: Array<{ name: string; size: number }>; shared: Array<{ sets: string[]; size: number }>; unit?: string }
const sharedBy = (d: VennData, names: string[]) => d.shared.find((s) => s.sets.length === names.length && names.every((n) => s.sets.includes(n)));
function Venn({ data }: { data: VennData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const three = data.sets.length === 3;
  const [cx, cy, r, off] = [W / 2, three ? 150 : 130, 95, 58];
  const centres = three ? [[cx - off, cy - off * 0.55], [cx + off, cy - off * 0.55], [cx, cy + off * 0.95]] : [[cx - off, cy], [cx + off, cy]];
  const names = data.sets.map((s) => s.name);
  const pair = (i: number, j: number) => sharedBy(data, [names[i]!, names[j]!])?.size ?? 0;
  const mid = (i: number, j: number, push = 0): [number, number] => [(centres[i]![0]! + centres[j]![0]!) / 2 + (three ? ((centres[i]![0]! + centres[j]![0]!) / 2 - cx) * push : 0), (centres[i]![1]! + centres[j]![1]!) / 2 + (three ? ((centres[i]![1]! + centres[j]![1]!) / 2 - (cy + 8)) * push : 0)];
  return (
    <Svg h={three ? 330 : 270}>
      {data.sets.map((s, i) => <circle key={s.name} cx={centres[i]![0]} cy={centres[i]![1]} r={r} className={`${fillOf(i)} opacity-40`} tabIndex={0} data-value={`${s.name} · ${show(s.size, data.unit)}`} aria-label={`${s.name} · ${show(s.size, data.unit)}`}><title>{`${s.name} · ${show(s.size, data.unit)}`}</title></circle>)}
      {data.sets.map((s, i) => {
        const [x, y] = [centres[i]![0]! + (centres[i]![0]! - cx) * (three ? 0.9 : 0.75), centres[i]![1]! + (three ? (centres[i]![1]! - (cy + 8)) * 0.9 : 0)];
        return <g key={`l-${s.name}`}><text x={x} y={y - 4} textAnchor="middle" className={label}>{fit(s.name, 14)}</text><text x={x} y={y + 12} textAnchor="middle" className={tick}>{show(s.size, data.unit)} in all</text></g>;
      })}
      {(three ? [[0, 1], [0, 2], [1, 2]] : [[0, 1]]).map(([i, j]) => { const [x, y] = mid(i!, j!, three ? 0.9 : 0); return <text key={`${i}${j}`} x={x} y={y + 4} textAnchor="middle" className={label}>{show(pair(i!, j!), data.unit)}</text>; })}
      {three ? <text x={cx} y={cy + 12} textAnchor="middle" className={label}>{show(sharedBy(data, names)?.size ?? 0, data.unit)}</text> : null}
      <text x={W / 2} y={three ? 322 : 262} textAnchor="middle" className={tick}>Not drawn to scale: the figures give the sizes.</text>
    </Svg>
  );
}

/** Words, each with how much it counts. */
export interface WordsData { words: Array<{ text: string; weight: number }> }
export interface PlacedWord { text: string; weight: number; size: number; x: number; y: number }
/** Places the heaviest word in the middle and each next word at the first free spot on a spiral outwards. No word overlaps another. */
export function placeWords(d: WordsData, w = W, h = 300): PlacedWord[] {
  const top = Math.max(...d.words.map((x) => x.weight));
  const boxes: Array<[number, number, number, number]> = [];
  return [...d.words].sort((a, b) => b.weight - a.weight || a.text.localeCompare(b.text)).flatMap((word) => {
    const size = Math.round(11 + 27 * Math.sqrt(word.weight / top));
    const [bw, bh] = [word.text.length * size * 0.6 + 6, size * 1.1];
    for (let step = 0; step < 4000; step++) {
      const [turn, r] = [step / 40, step / 9];
      const [x, y] = [w / 2 + r * 1.6 * Math.cos(turn * 2 * Math.PI), h / 2 + r * Math.sin(turn * 2 * Math.PI)];
      const box: [number, number, number, number] = [x - bw / 2, y - bh / 2, x + bw / 2, y + bh / 2];
      if (box[0] < 2 || box[1] < 2 || box[2] > w - 2 || box[3] > h - 2) continue;
      if (boxes.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
      boxes.push(box);
      return [{ text: word.text, weight: word.weight, size, x: Math.round(x * 10) / 10, y: Math.round((y + size * 0.35) * 10) / 10 }];
    }
    return [];
  });
}
function WordCloud({ data }: { data: WordsData }) {
  return <Svg h={300}>{placeWords(data).map((p) => <text key={p.text} x={p.x} y={p.y} textAnchor="middle" fontSize={p.size} tabIndex={0} data-value={`${p.text} · ${show(p.weight)}`} className="fill-series-1 font-display font-semibold"><title>{`${p.text} · ${show(p.weight)}`}</title>{p.text}</text>)}</Svg>;
}

/** A picture with numbered notes on it. The product supplies the picture. */
export interface IllustrationData { picture: { src: string; describes: string; width: number; height: number }; notes: Array<{ label: string; text: string; across: number; down: number }> }
function Illustration({ data }: { data: IllustrationData }) {
  const { width, height } = data.picture;
  const mark = Math.max(width, height) / 22;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={data.picture.describes} className="mx-auto block h-auto w-full max-w-sm">
      <image href={data.picture.src} width={width} height={height} />
      {data.notes.map((n, i) => (
        <g key={n.label}>
          <circle cx={n.across * width} cy={n.down * height} r={mark} className="fill-ink stroke-panel stroke-2" tabIndex={0} data-value={`${i + 1}. ${n.label}: ${n.text}`} aria-label={`${i + 1}. ${n.label}: ${n.text}`}><title>{`${i + 1}. ${n.label}: ${n.text}`}</title></circle>
          <text x={n.across * width} y={n.down * height + mark * 0.4} textAnchor="middle" fontSize={mark * 1.1} className="fill-panel font-sans font-semibold">{i + 1}</text>
        </g>
      ))}
    </svg>
  );
}

const treeList = (d: TreeData): ListData => ({ list: everyNode(d).map((n) => n.path.join(' › ')) });
export const LINKS = {
  sankey: { id: 'sankey', name: 'Sankey Diagram', needs: 'Up to thirty things, and links between them that run one way, each with how much flows along it. The width of a link carries its value.', check: (d) => checkLinks(d, { maxNodes: 30, values: true, noLoops: true }), table: linksTable, Draw: Flow } satisfies KindDef<LinksData>,
  parallel_sets: {
    id: 'parallel_sets', name: 'Parallel Sets', needs: 'Two to five features, and rows that each give one category for every feature and how many have that mix. At most eight categories for a feature.',
    check: (d) => {
      if (!d || !isList(d.dimensions) || !isList(d.rows) || d.rows.length === 0) return 'This chart needs a list of features and a list of rows, each row with one category for every feature and a count.';
      if (d.dimensions.length < 2 || d.dimensions.length > 5 || !d.dimensions.every(isText)) return `This chart shows two to five named features; it was given ${d.dimensions.length}.`;
      for (const r of d.rows) { if (!r || !isList(r.path) || r.path.length !== d.dimensions.length || !r.path.every(isText)) return `Every row needs one category for each of the ${d.dimensions.length} features.`; if (!isNum(r.value) || r.value <= 0) return `The row "${r.path.join(', ')}" needs a count above zero.`; }
      const most = Math.max(...d.dimensions.map((_, i) => new Set(d.rows.map((r) => r.path[i])).size));
      return most > 8 ? `A feature has ${most} categories. This chart shows at most 8 for a feature.` : null;
    },
    table: (d) => ({ head: [...d.dimensions, 'Count'], rows: d.rows.map((r) => [...r.path, show(r.value, d.unit)]) }),
    Draw: ({ data }) => <Flow data={setsAsLinks(data)} heads={data.dimensions} />,
  } satisfies KindDef<SetsData>,
  chord: { id: 'chord', name: 'Chord Diagram', needs: 'Two to eight things, and links between them, each with how much flows from one to the other. The width of a band at each end carries its value.', check: (d) => checkLinks(d, { maxNodes: 8, values: true }), table: linksTable, legend: (d) => d.nodes.map((n) => n.name), Draw: Chord } satisfies KindDef<LinksData>,
  non_ribbon_chord: { id: 'non_ribbon_chord', name: 'Non-ribbon Chord Diagram', needs: 'Up to twenty things round a circle, and which of them are linked. It shows that a link exists, not how big it is.', check: (d) => checkLinks(d, { maxNodes: 20, values: false }), table: linksTable, Draw: Ring } satisfies KindDef<LinksData>,
  arc: { id: 'arc', name: 'Arc Diagram', needs: 'Up to twenty things along a line, in the order given, and the links between them. A link may carry a value, shown by its thickness.', check: (d) => checkLinks(d, { maxNodes: 20, values: false }), table: linksTable, Draw: Arcs } satisfies KindDef<LinksData>,
  network: { id: 'network', name: 'Network Diagram', needs: 'Up to forty things and which of them are linked. Each thing may have a group (up to eight groups), shown by its colour.', check: (d) => checkLinks(d, { maxNodes: 40, values: false }) ?? (groupsOf(d).length > 8 ? `A network shows at most 8 groups, one for each series colour; it was given ${groupsOf(d).length}.` : null), table: networkTable, legend: (d) => (groupsOf(d).length > 1 ? groupsOf(d) : []), Draw: Network } satisfies KindDef<LinksData>,
  tree: { id: 'tree', name: 'Tree Diagram', needs: 'One thing at the top with a name, and its parts under it, up to five levels down and sixty at the lowest level.', check: (d) => checkTree(d, { values: false, maxDepth: 5, maxLeaves: 60, maxBranches: 20 }), table: (d) => ({ head: ['Part', 'Under'], rows: everyNode(d).map((n) => [n.node.name, n.path.slice(0, -1).join(' › ') || '(the top)']) }), Draw: TreeDiagram } satisfies KindDef<TreeData>,
  flow_chart: {
    id: 'flow_chart', name: 'Flow Chart', needs: 'Up to twenty steps, the first being where it starts, each with an id and a few words; and the arrows between them. An arrow out of a decision says when it is taken.',
    check: (d) => {
      if (!d || !isList(d.steps) || !isList(d.arrows) || d.steps.length < 2) return 'A flow chart needs at least two steps and the arrows between them.';
      if (d.steps.length > 20) return `A flow chart shows at most 20 steps; it was given ${d.steps.length}.`;
      const ids = new Set<string>();
      for (const s of d.steps) { if (!s || !isText(s.id) || !isText(s.label)) return 'Every step needs an id and a few words saying what it is.'; if (ids.has(s.id)) return `The id "${s.id}" is used for more than one step.`; ids.add(s.id); if (s.shape !== undefined && !['start', 'step', 'decision', 'end'].includes(s.shape)) return `"${s.label}" has a shape that is not one of start, step, decision or end.`; }
      if (d.arrows.length === 0) return 'A flow chart needs at least one arrow.';
      for (const a of d.arrows) if (!a || !ids.has(a.from) || !ids.has(a.to)) return `An arrow names "${String(a?.from)}" and "${String(a?.to)}", and one of them is not a step.`;
      for (const s of d.steps.filter((x) => x.shape === 'decision')) { const out = d.arrows.filter((a) => a.from === s.id); if (out.length < 2 || out.some((a) => !isText(a.when))) return `The decision "${s.label}" needs at least two arrows out, each saying when it is taken.`; }
      return null;
    },
    table: (d) => ({
      head: ['Step', 'Shape', 'Leads to'],
      rows: d.steps.map((st) => {
        const out = d.arrows.filter((a) => a.from === st.id).map((a) => `${d.steps.find((x) => x.id === a.to)!.label}${a.when ? ` (${a.when})` : ''}`);
        return [st.label, { start: 'Start', step: 'Step', decision: 'Decision', end: 'End' }[st.shape ?? 'step'], out.length ? out.join('; ') : 'Nothing'];
      }),
    }),
    Draw: FlowChart,
  } satisfies KindDef<FlowChartData>,
  venn: {
    id: 'venn', name: 'Venn Diagram', needs: 'Two or three named sets, how big each is, and how much each pair shares (and, for three, how much all three share). The circles are not drawn to scale; the figures give the sizes.',
    check: (d) => {
      if (!d || !isList(d.sets) || !isList(d.shared)) return 'A Venn diagram needs a list of sets and a list of what they share.';
      if (d.sets.length < 2 || d.sets.length > 3) return `A Venn diagram shows two or three sets; it was given ${d.sets.length}.`;
      for (const s of d.sets) if (!s || !isText(s.name) || !isNum(s.size) || s.size < 0) return 'Every set needs a name and a size of zero or more.';
      const names = d.sets.map((s) => s.name);
      const pairs = names.flatMap((a, i) => names.slice(i + 1).map((b) => [a, b]));
      for (const want of [...pairs, ...(names.length === 3 ? [names] : [])]) {
        const found = sharedBy(d, want);
        if (!found || !isNum(found.size) || found.size < 0) return `How much ${want.join(' and ')} share is missing.`;
        if (want.length === 3) { const most = Math.min(...pairs.map((pr) => sharedBy(d, pr)?.size ?? 0)); if (found.size > most) return `All three are said to share ${found.size}, which is more than ${most}, the least that any two of them share.`; }
        if (found.size > Math.min(...want.map((n) => d.sets.find((s) => s.name === n)!.size))) return `${want.join(' and ')} are said to share ${found.size}, which is more than the smaller of them holds.`;
      }
      if (names.length === 3) {
        /** Every part of the drawing must hold zero or more: what a set shares with the other two, counting what all three share once, must fit in the set. */
        const all3 = sharedBy(d, names)!.size;
        for (const [i, n] of names.entries()) {
          const [o1, o2] = names.filter((_, j) => j !== i) as [string, string];
          const needs = sharedBy(d, [n, o1])!.size + sharedBy(d, [n, o2])!.size - all3;
          const size = d.sets[i]!.size;
          if (needs > size) return `${n} holds ${size}, but what it is said to share with ${o1} and ${o2} needs at least ${needs}.`;
        }
      }
      return null;
    },
    table: (d) => ({ head: ['', 'Size'], rows: [...d.sets.map((s) => [s.name, show(s.size, d.unit)]), ...d.shared.map((s) => [`Shared by ${s.sets.join(' and ')}`, show(s.size, d.unit)])] }),
    legend: (d) => d.sets.map((s) => s.name), Draw: Venn,
  } satisfies KindDef<VennData>,
  word_cloud: {
    id: 'word_cloud', name: 'Word Cloud', needs: 'Two to sixty words, each given once, each with a weight above zero. The size of a word carries its weight.',
    check: (d) => {
      if (!d || !isList(d.words) || d.words.length < 2) return 'A word cloud needs at least two words, each with a weight.';
      if (d.words.length > 60) return `A word cloud shows at most 60 words; it was given ${d.words.length}.`;
      const seen = new Set<string>();
      for (const w of d.words) { if (!w || !isText(w.text)) return 'Every word needs its text.'; if (w.text.length > 24) return `"${w.text}" is longer than 24 letters, which is too long to place.`; if (seen.has(w.text)) return `The word "${w.text}" is given more than once.`; seen.add(w.text); if (!isNum(w.weight) || w.weight <= 0) return `The word "${w.text}" needs a weight above zero.`; }
      return placeWords(d).length < d.words.length ? 'There is not room to place every word. Give fewer words.' : null;
    },
    table: (d) => ({ head: ['Word', 'Weight'], rows: [...d.words].sort((a, b) => b.weight - a.weight || a.text.localeCompare(b.text)).map((w) => [w.text, show(w.weight)]) }), Draw: WordCloud,
  } satisfies KindDef<WordsData>,
  brainstorm: { id: 'brainstorm', name: 'Brainstorm', needs: 'One idea in the middle with a name, and up to eight ideas round it, each of which may have ideas of its own (three levels at most, forty at the lowest level).', check: (d) => checkTree(d, { values: false, maxDepth: 3, maxLeaves: 40 }), table: treeList, legend: (d) => ((d.children ?? []).length > 1 ? d.children!.map((c) => c.name) : []), Draw: Brainstorm } satisfies KindDef<TreeData>,
  illustration: {
    id: 'illustration', name: 'Illustration Diagram', needs: 'A picture (its address, its width and height, and a sentence describing it for someone who cannot see it), and one to twelve notes, each with a label, its text, and where on the picture it points (how far across and how far down, as a share from 0 to 1).',
    check: (d) => {
      if (!d || !d.picture || !isText(d.picture.src)) return 'An illustration needs a picture.';
      if (!isText(d.picture.describes)) return 'The picture needs a sentence describing it, for someone who cannot see it.';
      if (!isNum(d.picture.width) || !isNum(d.picture.height) || d.picture.width <= 0 || d.picture.height <= 0) return 'The picture needs its width and height.';
      if (!isList(d.notes) || d.notes.length === 0) return 'An illustration needs at least one note pointing at the picture.';
      if (d.notes.length > 12) return `An illustration shows at most 12 notes; it was given ${d.notes.length}.`;
      for (const n of d.notes) { if (!n || !isText(n.label) || !isText(n.text)) return 'Every note needs a label and its text.'; if (!isNum(n.across) || !isNum(n.down) || n.across < 0 || n.across > 1 || n.down < 0 || n.down > 1) return `The note "${n.label}" must say where it points: how far across and how far down, each from 0 to 1.`; }
      return null;
    },
    table: (d): ListData => ({ list: [`The picture: ${d.picture.describes}`, ...d.notes.map((n, i) => `${i + 1}. ${n.label}: ${n.text}`)] }), Draw: Illustration,
  } satisfies KindDef<IllustrationData>,
};
