import type { SeriesData } from '../chart-data';
import { formatDate, formatTime } from '../../format';
import { Axes, checkSeries, fit, frame, grid, HEAT, isList, isNum, isText, label, marks, pathOf, polar, seriesLegend, seriesTable, show, span, Svg, tick, W, type KindDef, useSeries } from '../kit';
import { Stacked } from './compare';
import { figureColumns, kagiLines } from './price';

/** Batch 4 of the catalogue: several measures, and time. */

const DAY = 86_400_000;
const dayOf = (iso: string) => Date.UTC(Number(iso.slice(0, 4)), Number(iso.slice(5, 7)) - 1, Number(iso.slice(8, 10))) / DAY;
const isDate = (v: unknown): v is string => typeof v === 'string' && formatDate(v) !== '';
const minutesOf = (hhmm: string) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3, 5));
const isTime = (v: unknown): v is string => typeof v === 'string' && /^([01]\d|2[0-3]):[0-5]\d$/.test(v);

function Radar({ data }: { data: SeriesData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const s = span(data.series.flatMap((x) => x.values), 0, data.to);
  const [cx, cy, r] = [W / 2, 170, 130];
  const n = data.rows.length;
  const at = (i: number, v: number) => polar(cx, cy, (r * (v - s.from)) / (s.to - s.from), i / n);
  return (
    <Svg h={350}>
      {marks(s.from, s.to).slice(1).map((m) => <path key={m} d={pathOf(data.rows.map((_, i) => at(i, m)), true)} className={`fill-none ${grid}`} />)}
      {data.rows.map((row, i) => {
        const [x, y] = polar(cx, cy, r + 14, i / n);
        const [ex, ey] = at(i, s.to);
        return <g key={row}><line x1={cx} y1={cy} x2={ex} y2={ey} className={grid} /><text x={x} y={y + 4} textAnchor={x < cx - 5 ? 'end' : x > cx + 5 ? 'start' : 'middle'} className={label}>{fit(row, 14)}</text></g>;
      })}
      {marks(s.from, s.to).slice(1).map((m) => <text key={`t${m}`} x={cx + 3} y={at(0, m)[1] + 4} className={tick}>{show(m, data.unit)}</text>)}
      {data.series.map((sr, si) => (
        <g key={sr.name}>
          <path d={pathOf(sr.values.map((v, i) => at(i, v)), true)} className={`${fillOf(si)} opacity-20`} />
          <path d={pathOf(sr.values.map((v, i) => at(i, v)), true)} className={`fill-none stroke-2 ${strokeOf(si)}`} />
          {sr.values.map((v, i) => { const [x, y] = at(i, v); return <circle key={i} cx={x} cy={y} r={3.5} className={`${fillOf(si)} stroke-panel`} tabIndex={0} data-value={`${sr.name} · ${data.rows[i]} · ${show(v, data.unit)}`} aria-label={`${sr.name} · ${data.rows[i]} · ${show(v, data.unit)}`}><title>{`${sr.name} · ${data.rows[i]} · ${show(v, data.unit)}`}</title></circle>; })}
        </g>
      ))}
    </Svg>
  );
}

/** Several measures side by side, each on its own upright line, with a line across for each thing. */
export interface ParallelData { measures: Array<{ name: string; unit?: string }>; items: Array<{ name: string; values: number[] }> }
function Parallel({ data }: { data: ParallelData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const [x0, x1, y0, y1] = [50, W - 50, 250, 40];
  const n = data.measures.length;
  const xs = (i: number) => x0 + ((x1 - x0) * i) / (n - 1);
  /** Each measure's own lowest and highest value, which its labels give. A measure whose values are all the same is drawn across the middle of its line. */
  const ends = data.measures.map((_, i) => { const v = data.items.map((it) => it.values[i]!); return { lo: Math.min(...v), hi: Math.max(...v) }; });
  const y = (i: number, v: number) => (ends[i]!.hi === ends[i]!.lo ? (y0 + y1) / 2 : y0 - ((y0 - y1) * (v - ends[i]!.lo)) / (ends[i]!.hi - ends[i]!.lo));
  return (
    <Svg h={290}>
      {data.measures.map((m, i) => (
        <g key={m.name}>
          <line x1={xs(i)} y1={y0} x2={xs(i)} y2={y1} className="stroke-muted" />
          <text x={xs(i)} y={y1 - 22} textAnchor="middle" className={label}>{fit(m.name, Math.max(6, Math.floor((x1 - x0) / (n - 1) / 7)))}</text>
          <text x={xs(i)} y={y1 - 8} textAnchor="middle" className={tick}>{show(ends[i]!.hi, m.unit)}</text>
          <text x={xs(i)} y={y0 + 16} textAnchor="middle" className={tick}>{show(ends[i]!.lo, m.unit)}</text>
        </g>
      ))}
      {data.items.map((it, k) => (
        <g key={it.name}>
          <path d={pathOf(it.values.map((v, i) => [xs(i), y(i, v)] as [number, number]))} className={`fill-none stroke-2 ${strokeOf(k)}`} />
          {it.values.map((v, i) => <circle key={i} cx={xs(i)} cy={y(i, v)} r={4} className={`${fillOf(k)} stroke-panel`} tabIndex={0} data-value={`${it.name} · ${data.measures[i]!.name} · ${show(v, data.measures[i]!.unit)}`} aria-label={`${it.name} · ${data.measures[i]!.name} · ${show(v, data.measures[i]!.unit)}`}><title>{`${it.name} · ${data.measures[i]!.name} · ${show(v, data.measures[i]!.unit)}`}</title></circle>)}
        </g>
      ))}
    </Svg>
  );
}

/** Values in time order wound round a spiral, one turn for each cycle (such as a year of months). */
export interface SpiralData extends SeriesData { perTurn: number }
function Spiral({ data }: { data: SpiralData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const values = data.series[0]!.values;
  const top = Math.max(...values, 1);
  const [cx, cy] = [W / 2, 180];
  const turns = values.length / data.perTurn;
  const rAt = (i: number) => 30 + ((140 - 30) * (i / data.perTurn)) / Math.max(turns, 1);
  const pts = values.map((_, i) => polar(cx, cy, rAt(i), (i % data.perTurn) / data.perTurn));
  return (
    <Svg h={360}>
      <path d={pathOf(Array.from({ length: values.length * 6 }, (_, k) => polar(cx, cy, rAt(k / 6), ((k / 6) % data.perTurn) / data.perTurn)))} className={`fill-none ${grid}`} />
      {Array.from({ length: data.perTurn }, (_, i) => { const [x, y] = polar(cx, cy, 162, i / data.perTurn); return <text key={i} x={x} y={y + 4} textAnchor="middle" className={tick}>{fit(data.rows[i] ?? '', 6)}</text>; })}
      {values.map((v, i) => <circle key={i} cx={pts[i]![0]} cy={pts[i]![1]} r={Math.max(9 * Math.sqrt(Math.max(v, 0) / top), 1.5)} className={`${fillOf(0)} stroke-panel`} tabIndex={0} data-value={`${data.rows[i]} · ${show(v, data.unit)}`} aria-label={`${data.rows[i]} · ${show(v, data.unit)}`}><title>{`${data.rows[i]} · ${show(v, data.unit)}`}</title></circle>)}
      <text x={cx} y={cy + 4} textAnchor="middle" className={tick}>start</text>
    </Svg>
  );
}

/** A value for each day. */
export interface CalendarData { days: Array<{ date: string; value: number }>; unit?: string }
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
function Calendar({ data }: { data: CalendarData }) {
  const byDay = new Map(data.days.map((d) => [dayOf(d.date), d]));
  const [first, last] = [Math.min(...byDay.keys()), Math.max(...byDay.keys())];
  /** 1 Jan 1970 was a Thursday; this is the day's place in a week that starts on Monday. */
  const weekday = (day: number) => (((day + 3) % 7) + 7) % 7;
  const start = first - weekday(first);
  const weeks = Math.floor((last - start) / 7) + 1;
  const cell = Math.min(22, (W - 50) / weeks);
  const top = Math.max(...data.days.map((d) => d.value), 1);
  const iso = (day: number) => new Date(day * DAY).toISOString().slice(0, 10);
  return (
    <Svg h={cell * 7 + 34}>
      {WEEKDAYS.map((w, i) => (i % 2 === 0 ? <text key={w} x={36} y={22 + i * cell + cell * 0.7} textAnchor="end" className={tick}>{w}</text> : null))}
      {Array.from({ length: weeks }, (_, w) => {
        const monthStart = Array.from({ length: 7 }, (_, d) => iso(start + w * 7 + d)).find((x) => x.endsWith('-01'));
        return monthStart || w === 0 ? <text key={`m${w}`} x={42 + w * cell} y={14} className={tick}>{formatDate(monthStart ?? iso(first)).slice(3)}</text> : null;
      })}
      {Array.from({ length: weeks * 7 }, (_, k) => {
        const day = start + k;
        if (day < first || day > last) return null;
        const d = byDay.get(day);
        const step = d ? Math.min(5, Math.max(1, Math.ceil((d.value / top) * 5))) : 0;
        return <rect key={k} x={42 + Math.floor(k / 7) * cell} y={22 + (k % 7) * cell} width={cell - 2} height={cell - 2} rx={2} className={HEAT[d && d.value > 0 ? step : 0]} tabIndex={0} data-value={`${formatDate(iso(day))} · ${d ? show(d.value, data.unit) : 'nothing recorded'}`} aria-label={`${formatDate(iso(day))} · ${d ? show(d.value, data.unit) : 'nothing recorded'}`}><title>{`${formatDate(iso(day))} · ${d ? show(d.value, data.unit) : 'nothing recorded'}`}</title></rect>;
      })}
    </Svg>
  );
}

/** Things that happened, each on a date. */
export interface TimelineData { events: Array<{ date: string; what: string }> }
function Timeline({ data }: { data: TimelineData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const events = [...data.events].sort((a, b) => a.date.localeCompare(b.date));
  const [x0, rowH] = [130, 38];
  return (
    <Svg h={events.length * rowH + 16}>
      <line x1={x0} y1={8} x2={x0} y2={events.length * rowH + 4} className="stroke-muted stroke-2" />
      {events.map((e, i) => {
        const gap = i > 0 ? dayOf(e.date) - dayOf(events[i - 1]!.date) : 0;
        return (
          <g key={`${e.date}-${e.what}`}>
            <circle cx={x0} cy={20 + i * rowH} r={6} className={`${fillOf(0)} stroke-panel stroke-2`} tabIndex={0} data-value={`${formatDate(e.date)} · ${e.what}`} aria-label={`${formatDate(e.date)} · ${e.what}`}><title>{`${formatDate(e.date)} · ${e.what}`}</title></circle>
            <text x={x0 - 14} y={24 + i * rowH} textAnchor="end" className={label}>{formatDate(e.date)}</text>
            <text x={x0 + 14} y={24 + i * rowH} className={label}>{fit(e.what, 56)}</text>
            {i > 0 ? <text x={x0 - 14} y={24 + i * rowH - rowH / 2} textAnchor="end" className={tick}>{gap} {gap === 1 ? 'day' : 'days'} later</text> : null}
          </g>
        );
      })}
    </Svg>
  );
}

/** Pieces of work, each from one date to another. */
export interface GanttData { tasks: Array<{ name: string; start: string; end: string; group?: string }> }
const groupsOf = (d: GanttData) => [...new Set(d.tasks.map((t) => t.group ?? ''))].filter(Boolean);
function Gantt({ data }: { data: GanttData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const [first, last] = [Math.min(...data.tasks.map((t) => dayOf(t.start))), Math.max(...data.tasks.map((t) => dayOf(t.end))) + 1];
  const [x0, x1, rowH] = [160, W - 12, 26];
  const x = (day: number) => x0 + ((x1 - x0) * (day - first)) / (last - first);
  const groups = groupsOf(data);
  const iso = (day: number) => new Date(day * DAY).toISOString().slice(0, 10);
  return (
    <Svg h={data.tasks.length * rowH + 34}>
      {marks(first, last - 1, 3).map((m) => <g key={m}><line x1={x(Math.round(m))} y1={18} x2={x(Math.round(m))} y2={data.tasks.length * rowH + 22} className={grid} /><text x={x(Math.round(m))} y={12} textAnchor="middle" className={tick}>{formatDate(iso(Math.round(m)))}</text></g>)}
      {data.tasks.map((t, i) => (
        <g key={t.name}>
          <text x={x0 - 8} y={22 + i * rowH + 16} textAnchor="end" className={label}>{fit(t.name, 22)}</text>
          <rect x={x(dayOf(t.start))} y={22 + i * rowH + 3} width={Math.max(x(dayOf(t.end) + 1) - x(dayOf(t.start)), 3)} height={rowH - 8} rx={3} className={fillOf(Math.max(0, groups.indexOf(t.group ?? '')))} tabIndex={0} data-value={`${t.name} · ${formatDate(t.start)} to ${formatDate(t.end)}${t.group ? ` · ${t.group}` : ''}`} aria-label={`${t.name} · ${formatDate(t.start)} to ${formatDate(t.end)}${t.group ? ` · ${t.group}` : ''}`}><title>{`${t.name} · ${formatDate(t.start)} to ${formatDate(t.end)}${t.group ? ` · ${t.group}` : ''}`}</title></rect>
        </g>
      ))}
    </Svg>
  );
}

/** What happens when, through a day, for each row (a room, a person, a line). Every time is in the one stated zone. */
export interface TimetableData { entries: Array<{ row: string; what: string; from: string; to: string }>; zone: string }
function Timetable({ data }: { data: TimetableData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const rows = [...new Set(data.entries.map((e) => e.row))];
  const [lo, hi] = [Math.floor(Math.min(...data.entries.map((e) => minutesOf(e.from))) / 60) * 60, Math.ceil(Math.max(...data.entries.map((e) => minutesOf(e.to))) / 60) * 60];
  const [x0, x1, rowH] = [120, W - 26, 40];
  const x = (m: number) => x0 + ((x1 - x0) * (m - lo)) / (hi - lo);
  const hours = Array.from({ length: (hi - lo) / 60 + 1 }, (_, i) => lo + i * 60);
  const every = Math.ceil(hours.length / 8);
  return (
    <Svg h={rows.length * rowH + 44}>
      {hours.map((h, i) => <g key={h}><line x1={x(h)} y1={18} x2={x(h)} y2={rows.length * rowH + 22} className={grid} />{i % every === 0 ? <text x={x(h)} y={12} textAnchor="middle" className={tick}>{String(h / 60).padStart(2, '0')}:00</text> : null}</g>)}
      {rows.map((r, i) => <text key={r} x={x0 - 8} y={22 + i * rowH + rowH / 2 + 4} textAnchor="end" className={label}>{fit(r, 16)}</text>)}
      {data.entries.map((e, k) => {
        const [a, b] = [x(minutesOf(e.from)), x(minutesOf(e.to))];
        const y = 22 + rows.indexOf(e.row) * rowH + 3;
        return (
          <g key={k}>
            <rect x={a + 1} y={y} width={Math.max(b - a - 2, 2)} height={rowH - 6} rx={3} className={fillOf(rows.indexOf(e.row))} tabIndex={0} data-value={`${e.row} · ${e.what} · ${formatTime(e.from, data.zone)} to ${formatTime(e.to, data.zone)}`} aria-label={`${e.row} · ${e.what} · ${formatTime(e.from, data.zone)} to ${formatTime(e.to, data.zone)}`}><title>{`${e.row} · ${e.what} · ${formatTime(e.from, data.zone)} to ${formatTime(e.to, data.zone)}`}</title></rect>
            {b - a > 40 ? <text x={a + 5} y={y + rowH / 2} className="fill-panel font-sans text-xs">{fit(e.what, Math.floor((b - a - 8) / 6.5))}</text> : null}
          </g>
        );
      })}
      <text x={x1} y={rows.length * rowH + 38} textAnchor="end" className={tick}>All times are {data.zone}.</text>
    </Svg>
  );
}

/** For each period: where the value opened and closed, and the highest and lowest it reached. */
export interface PriceData { periods: Array<{ label: string; open: number; high: number; low: number; close: number }>; unit?: string }
function checkPrices(d: PriceData): string | null {
  if (!d || !isList(d.periods) || d.periods.length === 0) return 'This chart needs a list of periods, each with a label and its opening, highest, lowest and closing values.';
  if (d.periods.length > 60) return `This chart shows at most 60 periods; it was given ${d.periods.length}.`;
  for (const p of d.periods) {
    if (!p || !isText(p.label)) return 'Every period needs a label.';
    if (![p.open, p.high, p.low, p.close].every(isNum)) return `The period "${p.label}" needs its opening, highest, lowest and closing values, all numbers.`;
    if (p.high < Math.max(p.open, p.close) || p.low > Math.min(p.open, p.close)) return `The period "${p.label}" does not fit together: its highest must be at or above, and its lowest at or below, both the opening and the closing value.`;
  }
  return null;
}
const priceTable = (d: PriceData) => ({ head: ['', 'Open', 'High', 'Low', 'Close'], rows: d.periods.map((p) => [p.label, show(p.open, d.unit), show(p.high, d.unit), show(p.low, d.unit), show(p.close, d.unit)]) });
const priceLegend = () => ['Closed higher than it opened', 'Closed lower than it opened'];
function Prices({ data, candles }: { data: PriceData; candles: boolean }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const lo = Math.min(...data.periods.map((p) => p.low));
  const s = span(data.periods.map((p) => p.high), lo - (Math.max(...data.periods.map((p) => p.high)) - lo) * 0.05);
  const f = frame(data.periods.length, s);
  const w = Math.min(f.band * 0.6, 18);
  return (
    <Svg h={f.h}>
      <Axes f={f} scale={s} rows={data.periods.map((p) => p.label)} unit={data.unit} />
      {data.periods.map((p, i) => {
        const up = p.close >= p.open;
        const x = f.x(i);
        const tip = `${p.label} · opened ${show(p.open, data.unit)}, highest ${show(p.high, data.unit)}, lowest ${show(p.low, data.unit)}, closed ${show(p.close, data.unit)}`;
        return candles ? (
          <g key={p.label}>
            <line x1={x} y1={f.y(p.high)} x2={x} y2={f.y(p.low)} className={strokeOf(up ? 0 : 1)} />
            <rect x={x - w / 2} y={f.y(Math.max(p.open, p.close))} width={w} height={Math.max(Math.abs(f.y(p.open) - f.y(p.close)), 1.5)} className={`${up ? 'fill-panel' : fillOf(1)} ${strokeOf(up ? 0 : 1)} stroke-2`} tabIndex={0} data-value={`${tip}`} aria-label={`${tip}`}><title>{`${tip}`}</title></rect>
          </g>
        ) : (
          <g key={p.label} className={`${strokeOf(up ? 0 : 1)} stroke-2`}>
            <line x1={x} y1={f.y(p.high)} x2={x} y2={f.y(p.low)} tabIndex={0} data-value={`${tip}`} aria-label={`${tip}`}><title>{`${tip}`}</title></line>
            <line x1={x - w / 2} y1={f.y(p.open)} x2={x} y2={f.y(p.open)} />
            <line x1={x} y1={f.y(p.close)} x2={x + w / 2} y2={f.y(p.close)} />
          </g>
        );
      })}
    </Svg>
  );
}

/** Values in order, for the two charts that are drawn from turns in the value and not from time. */
export interface TurnsData { points: Array<{ label: string; value: number }>; /** Kagi: how far the value must turn back to start a new line. */ reversal?: number; /** Point and figure: the size of one box. */ box?: number; unit?: string }
function checkTurns(d: TurnsData, need: 'reversal' | 'box'): string | null {
  if (!d || !isList(d.points) || d.points.length < 3) return 'This chart needs at least three values in order, each with a label.';
  for (const p of d.points) { if (!p || !isText(p.label)) return 'Every value needs a label.'; if (!isNum(p.value) || p.value < 0) return `The value for "${p.label}" must be a number of zero or more.`; }
  if (need === 'reversal' && (!isNum(d.reversal) || d.reversal <= 0)) return 'A Kagi chart needs the reversal amount: how far the value must turn back to start a new line, above zero.';
  if (need === 'box' && (!isNum(d.box) || d.box <= 0)) return 'A point and figure chart needs the size of one box, above zero.';
  const values = d.points.map((p) => p.value);
  if (need === 'reversal' && kagiLines(values, d.reversal!).length === 0) return `The values never move by the reversal amount (${d.reversal}), so there is no line to draw.`;
  if (need === 'box' && figureColumns(values, d.box!, d.reversal ?? 3).length === 0) return `The values never move by a whole box (${d.box}), so there is no column to draw.`;
  if (need === 'box' && (Math.max(...values) - Math.min(...values)) / d.box! > 60) return 'The values cover more than 60 boxes. Use a larger box.';
  return null;
}
const turnsTable = (d: TurnsData) => ({ head: ['', 'Value'], rows: d.points.map((p) => [p.label, show(p.value, d.unit)]) });
function Kagi({ data }: { data: TurnsData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const lines = kagiLines(data.points.map((p) => p.value), data.reversal!);
  const columns = Math.max(...lines.map((l) => l.column)) + 1;
  const all = lines.flatMap((l) => [l.from, l.to]);
  const s = span(all, Math.min(...all) - (Math.max(...all) - Math.min(...all)) * 0.05);
  const f = frame(columns, s);
  return (
    <Svg h={f.h}>
      <Axes f={f} scale={s} rows={Array.from({ length: columns }, () => '')} unit={data.unit} />
      {lines.map((l, i) => <line key={i} x1={f.x(l.column)} y1={f.y(l.from)} x2={f.x(l.column)} y2={f.y(l.to)} className={`${strokeOf(0)} ${l.thick ? 'stroke-4' : 'stroke-1'}`} tabIndex={0} data-value={`${l.thick ? 'Thick' : 'Thin'} line from ${show(l.from, data.unit)} to ${show(l.to, data.unit)}`} aria-label={`${l.thick ? 'Thick' : 'Thin'} line from ${show(l.from, data.unit)} to ${show(l.to, data.unit)}`}><title>{`${l.thick ? 'Thick' : 'Thin'} line from ${show(l.from, data.unit)} to ${show(l.to, data.unit)}`}</title></line>)}
      {Array.from({ length: columns - 1 }, (_, c) => { const end = [...lines].reverse().find((l) => l.column === c)!; return <line key={`j${c}`} x1={f.x(c)} y1={f.y(end.to)} x2={f.x(c + 1)} y2={f.y(end.to)} className={`${strokeOf(0)} ${end.thick ? 'stroke-4' : 'stroke-1'}`} />; })}
      <text x={f.x1} y={f.h - 6} textAnchor="end" className={tick}>A new line starts when the value turns back by {show(data.reversal, data.unit)} or more.</text>
    </Svg>
  );
}
function PointAndFigure({ data }: { data: TurnsData }) {
  const { fill: fillOf, stroke: strokeOf } = useSeries();
  const cols = figureColumns(data.points.map((p) => p.value), data.box!, data.reversal ?? 3);
  const [lo, hi] = [Math.min(...cols.map((c) => c.low)), Math.max(...cols.map((c) => c.high))];
  const size = Math.min(22, (W - 70) / cols.length, 280 / (hi - lo + 1));
  const H = (hi - lo + 1) * size + 36;
  const y = (b: number) => 10 + (hi - b) * size;
  return (
    <Svg h={H}>
      {Array.from({ length: hi - lo + 1 }, (_, i) => lo + i).filter((b) => (b - lo) % Math.ceil((hi - lo + 1) / 8) === 0).map((b) => <text key={b} x={50} y={y(b) + size * 0.7} textAnchor="end" className={tick}>{show(b * data.box!, data.unit)}</text>)}
      {cols.map((c, ci) => Array.from({ length: c.high - c.low + 1 }, (_, k) => c.low + k).map((b) => {
        const [x, top, r] = [58 + ci * size, y(b), size / 2 - 2.5];
        return c.rising
          ? <path key={`${ci}-${b}`} d={`M${x + 2.5},${top + 2.5} l${r * 2},${r * 2} M${x + 2.5 + r * 2},${top + 2.5} l${-r * 2},${r * 2}`} className={`fill-none stroke-2 ${strokeOf(0)}`} tabIndex={0} data-value={`Rising · ${show(b * data.box!, data.unit)}`} aria-label={`Rising · ${show(b * data.box!, data.unit)}`}><title>{`Rising · ${show(b * data.box!, data.unit)}`}</title></path>
          : <circle key={`${ci}-${b}`} cx={x + size / 2} cy={top + size / 2} r={r} className={`fill-none stroke-2 ${strokeOf(1)}`} tabIndex={0} data-value={`Falling · ${show(b * data.box!, data.unit)}`} aria-label={`Falling · ${show(b * data.box!, data.unit)}`}><title>{`Falling · ${show(b * data.box!, data.unit)}`}</title></circle>;
      }))}
      <text x={W - 10} y={H - 6} textAnchor="end" className={tick}>One box is {show(data.box, data.unit)}. A new column starts after a turn of {data.reversal ?? 3} boxes.</text>
    </Svg>
  );
}

export const TIME = {
  radar: { id: 'radar', name: 'Radar Chart', needs: 'Three to twelve measures round the circle, all on one scale from zero, and one to eight series with a value for each measure.', check: (d) => checkSeries(d, { minRows: 3, notNegative: true }) ?? (d.rows.length > 12 ? `A radar chart shows at most 12 measures; it was given ${d.rows.length}.` : null), table: seriesTable, legend: seriesLegend, Draw: Radar } satisfies KindDef<SeriesData>,
  parallel_coordinates: {
    id: 'parallel_coordinates', name: 'Parallel Coordinates Plot', needs: 'Two to eight named measures, each on its own upright line with its lowest and highest value written at the ends; and two to eight named things, each with a value for every measure.',
    check: (d) => {
      if (!d || !isList(d.measures) || !isList(d.items)) return 'This chart needs a list of measures and a list of things, each thing with a value for every measure.';
      if (d.measures.length < 2 || d.measures.length > 8) return `This chart shows two to eight measures; it was given ${d.measures.length}.`;
      if (d.items.length < 2 || d.items.length > 8) return `This chart shows two to eight things, one for each series colour; it was given ${d.items.length}.`;
      if (!d.measures.every((m) => m && isText(m.name))) return 'Every measure needs a name.';
      for (const it of d.items) { if (!it || !isText(it.name)) return 'Every thing needs a name.'; if (!isList(it.values) || it.values.length !== d.measures.length || !it.values.every(isNum)) return `"${it.name}" needs one number for each of the ${d.measures.length} measures.`; }
      return null;
    },
    table: (d) => ({ head: ['', ...d.measures.map((m) => m.name)], rows: d.items.map((it) => [it.name, ...it.values.map((v, i) => show(v, d.measures[i]!.unit))]) }),
    legend: (d) => d.items.map((it) => it.name), Draw: Parallel,
  } satisfies KindDef<ParallelData>,
  spiral: { id: 'spiral', name: 'Spiral Plot', needs: 'One series of amounts in time order that are not below zero, and how many of them make one turn (12 for months in a year). At least one full turn. The area of each dot carries its value.', check: (d) => checkSeries(d, { exactly: 1, notNegative: true }) ?? (!Number.isInteger(d.perTurn) || d.perTurn < 3 ? 'A spiral needs to know how many values make one turn: a whole number of 3 or more.' : d.rows.length < d.perTurn ? `A spiral needs at least one full turn: ${d.perTurn} values. It was given ${d.rows.length}.` : d.rows.length > d.perTurn * 6 ? 'A spiral shows at most six turns.' : null), table: seriesTable, Draw: Spiral } satisfies KindDef<SpiralData>,
  stream: { id: 'stream', name: 'Stream Graph', needs: 'At least three rows in time order, and two to eight series of amounts that are not below zero. The thickness of each band carries its value; there is no scale up the side.', check: (d) => checkSeries(d, { min: 2, minRows: 3, notNegative: true }) ?? (d.series.every((x) => x.values.every((v) => v === 0)) ? 'Every amount is zero, so there is nothing to draw: a stream shows how amounts change.' : null), table: seriesTable, legend: seriesLegend, Draw: ({ data }) => <Stacked data={data} centre /> } satisfies KindDef<SeriesData>,
  calendar: {
    id: 'calendar', name: 'Calendar', scale: true, needs: 'A value that is not below zero for each of a run of days, each day given once as a date, covering at most a year.',
    check: (d) => {
      if (!d || !isList(d.days) || d.days.length === 0) return 'This chart needs a list of days, each with its date and a value.';
      const seen = new Set<string>();
      for (const day of d.days) { if (!day || !isDate(day.date)) return `"${String(day?.date)}" is not a date. A date is given as year, month and day, like 2026-12-12.`; if (seen.has(day.date)) return `${formatDate(day.date)} is given more than once.`; seen.add(day.date); if (!isNum(day.value) || day.value < 0) return `The value for ${formatDate(day.date)} must be a number of zero or more.`; }
      const days = d.days.map((x) => dayOf(x.date));
      return Math.max(...days) - Math.min(...days) > 366 ? 'The days cover more than a year. A calendar shows at most one year.' : null;
    },
    table: (d) => ({ head: ['Date', 'Value'], rows: [...d.days].sort((a, b) => a.date.localeCompare(b.date)).map((x) => [formatDate(x.date), show(x.value, d.unit)]) }), Draw: Calendar,
  } satisfies KindDef<CalendarData>,
  timeline: {
    id: 'timeline', name: 'Timeline', needs: 'Two to twenty things that happened, each with its date and a few words saying what.',
    check: (d) => {
      if (!d || !isList(d.events) || d.events.length < 2) return 'A timeline needs at least two things that happened, each with its date.';
      if (d.events.length > 20) return `A timeline shows at most 20 things; it was given ${d.events.length}.`;
      for (const e of d.events) { if (!e || !isDate(e.date)) return `"${String(e?.date)}" is not a date. A date is given as year, month and day, like 2026-12-12.`; if (!isText(e.what)) return `What happened on ${formatDate(e.date)} is missing.`; }
      return null;
    },
    table: (d) => ({ head: ['Date', 'What happened'], rows: [...d.events].sort((a, b) => a.date.localeCompare(b.date)).map((e) => [formatDate(e.date), e.what]) }), Draw: Timeline,
  } satisfies KindDef<TimelineData>,
  gantt: {
    id: 'gantt', name: 'Gantt Chart', needs: 'Up to thirty pieces of work, each with a name, the date it starts and the date it ends; and, if wanted, the group it belongs to (up to eight groups).',
    check: (d) => {
      if (!d || !isList(d.tasks) || d.tasks.length === 0) return 'This chart needs a list of pieces of work, each with a name, a start date and an end date.';
      if (d.tasks.length > 30) return `A Gantt chart shows at most 30 pieces of work; it was given ${d.tasks.length}.`;
      for (const t of d.tasks) { if (!t || !isText(t.name)) return 'Every piece of work needs a name.'; if (!isDate(t.start) || !isDate(t.end)) return `"${t.name}" needs a start date and an end date, each like 2026-12-12.`; if (t.end < t.start) return `"${t.name}" ends (${formatDate(t.end)}) before it starts (${formatDate(t.start)}).`; }
      return groupsOf(d).length > 8 ? `A Gantt chart shows at most 8 groups, one for each series colour; it was given ${groupsOf(d).length}.` : null;
    },
    table: (d) => ({ head: ['', 'Group', 'Starts', 'Ends', 'Days'], rows: d.tasks.map((t) => [t.name, t.group ?? '', formatDate(t.start), formatDate(t.end), String(dayOf(t.end) - dayOf(t.start) + 1)]) }),
    legend: (d) => (groupsOf(d).length > 1 ? groupsOf(d) : []), Draw: Gantt,
  } satisfies KindDef<GanttData>,
  timetable: {
    id: 'timetable', name: 'Timetable', needs: 'Entries, each with the row it belongs to (up to eight rows), what it is, and the times it runs from and to within one day; and the one time zone all the times are in.',
    check: (d) => {
      if (!d || !isList(d.entries) || d.entries.length === 0) return 'A timetable needs a list of entries, each with its row, what it is, and its from and to times.';
      if (!isText(d.zone)) return 'A time is always shown with its time zone. The timetable needs the zone its times are in.';
      for (const e of d.entries) { if (!e || !isText(e.row) || !isText(e.what)) return 'Every entry needs the row it belongs to and what it is.'; if (!isTime(e.from) || !isTime(e.to)) return `"${e.what}" needs its from and to times, each like 09:30.`; if (e.to <= e.from) return `"${e.what}" ends (${e.to}) at or before it starts (${e.from}).`; }
      const rows = new Set(d.entries.map((e) => e.row)).size;
      return rows > 8 ? `A timetable shows at most 8 rows; it was given ${rows}.` : null;
    },
    legend: (d) => { const rows = [...new Set(d.entries.map((e) => e.row))]; return rows.length > 1 ? rows : []; },
    table: (d) => ({ head: ['Row', 'What', 'From', 'To'], rows: d.entries.map((e) => [e.row, e.what, formatTime(e.from, d.zone), formatTime(e.to, d.zone)]) }), Draw: Timetable,
  } satisfies KindDef<TimetableData>,
  candlestick: { id: 'candlestick', name: 'Candlestick Chart', needs: 'Up to sixty periods in order, each with a label and its opening, highest, lowest and closing values.', check: checkPrices, table: priceTable, legend: priceLegend, Draw: ({ data }) => <Prices data={data} candles /> } satisfies KindDef<PriceData>,
  ohlc: { id: 'ohlc', name: 'Open-high-low-close Chart', needs: 'Up to sixty periods in order, each with a label and its opening, highest, lowest and closing values. The tick to the left is the opening value; the tick to the right, the closing.', check: checkPrices, table: priceTable, legend: priceLegend, Draw: ({ data }) => <Prices data={data} candles={false} /> } satisfies KindDef<PriceData>,
  kagi: { id: 'kagi', name: 'Kagi Chart', needs: 'At least three values in order, each with a label, and the reversal amount: how far the value must turn back to start a new line.', check: (d) => checkTurns(d, 'reversal'), table: turnsTable, Draw: Kagi } satisfies KindDef<TurnsData>,
  point_and_figure: { id: 'point_and_figure', name: 'Point and Figure Chart', needs: 'At least three values in order, each with a label, and the size of one box. A cross is a rise of one box; a circle, a fall of one box.', check: (d) => checkTurns(d, 'box'), table: turnsTable, legend: () => ['Rising (crosses)', 'Falling (circles)'], Draw: PointAndFigure } satisfies KindDef<TurnsData>,
};
