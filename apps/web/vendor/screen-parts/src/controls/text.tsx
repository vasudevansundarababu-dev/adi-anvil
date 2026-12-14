'use client';

import { useEffect, useState } from 'react';
import { controlBox, cx } from '../ui';
import { describedBy, FieldShell, widthClass, type FieldProps } from './field-shell';

interface TextProps extends FieldProps {
  value: string;
  onChange: (value: string) => void;
  /** The most characters allowed. Shown when there is one. */
  limit?: number;
}

/** Text box: one line. Shows the limit when there is one; trims spaces at the ends. */
export function TextBox(p: TextProps) {
  const noteId = `${p.id}-count`;
  return (
    <FieldShell {...p} readOnlyText={p.value} note={p.limit ? <span id={noteId}>{p.value.length} of {p.limit} characters</span> : undefined}>
      <input
        id={p.id}
        type="text"
        data-control="text_box"
        className={cx(controlBox, widthClass(p.width))}
        value={p.value}
        maxLength={p.limit}
        placeholder={p.placeholder ?? p.example}
        required={p.required}
        disabled={Boolean(p.offReason)}
        aria-invalid={p.error ? true : undefined}
        aria-describedby={describedBy(p, p.limit ? noteId : undefined)}
        onChange={(e) => p.onChange(e.target.value)}
        onBlur={(e) => { const t = e.target.value.trim(); if (t !== e.target.value) p.onChange(t); }}
      />
    </FieldShell>
  );
}

/** Long text box: several lines. Grows with the text up to a set height, then scrolls; shows the count against the limit. */
export function LongTextBox(p: TextProps) {
  const noteId = `${p.id}-count`;
  return (
    <FieldShell {...p} readOnlyText={p.value} note={<span id={noteId}>{p.limit ? `${p.value.length} of ${p.limit} characters` : `${p.value.length} characters`}</span>}>
      <textarea
        id={p.id}
        data-control="long_text_box"
        className={cx(controlBox, 'field-sizing-content max-h-64 min-h-24 w-full overflow-y-auto')}
        value={p.value}
        maxLength={p.limit}
        placeholder={p.placeholder ?? p.example}
        required={p.required}
        disabled={Boolean(p.offReason)}
        aria-invalid={p.error ? true : undefined}
        aria-describedby={describedBy(p, noteId)}
        onChange={(e) => p.onChange(e.target.value)}
      />
    </FieldShell>
  );
}

interface NumberProps extends FieldProps {
  /** The number as typed. Empty when nothing is entered. */
  value: string;
  onChange: (value: string) => void;
  unit?: string;
  min?: number;
  max?: number;
  /** Whether a decimal point is allowed. */
  decimals?: boolean;
}

/** Whether what is in the box could still become a number as the person types: digits, one leading minus and (when allowed) one decimal point. */
export function couldBeNumber(text: string, decimals = false): boolean {
  return (decimals ? /^-?\d*(\.\d*)?$/ : /^-?\d*$/).test(text);
}

/** What is wrong with a typed number, in plain words, or null. An empty box is not a problem here; "required" is checked elsewhere. */
export function numberProblem(text: string, want: { min?: number; max?: number; decimals?: boolean } = {}): string | null {
  if (text === '') return null;
  if (!couldBeNumber(text, want.decimals) || !/\d/.test(text) || text.endsWith('.')) return 'This is not a whole number yet. Finish it or clear it.'.replace('a whole number', want.decimals ? 'a number' : 'a whole number');
  const n = Number(text);
  if ((want.min !== undefined && n < want.min) || (want.max !== undefined && n > want.max)) return `${n.toLocaleString('en-GB')} is outside what is allowed. ${rangeText(want.min, want.max)}`;
  return null;
}

/** The allowed range in words, or nothing when there is none. */
export function rangeText(min?: number, max?: number): string | undefined {
  const n = (v: number) => v.toLocaleString('en-GB');
  if (min !== undefined && max !== undefined) return `Between ${n(min)} and ${n(max)}.`;
  if (min !== undefined) return `${n(min)} or more.`;
  if (max !== undefined) return `${n(max)} or less.`;
  return undefined;
}

/**
 * Number box: the unit beside it; states the allowed range; refuses letters. Never a slider.
 * A letter typed is simply not taken. A paste that is not a number is not taken either, and says so: it is never
 * quietly turned into a different number. A number left unfinished or out of range shows an error.
 */
export function NumberBox(p: NumberProps) {
  const noteId = `${p.id}-range`;
  const range = rangeText(p.min, p.max);
  const [notTaken, setNotTaken] = useState<string | null>(null);
  const problem = numberProblem(p.value, p);
  const { onProblem } = p;
  useEffect(() => { onProblem?.(problem); }, [problem, onProblem]);
  const error = p.error ?? notTaken ?? problem ?? undefined;
  return (
    <FieldShell {...p} error={error} width={p.width ?? 'short'} readOnlyText={p.value ? `${p.value}${p.unit ? ` ${p.unit}` : ''}` : ''} note={range ? <span id={noteId}>{range}</span> : undefined}>
      <div className="flex items-center gap-2">
        <input
          id={p.id}
          type="text"
          inputMode={p.decimals ? 'decimal' : 'numeric'}
          data-control="number_box"
          className={cx(controlBox, 'font-mono tabular-nums', widthClass(p.width, 'short'))}
          value={p.value}
          placeholder={p.placeholder ?? p.example}
          required={p.required}
          disabled={Boolean(p.offReason)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy({ ...p, error }, range ? noteId : undefined)}
          onChange={(e) => {
            const typed = e.target.value;
            if (couldBeNumber(typed, p.decimals)) { setNotTaken(null); p.onChange(typed); return; }
            setNotTaken(typed.length - p.value.length > 1 ? `"${typed}" was not entered: it is not a number. Nothing was changed.` : null);
          }}
        />
        {p.unit ? <span data-unit className="font-sans text-base text-ink sm:text-sm">{p.unit}</span> : null}
      </div>
    </FieldShell>
  );
}
