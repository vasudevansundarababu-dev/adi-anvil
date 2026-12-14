/**
 * One date format everywhere: 12 Dec 2026 (day, short month, four-digit year). A time is always shown with its zone.
 * Dates travel as 'YYYY-MM-DD' and times as 'HH:mm'; these functions only turn them into what a person reads.
 */
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'] as const;

const valid = (y: number, m: number, d: number) => {
  const t = new Date(Date.UTC(y, m - 1, d));
  return t.getUTCFullYear() === y && t.getUTCMonth() === m - 1 && t.getUTCDate() === d;
};
const iso = (y: number, m: number, d: number) => `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;

/** '2026-12-12' becomes '12 Dec 2026'. Anything that is not a real date gives ''. */
export function formatDate(value: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? '');
  if (!m) return '';
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  if (!valid(y, mo, d)) return '';
  return `${String(d).padStart(2, '0')} ${MONTHS[mo - 1]} ${y}`;
}

/** What a person typed becomes 'YYYY-MM-DD', or null. Accepts 12 Dec 2026, 12 December 2026, 12/12/2026, 12-12-2026, 2026-12-12. */
export function parseDate(text: string): string | null {
  const t = text.trim();
  let m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(t);
  if (m) return valid(+m[1]!, +m[2]!, +m[3]!) ? iso(+m[1]!, +m[2]!, +m[3]!) : null;
  m = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$/.exec(t);
  if (m) return valid(+m[3]!, +m[2]!, +m[1]!) ? iso(+m[3]!, +m[2]!, +m[1]!) : null;
  m = /^(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})$/.exec(t);
  if (m) {
    const mo = MONTHS.findIndex((n) => m![2]!.toLowerCase().startsWith(n.toLowerCase())) + 1;
    return mo > 0 && valid(+m[3]!, mo, +m[1]!) ? iso(+m[3]!, mo, +m[1]!) : null;
  }
  return null;
}

/** '14:02' with its zone becomes '14:02 Asia/Kolkata'. There is no way to format a time without a zone. */
export function formatTime(value: string | null | undefined, zone: string): string {
  if (!zone.trim()) throw new Error('A time is always shown with its time zone.');
  const m = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(value ?? '');
  return m ? `${m[1]}:${m[2]} ${zone}` : '';
}

/** A moment becomes '12 Dec 2026, 14:02 Asia/Kolkata', worked out in that zone. */
export function formatDateTime(moment: Date | string, zone: string): string {
  if (!zone.trim()) throw new Error('A time is always shown with its time zone.');
  const at = typeof moment === 'string' ? new Date(moment) : moment;
  if (Number.isNaN(at.getTime())) return '';
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(at);
  const p = (type: string) => parts.find((x) => x.type === type)?.value ?? '';
  return `${formatDate(`${p('year')}-${p('month')}-${p('day')}`)}, ${p('hour')}:${p('minute')} ${zone}`;
}

/** A file size in words: 1.5 MB. */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 102.4) / 10} KB`;
  return `${Math.round(bytes / (1024 * 102.4)) / 10} MB`;
}
