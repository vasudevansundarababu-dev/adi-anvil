/** The arithmetic behind the distribution kinds, as plain functions so each can be tested on its own. */
export const sorted = (values: number[]) => [...values].sort((a, b) => a - b);

/** The value a given share of the way through the sorted values, taking a point between two values where it falls between them. */
export function quantile(values: number[], share: number): number {
  const s = sorted(values);
  const at = (s.length - 1) * share;
  const lo = Math.floor(at);
  return s[lo]! + ((s[Math.min(lo + 1, s.length - 1)]! - s[lo]!) * (at - lo));
}
export interface FiveNumbers { lowest: number; lowerQuarter: number; middle: number; upperQuarter: number; highest: number }
export const fiveNumbers = (values: number[]): FiveNumbers => ({ lowest: Math.min(...values), lowerQuarter: quantile(values, 0.25), middle: quantile(values, 0.5), upperQuarter: quantile(values, 0.75), highest: Math.max(...values) });

/** Equal-width bins from the lowest value to the highest. The number of bins follows the number of values unless stated. */
export function binValues(values: number[], bins?: number): Array<{ from: number; to: number; count: number }> {
  const [lo, hi] = [Math.min(...values), Math.max(...values)];
  const n = Math.min(20, Math.max(3, bins ?? Math.ceil(Math.log2(values.length)) + 1));
  const width = (hi - lo) / n || 1;
  const out = Array.from({ length: n }, (_, i) => ({ from: lo + i * width, to: lo + (i + 1) * width, count: 0 }));
  for (const v of values) out[Math.min(n - 1, Math.floor((v - lo) / width))]!.count += 1;
  return out;
}

/** A smooth curve of how thickly the values lie, at evenly spaced points from `from` to `to`. */
export function density(values: number[], from: number, to: number, steps = 40): Array<{ at: number; height: number }> {
  const n = values.length;
  const mean = values.reduce((a, b) => a + b, 0) / n;
  const spread = Math.sqrt(values.reduce((a, v) => a + (v - mean) ** 2, 0) / Math.max(n - 1, 1)) || 1;
  const quarters = (quantile(values, 0.75) - quantile(values, 0.25)) / 1.34 || spread;
  const band = 0.9 * Math.min(spread, quarters) * n ** -0.2 || 1;
  return Array.from({ length: steps + 1 }, (_, i) => {
    const at = from + ((to - from) * i) / steps;
    const height = values.reduce((a, v) => a + Math.exp(-0.5 * ((at - v) / band) ** 2), 0) / (n * band * Math.sqrt(2 * Math.PI));
    return { at, height };
  });
}

/** Stems (all but the last digit) and leaves (the last digit) of whole numbers. */
export function stemsAndLeaves(values: number[]): Array<{ stem: number; leaves: number[] }> {
  const s = sorted(values);
  const [first, last] = [Math.floor(s[0]! / 10), Math.floor(s[s.length - 1]! / 10)];
  return Array.from({ length: last - first + 1 }, (_, i) => ({ stem: first + i, leaves: s.filter((v) => Math.floor(v / 10) === first + i).map((v) => v % 10) }));
}
