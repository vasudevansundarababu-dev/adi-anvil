/** The two price charts that are drawn from rules, not from time: Kagi, and point and figure. Plain functions, so each rule can be tested. */

export interface KagiLine { column: number; from: number; to: number; thick: boolean }

/**
 * Kagi: one upright line for each run in one direction. A new line starts when the value turns back by the reversal
 * amount or more. A line turns thick where it rises above the top of the rise before it, and thin where it falls
 * below the bottom of the fall before it.
 */
export function kagiLines(values: number[], reversal: number): KagiLine[] {
  const runs: Array<{ from: number; to: number }> = [];
  let [start, end, dir] = [values[0]!, values[0]!, 0];
  for (const v of values.slice(1)) {
    if (dir === 0) { if (Math.abs(v - start) >= reversal) { dir = Math.sign(v - start); end = v; } }
    else if ((v - end) * dir > 0) end = v;
    else if ((end - v) * dir >= reversal) { runs.push({ from: start, to: end }); start = end; end = v; dir = -dir; }
  }
  if (dir !== 0) runs.push({ from: start, to: end });
  const lines: KagiLine[] = [];
  let thick = runs.length > 0 && runs[0]!.to > runs[0]!.from;
  runs.forEach((run, i) => {
    const up = run.to > run.from;
    const mark = runs[i - 2]?.to;
    if (mark !== undefined && up && !thick && run.to > mark) { lines.push({ column: i, from: run.from, to: mark, thick: false }, { column: i, from: mark, to: run.to, thick: true }); thick = true; }
    else if (mark !== undefined && !up && thick && run.to < mark) { lines.push({ column: i, from: run.from, to: mark, thick: true }, { column: i, from: mark, to: run.to, thick: false }); thick = false; }
    else lines.push({ column: i, from: run.from, to: run.to, thick });
  });
  return lines;
}

export interface FigureColumn { rising: boolean; low: number; high: number }

/**
 * Point and figure: columns of boxes. A rising column gains a box each time the value climbs a whole box; a falling
 * column gains one each time it drops a whole box. A new column starts only when the value turns back by the
 * reversal number of boxes (three unless stated). `low` and `high` are counted in boxes.
 */
export function figureColumns(values: number[], box: number, reversal = 3): FigureColumn[] {
  const boxOf = (v: number) => Math.floor(v / box + 1e-9);
  const out: FigureColumn[] = [];
  let at: FigureColumn | null = null;
  const first = boxOf(values[0]!);
  for (const v of values.slice(1)) {
    const b = boxOf(v);
    if (!at) { if (b > first) at = { rising: true, low: first, high: b }; else if (b < first) at = { rising: false, low: b, high: first }; continue; }
    if (at.rising) {
      if (b > at.high) at.high = b;
      else if (b <= at.high - reversal) { out.push(at); at = { rising: false, high: at.high - 1, low: b }; }
    } else if (b < at.low) at.low = b;
    else if (b >= at.low + reversal) { out.push(at); at = { rising: true, low: at.low + 1, high: b }; }
  }
  if (at) out.push(at);
  return out;
}
