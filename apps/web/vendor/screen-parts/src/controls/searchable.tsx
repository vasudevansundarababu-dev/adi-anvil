'use client';

import { useId, useState, type KeyboardEvent } from 'react';
import { controlBox, cx, focusRing } from '../ui';
import { describedBy, FieldShell, widthClass, type FieldProps } from './field-shell';
import type { Choice } from './choices';

interface Props extends FieldProps {
  choices: Choice[];
  /** One value, or several when `several` is set. */
  value: string[];
  onChange: (value: string[]) => void;
  several?: boolean;
}

/** The choices whose label holds every word typed, in their stated order. */
export function matchChoices(choices: Choice[], typed: string): Choice[] {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  return choices.filter((c) => words.every((w) => c.label.toLowerCase().includes(w)));
}

/**
 * Searchable pick list: one or several of more than 10. Type to search; what is chosen is shown as removable chips
 * when several may be chosen. Works from the keyboard (arrows move, Enter chooses, Escape closes), by touch, by mouse
 * and for assistive technology: a choice is chosen by an ordinary press on it. The list closes when focus leaves the control.
 */
export function SearchablePickList(p: Props) {
  const listId = useId();
  const [typed, setTyped] = useState('');
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const off = Boolean(p.offReason);
  const shown = matchChoices(p.choices, typed);
  const chosen = p.choices.filter((c) => p.value.includes(c.value));
  const single = !p.several ? chosen[0] : undefined;

  const choose = (c: Choice) => {
    if (p.several) p.onChange(p.value.includes(c.value) ? p.value.filter((v) => v !== c.value) : [...p.value, c.value]);
    else { p.onChange([c.value]); setOpen(false); }
    setTyped('');
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setOpen(true); setAt((i) => Math.min(i + 1, Math.max(shown.length - 1, 0))); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setAt((i) => Math.max(i - 1, 0)); }
    else if (e.key === 'Enter' && open && shown[at]) { e.preventDefault(); choose(shown[at]); }
    else if (e.key === 'Escape') { setOpen(false); setTyped(''); }
    else if (e.key === 'Backspace' && typed === '' && p.several && p.value.length) p.onChange(p.value.slice(0, -1));
  };

  return (
    <FieldShell {...p} readOnlyText={chosen.map((c) => c.label).join(', ')}>
      <div data-control={p.several ? 'searchable_multi_pick' : 'searchable_pick_list'} className={cx('relative flex flex-col gap-2', widthClass(p.width))} onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) { setOpen(false); setTyped(''); } }}>
        {p.several && chosen.length ? (
          <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-label={`Chosen for ${p.label}`}>
            {chosen.map((c) => (
              <li key={c.value} data-chip className="inline-flex items-center gap-1 rounded-full border border-line bg-panel py-1 pl-3 pr-1 font-sans text-sm text-ink">
                {c.label}
                <button type="button" aria-label={`Remove ${c.label}`} disabled={off} className={cx('inline-flex size-11 items-center justify-center rounded-full text-muted sm:size-6', focusRing)} onClick={() => p.onChange(p.value.filter((v) => v !== c.value))}>
                  <span aria-hidden="true">×</span>
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        <input
          id={p.id}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && shown[at] ? `${listId}-${shown[at].value}` : undefined}
          aria-invalid={p.error ? true : undefined}
          aria-describedby={describedBy(p)}
          className={cx(controlBox, 'w-full')}
          placeholder={single ? single.label : 'Type to search'}
          value={open || typed ? typed : single?.label ?? ''}
          disabled={off}
          onFocus={() => { setOpen(true); setAt(0); }}
          onChange={(e) => { setTyped(e.target.value); setOpen(true); setAt(0); }}
          onKeyDown={onKey}
        />
        {open ? (
          <ul id={listId} role="listbox" aria-multiselectable={p.several || undefined} aria-label={p.label} className="absolute top-full z-30 m-0 mt-1 max-h-64 w-full list-none overflow-y-auto rounded-md border border-control bg-panel p-1 shadow-panel">
            {shown.length === 0 ? (
              <li className="px-3 py-2 font-sans text-sm text-muted">No matches for '{typed}'.</li>
            ) : shown.map((c, i) => (
              <li
                key={c.value}
                id={`${listId}-${c.value}`}
                role="option"
                aria-selected={p.value.includes(c.value)}
                className={cx('flex min-h-11 cursor-pointer items-center gap-2 rounded px-3 font-sans text-base text-ink sm:min-h-9 sm:text-sm', i === at && 'bg-action-tint')}
                tabIndex={-1}
                onPointerDown={(e) => e.preventDefault()}
                onClick={() => { choose(c); if (p.several) document.getElementById(p.id)?.focus(); }}
              >
                <span aria-hidden="true" className="w-4">{p.value.includes(c.value) ? '✓' : ''}</span>
                {c.label}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </FieldShell>
  );
}
