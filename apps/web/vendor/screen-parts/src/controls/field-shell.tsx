import type { ReactNode } from 'react';
import { Button, cx } from '../ui';
import { StatusPill } from '../widgets/status-pill';

/**
 * What is true for every control (guidelines 4a): the label above in plain words, `*` when required, help under the
 * label, the error beside the control, a reason beside a control that cannot be used, a read-only value as text,
 * and the Proposed pill on a value the AI filled in until the person accepts it.
 */
export interface FieldProps {
  /** The field's id. What a person enters is stored against this, never against a position. */
  id: string;
  label: string;
  help?: string;
  /** Steps of help, shown as a numbered list under the help text. */
  helpSteps?: string[];
  /** Told when the control itself finds what was typed cannot stand (a date that cannot be read, a number out of range), and when that clears. The screen lists it at the top with the other errors. */
  onProblem?: (problem: string | null) => void;
  /** An example only. Never the label. */
  example?: string;
  placeholder?: string;
  required?: boolean;
  error?: string;
  /** When given, the control is greyed and this reason is shown beside it. */
  offReason?: string;
  /** A read-only value is shown as text, not as a greyed box. */
  readOnly?: boolean;
  /** Filled in by AI and not yet accepted. */
  proposed?: boolean;
  onAccept?: () => void;
  /** Short for a code or a number, full for a sentence. */
  width?: 'short' | 'full';
}

export const helpId = (id: string) => `${id}-help`;
export const errorId = (id: string) => `${id}-error`;
export const reasonId = (id: string) => `${id}-reason`;

/** The ids a control points at with aria-describedby, in reading order. */
export function describedBy(p: Pick<FieldProps, 'id' | 'help' | 'error' | 'offReason'>, extra?: string): string | undefined {
  const ids = [p.help && helpId(p.id), extra, p.error && errorId(p.id), p.offReason && p.offReason.trim() && reasonId(p.id)].filter(Boolean);
  return ids.length ? ids.join(' ') : undefined;
}

export const widthClass = (width: FieldProps['width'], fallback: 'short' | 'full' = 'full') =>
  (width ?? fallback) === 'short' ? 'w-full sm:w-48' : 'w-full';

interface ShellProps extends FieldProps {
  /** A set of radio buttons or checkboxes is a group with a legend; everything else has a label tied to its control. */
  group?: boolean;
  /** What a read-only field shows. */
  readOnlyText?: string;
  /** A line under the control, such as a count against a limit. */
  note?: ReactNode;
  children: ReactNode;
}

export function FieldShell(p: ShellProps) {
  const labelText = (
    <>
      {p.label}
      {p.required ? <span aria-hidden="true"> *</span> : null}
      {p.required ? <span className="sr-only"> (required)</span> : null}
    </>
  );
  const labelClass = 'font-sans text-sm font-semibold text-ink';
  const head = (
    <div className="flex flex-wrap items-center gap-2">
      {p.group ? <legend className={labelClass}>{labelText}</legend> : p.readOnly ? <span className={labelClass}>{labelText}</span> : <label htmlFor={p.id} className={labelClass}>{labelText}</label>}
      {p.proposed ? <StatusPill look="proposed">Proposed</StatusPill> : null}
    </div>
  );
  const body = (
    <>
      {head}
      {p.help ? <p id={helpId(p.id)} className="font-sans text-sm text-muted">{p.help}</p> : null}
      {p.helpSteps && p.helpSteps.length ? <ol data-help-steps className="m-0 flex list-decimal flex-col gap-0.5 pl-5 font-sans text-sm text-muted">{p.helpSteps.map((step) => <li key={step}>{step}</li>)}</ol> : null}
      {p.readOnly ? (
        <p data-read-only className="font-sans text-base text-ink sm:text-sm">{p.readOnlyText || 'Not given'}</p>
      ) : (
        <div className="flex flex-col gap-1 sm:flex-row sm:flex-wrap sm:items-start sm:gap-3">
          <div className={cx('min-w-0', widthClass(p.width) === 'w-full' ? 'w-full sm:flex-1' : 'w-full sm:w-auto')}>{p.children}</div>
          {p.error ? <p id={errorId(p.id)} role="alert" className="font-sans text-sm font-semibold text-problem sm:max-w-xs sm:pt-2">{p.error}</p> : null}
          {p.offReason && p.offReason.trim() ? <p id={reasonId(p.id)} className="font-sans text-sm text-muted sm:max-w-xs sm:pt-2">{p.offReason}</p> : null}
        </div>
      )}
      {!p.readOnly && p.note ? <div className="font-sans text-sm text-muted">{p.note}</div> : null}
      {p.proposed && p.onAccept && !p.readOnly ? (
        <div><Button onClick={p.onAccept}>Accept</Button></div>
      ) : null}
    </>
  );
  const common = { 'data-field': p.id, 'data-proposed': p.proposed ? 'true' : undefined, 'data-has-error': p.error ? 'true' : undefined };
  return p.group && !p.readOnly ? (
    <fieldset {...common} id={p.id} disabled={Boolean(p.offReason)} className="m-0 flex min-w-0 flex-col gap-1 border-0 p-0" aria-describedby={describedBy(p)}>{body}</fieldset>
  ) : (
    <div {...common} className="flex min-w-0 flex-col gap-1">{body}</div>
  );
}
