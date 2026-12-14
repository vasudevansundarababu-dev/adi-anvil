import { hierarchy, type HierarchyNode } from 'd3-hierarchy';
import { isList, isNum, isText, show, type TableData } from '../kit';

/** Something made of parts, which may themselves have parts. A part with no parts of its own carries the value. */
export interface TreeData { name: string; value?: number; children?: TreeData[]; unit?: string }

const walk = (node: TreeData, path: string[], out: Array<{ path: string[]; node: TreeData }>) => {
  out.push({ path: [...path, node.name], node });
  for (const c of node.children ?? []) walk(c, [...path, node.name], out);
  return out;
};
export const everyNode = (d: TreeData) => walk(d, [], []);
export const leaves = (d: TreeData) => everyNode(d).filter((n) => !(n.node.children && n.node.children.length));

export function checkTree(d: TreeData, want: { values: boolean; maxDepth?: number; maxLeaves?: number; maxBranches?: number }): string | null {
  if (!d || !isText(d.name)) return 'This chart needs one thing at the top with a name, and its parts under it.';
  if (!isList(d.children) || d.children.length === 0) return `"${d.name}" has no parts. This chart needs at least one level of parts.`;
  const seen = new Set<TreeData>();
  const visit = (node: TreeData, depth: number, path: string): string | null => {
    if (!node || typeof node !== 'object' || !isText(node.name)) return `A part under "${path}" has no name.`;
    if (seen.has(node)) return `"${node.name}" is inside itself. Parts cannot loop.`;
    seen.add(node);
    if (depth > (want.maxDepth ?? 4)) return `"${node.name}" is ${depth} levels down. This chart shows at most ${want.maxDepth ?? 4} levels.`;
    if (node.children !== undefined && !isList(node.children)) return `The parts of "${node.name}" are not a list.`;
    const kids = node.children ?? [];
    if (kids.length === 0 && want.values && (!isNum(node.value) || node.value <= 0)) return `"${node.name}" has no parts of its own, so it needs a value above zero.`;
    for (const k of kids) { const why = visit(k, depth + 1, node.name); if (why) return why; }
    return null;
  };
  const why = visit(d, 0, d.name);
  if (why) return why;
  if (d.children.length > (want.maxBranches ?? 8)) return `"${d.name}" has ${d.children.length} parts at the first level. This chart shows at most ${want.maxBranches ?? 8}, one for each series colour.`;
  const count = leaves(d).length;
  if (count > (want.maxLeaves ?? 200)) return `This chart shows at most ${want.maxLeaves ?? 200} parts at the lowest level; it was given ${count}.`;
  return null;
}

export const totalOf = (node: TreeData): number => (node.children && node.children.length ? node.children.reduce((a, c) => a + totalOf(c), 0) : node.value ?? 0);
export const treeTable = (d: TreeData): TableData => ({ head: ['Part', 'Value'], rows: everyNode(d).map((n) => [n.path.join(' › '), show(totalOf(n.node), d.unit)]) });
export const treeLegend = (d: TreeData) => ((d.children ?? []).length > 1 ? d.children!.map((c) => c.name) : []);
export const sized = (d: TreeData) => hierarchy(d).sum((n) => (n.children && n.children.length ? 0 : n.value ?? 1)).sort((a, b) => (b.value ?? 0) - (a.value ?? 0) || a.data.name.localeCompare(b.data.name));
/** Which first-level part a node sits under, so everything under one part has that part's colour. */
export function branchIndex<T extends HierarchyNode<TreeData>>(node: T, root: TreeData): number {
  let at: HierarchyNode<TreeData> = node;
  while (at.depth > 1 && at.parent) at = at.parent;
  return Math.max(0, (root.children ?? []).indexOf(at.data));
}
