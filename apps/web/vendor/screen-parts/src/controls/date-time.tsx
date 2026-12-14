'use client';

import { useEffect, useRef, useState } from 'react';
import { formatDate, formatTime, parseDate } from '../format';
import { controlBox, cx, focusRing } from '../ui';
import { describedBy, FieldShell, widthClass, type FieldProps } from './field-shell';

interface DateProps extends FieldProps {
  /** 'YYYY-MM-DD', or '' when nothing is entered. */
  value: string;
  onChange: (value: string) => void;
  /** The earliest and latest dates allowed, as 'YYYY-MM-DD'. */
  earliest?: string;
  latest?: string;
}

/** The earliest and latest allowed, in words. */
export function dateLimitsText(earliest?: string, latest?: string): string | undefined {
  if (earliest && latest) return `From ${formatDate(earliest)} to ${formatDate(latest)}.`;
  if (earliest) return `${formatDate(earliest)} or later.`;
  if (latest) return `${formatDate(latest)} or earlier.`;
  return undefined;
}

/** What is wrong with a date against the earliest and latest allowed, in plain words, or null. */
export function dateProblem(value: string, earliest?: string, latest?: string): string | null {
  if (!value) return null;
  if (earliest && value < earliest) return `${formatDate(value)} is before the earliest date allowed, ${formatDate(earliest)}.`;
  if (latest && value > latest) return `${formatDate(value)} is after the latest date allowed, ${formatDate(latest)}.`;
  return null;
}

/**
 * Date picker: one box in the one date format (12 Dec 2026). Typing a date also works. The calendar button opens the
 * device's own calendar, which on a phone is the phone's own picker. Never three separate boxes.
 */
export function DatePicker(p: DateProps) {
  const [text, setText] = useState(formatDate(p.value));
  const [notADate, setNotADate] = useState(false);
  const native = useRef<HTMLInputElement>(null);
  useEffect(() => { setText(formatDate(p.value)); }, [p.value]);
  const noteId = `${p.id}-limits`;
  const limits = dateLimitsText(p.earliest, p.latest);
  const off = Boolean(p.offReason);

  const settle = () => {
    if (text.trim() === '') { setNotADate(false); if (p.value !== '') p.onChange(''); return; }
    const parsed = parseDate(text);
    if (!parsed) { setNotADate(true); return; }
    setNotADate(false);
    setText(formatDate(parsed));
    if (parsed !== p.value) p.onChange(parsed);
  };
  const problem = notADate ? `"${text.trim()}" is not a date. Enter it like 12 Dec 2026.` : dateProblem(p.value, p.earliest, p.latest);
  const { onProblem } = p;
  useEffect(() => { onProblem?.(problem); }, [problem, onProblem]);
  const error = p.error ?? problem ?? undefined;

  return (
    <FieldShell {...p} error={error} width={p.width ?? 'short'} readOnlyText={formatDate(p.value)} note={limits ? <span id={noteId}>{limits}</span> : undefined}>
      <div className="flex items-center gap-2" data-control="date_picker">
        <input
          id={p.id}
          type="text"
          className={cx(controlBox, widthClass(p.width, 'short'))}
          value={text}
          placeholder={p.example ?? '12 Dec 2026'}
          required={p.required}
          disabled={off}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy({ ...p, error }, limits ? noteId : undefined)}
          onChange={(e) => setText(e.target.value)}
          onBlur={settle}
          onKeyDown={(e) => { if (e.key === 'Enter') settle(); }}
        />
        <span className="relative inline-flex">
          <button type="button" disabled={off} aria-label={`Open the calendar for ${p.label}`} className={cx('inline-flex size-11 items-center justify-center rounded-md border border-control bg-panel text-ink sm:size-10 disabled:opacity-60', focusRing)} onClick={() => { const el = native.current; if (el?.showPicker) el.showPicker(); else el?.focus(); }}>
            <svg aria-hidden="true" viewBox="0 0 24 24" className="size-5 fill-none stroke-current stroke-2"><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></svg>
          </button>
          <input ref={native} type="date" tabIndex={-1} aria-hidden="true" className="pointer-events-none absolute inset-0 size-full opacity-0" value={p.value} min={p.earliest} max={p.latest} disabled={off} onChange={(e) => { setNotADate(false); p.onChange(e.target.value); }} />
        </span>
      </div>
    </FieldShell>
  );
}

interface TimeProps extends FieldProps {
  /** 'HH:mm', or '' when nothing is entered. */
  value: string;
  onChange: (value: string) => void;
  /** The time zone the time is in. Always shown. The project's time zone by default. */
  zone: string;
}

/** Time: always shown with its time zone. There is no time without a zone. */
export function TimeField(p: TimeProps) {
  if (!p.zone || !p.zone.trim()) throw new Error('A time is always shown with its time zone.');
  const zoneId = `${p.id}-zone`;
  return (
    <FieldShell {...p} width={p.width ?? 'short'} readOnlyText={formatTime(p.value, p.zone)}>
      <div className="flex items-center gap-2" data-control="time">
        <input
          id={p.id}
          type="time"
          className={cx(controlBox, 'font-mono tabular-nums', widthClass(p.width, 'short'))}
          value={p.value}
          required={p.required}
          disabled={Boolean(p.offReason)}
          aria-invalid={p.error ? true : undefined}
          aria-describedby={describedBy(p, zoneId)}
          onChange={(e) => p.onChange(e.target.value)}
        />
        <span id={zoneId} data-zone className="font-sans text-base text-ink sm:text-sm">{p.zone}</span>
      </div>
    </FieldShell>
  );
}
