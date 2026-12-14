'use client';

import { Button, controlBox, cx, focusRing } from '../ui';
import { StatusPill } from '../widgets/status-pill';
import { describedBy, FieldShell, widthClass, type FieldProps } from './field-shell';

export interface Choice {
  value: string;
  label: string;
}

/** One whole line that can be tapped, not only the small circle or box. At least 44 px tall on a phone. */
const line = 'flex min-h-11 cursor-pointer items-center gap-3 rounded-md px-1 font-sans text-base text-ink sm:min-h-8 sm:text-sm';
const mark = cx('size-5 shrink-0 accent-action sm:size-4', focusRing);
const labelOf = (choices: Choice[], value: string) => choices.find((c) => c.value === value)?.label ?? '';

interface OneProps extends FieldProps {
  choices: Choice[];
  /** Empty until the person chooses, unless the template gives a default. */
  value: string;
  onChange: (value: string) => void;
}

/** Choice (radio): one of up to 5. All choices visible, one per line; nothing chosen until the person chooses. */
export function ChoiceRadio(p: OneProps) {
  return (
    <FieldShell {...p} group readOnlyText={labelOf(p.choices, p.value)}>
      <div role="radiogroup" data-control="choice_radio" aria-required={p.required} aria-invalid={p.error ? true : undefined} className="flex flex-col">
        {p.choices.map((c) => (
          <label key={c.value} className={line}>
            <input type="radio" className={mark} name={p.id} value={c.value} checked={p.value === c.value} disabled={Boolean(p.offReason)} onChange={() => p.onChange(c.value)} />
            {c.label}
          </label>
        ))}
      </div>
    </FieldShell>
  );
}

interface SeveralProps extends FieldProps {
  choices: Choice[];
  value: string[];
  onChange: (value: string[]) => void;
}

/** Multi-choice (checkboxes): several of up to 10. All visible, one per line; "Select all" when there are more than 5. */
export function MultiChoice(p: SeveralProps) {
  const all = p.choices.length > 0 && p.choices.every((c) => p.value.includes(c.value));
  const toggle = (v: string) => p.onChange(p.value.includes(v) ? p.value.filter((x) => x !== v) : p.choices.map((c) => c.value).filter((x) => x === v || p.value.includes(x)));
  return (
    <FieldShell {...p} group readOnlyText={p.choices.filter((c) => p.value.includes(c.value)).map((c) => c.label).join(', ')}>
      <div data-control="multi_choice" className="flex flex-col">
        {p.choices.length > 5 ? (
          <label className={cx(line, 'font-semibold')}>
            <input type="checkbox" className={mark} data-select-all checked={all} disabled={Boolean(p.offReason)} onChange={() => p.onChange(all ? [] : p.choices.map((c) => c.value))} />
            Select all
          </label>
        ) : null}
        {p.choices.map((c) => (
          <label key={c.value} className={line}>
            <input type="checkbox" className={mark} name={p.id} value={c.value} checked={p.value.includes(c.value)} disabled={Boolean(p.offReason)} onChange={() => toggle(c.value)} />
            {c.label}
          </label>
        ))}
      </div>
    </FieldShell>
  );
}

interface YesNoProps extends Omit<FieldProps, 'label'> {
  /** A statement that is true when ticked. */
  label: string;
  value: boolean;
  onChange: (value: boolean) => void;
}

/** Yes or no: a single checkbox whose label is a statement that is true when ticked. Never a pick list with Yes and No. */
export function YesNo(p: YesNoProps) {
  if (p.readOnly) return <FieldShell {...p} readOnlyText={p.value ? 'Yes' : 'No'}>{null}</FieldShell>;
  return (
    <div data-field={p.id} data-proposed={p.proposed ? 'true' : undefined} data-has-error={p.error ? 'true' : undefined} className="flex min-w-0 flex-col gap-1">
      <div className="flex flex-col gap-1 sm:flex-row sm:flex-wrap sm:items-center sm:gap-3">
        <label className={cx(line, 'font-semibold')}>
          <input id={p.id} type="checkbox" data-control="yes_no" className={mark} checked={p.value} disabled={Boolean(p.offReason)} aria-invalid={p.error ? true : undefined} aria-describedby={describedBy(p)} onChange={(e) => p.onChange(e.target.checked)} />
          <span>{p.label}{p.required ? <span aria-hidden="true"> *</span> : null}</span>
        </label>
        {p.proposed ? <StatusPill look="proposed">Proposed</StatusPill> : null}
        {p.proposed && p.onAccept ? <Button onClick={p.onAccept}>Accept</Button> : null}
        {p.error ? <p id={`${p.id}-error`} role="alert" className="font-sans text-sm font-semibold text-problem">{p.error}</p> : null}
        {p.offReason ? <p id={`${p.id}-reason`} className="font-sans text-sm text-muted">{p.offReason}</p> : null}
      </div>
      {p.help ? <p id={`${p.id}-help`} className="font-sans text-sm text-muted">{p.help}</p> : null}
    </div>
  );
}

/** Pick list: one of 6 to 10. Shows "Select…" until chosen; choices in a stated order. On a phone this is the phone's own picker. */
export function PickList(p: OneProps) {
  return (
    <FieldShell {...p} readOnlyText={labelOf(p.choices, p.value)}>
      <select
        id={p.id}
        data-control="pick_list"
        className={cx(controlBox, widthClass(p.width))}
        value={p.value}
        required={p.required}
        disabled={Boolean(p.offReason)}
        aria-invalid={p.error ? true : undefined}
        aria-describedby={describedBy(p)}
        onChange={(e) => p.onChange(e.target.value)}
      >
        <option value="">Select…</option>
        {p.choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
      </select>
    </FieldShell>
  );
}
