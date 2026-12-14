'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { Button, cx, panel } from '../ui';

/** 5.1 Form. For a fixed set of single values. One column, labels above, never side-by-side fields. */
export type FormState = 'untouched' | 'unsaved' | 'saved' | 'errors';

/** The form's state in words. Saved always carries its time, and who when given. */
export function formStateText(state: FormState, savedAt?: string, savedBy?: string, errorCount?: number): string {
  if (state === 'unsaved') return 'Unsaved changes';
  if (state === 'saved') return `Saved${savedAt ? ` ${savedAt}` : ''}${savedBy ? ` by ${savedBy}` : ''}`;
  if (state === 'errors') return errorCount === 1 ? '1 error to fix' : `${errorCount ?? 'Some'} errors to fix`;
  return 'No changes yet';
}

interface FormProps {
  title: string;
  /** One line of help. */
  help?: string;
  state: FormState;
  savedAt?: string;
  savedBy?: string;
  errorCount?: number;
  children: ReactNode;
}

export function Form(p: FormProps) {
  return (
    <section data-widget="form" data-state={p.state} className={cx(panel, 'flex w-full min-w-0 flex-col gap-4 p-4 sm:p-6')}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-display text-lg font-semibold text-ink">{p.title}</h2>
        <span data-form-state className="font-sans text-sm text-muted">{formStateText(p.state, p.savedAt, p.savedBy, p.errorCount)}</span>
      </div>
      {p.help ? <p className="font-sans text-sm text-muted">{p.help}</p> : null}
      <div className="flex max-w-2xl flex-col gap-5">{p.children}</div>
    </section>
  );
}

/** A heading that groups fields inside a form. Also how a record with parts is shown: a grouped set of fields under one heading. */
export function FormGroup({ heading, help, children }: { heading: string; help?: string; children: ReactNode }) {
  return (
    <fieldset data-form-group className="m-0 flex min-w-0 flex-col gap-4 border-0 border-t border-line p-0 pt-4">
      <legend className="font-display text-base font-semibold text-ink">{heading}</legend>
      {help ? <p className="font-sans text-sm text-muted">{help}</p> : null}
      {children}
    </fieldset>
  );
}

interface SaveSubmitProps {
  /** The bar appears at the top and again at the bottom of every dynamic screen. */
  place: 'top' | 'bottom';
  state: FormState;
  savedAt?: string;
  savedBy?: string;
  errorCount?: number;
  onSave: () => void;
  /** Says clearly when a save has not reached the server; what was typed is kept. */
  notReached?: boolean;
  /** The word on the submit button: Submit, Confirm. */
  submitWord?: string;
  onSubmit: () => void;
  /** When Submit cannot be pressed: it is greyed and this reason is shown beside it. It is never hidden. */
  submitOffReason?: string;
  /** What Submit will do, said before it does something that cannot be undone. */
  submitWillDo?: string;
}

/**
 * Standard inclusion (section 6): Save and Submit, side by side, at the top and again at the bottom. Submit is
 * always shown. On a phone the bottom bar is fixed to the bottom of the screen, always in view.
 */
export function SaveSubmit(p: SaveSubmitProps) {
  const [asking, setAsking] = useState(false);
  const word = p.submitWord ?? 'Submit';
  const off = Boolean(p.submitOffReason);
  const reasonId = `submit-reason-${p.place}`;
  return (
    <div
      data-inclusion="save-submit"
      data-place={p.place}
      data-phone-form={p.place === 'bottom' ? 'fixed-at-bottom' : undefined}
      className={cx(
        'flex flex-wrap items-center gap-3 font-sans',
        p.place === 'top' ? 'justify-end' : 'fixed inset-x-0 bottom-0 z-30 justify-end border-t border-line bg-panel px-4 py-3 sm:static sm:rounded-lg sm:border',
      )}
    >
      {asking ? (
        <div role="alertdialog" aria-label={`${word}?`} className="flex w-full flex-wrap items-center justify-end gap-3">
          <span className="text-base text-ink sm:text-sm">{p.submitWillDo}</span>
          <Button onClick={() => setAsking(false)}>Cancel</Button>
          <Button look="main" data-action="confirm-submit" onClick={() => { setAsking(false); p.onSubmit(); }}>{word}</Button>
        </div>
      ) : (
        <>
          <span data-save-state role="status" className={cx('text-sm', p.notReached ? 'font-semibold text-problem' : 'text-muted')}>
            {p.notReached ? 'Not saved yet: the save did not reach the server. What you typed is kept here. Press Save to try again.' : formStateText(p.state, p.savedAt, p.savedBy, p.errorCount)}
          </span>
          <Button look="main" data-action="save" className="flex-1 sm:flex-none" onClick={p.onSave}>Save</Button>
          <Button data-action="submit" className="flex-1 sm:flex-none" disabled={off} aria-describedby={off ? reasonId : undefined} onClick={() => (p.submitWillDo ? setAsking(true) : p.onSubmit())}>{word}</Button>
          {off ? <span id={reasonId} data-submit-reason className="w-full text-right text-sm text-muted sm:w-auto">{word} is off: {p.submitOffReason}</span> : null}
        </>
      )}
    </div>
  );
}

/** Leaving with unsaved changes asks first. */
export function useAskBeforeLeaving(unsaved: boolean) {
  useEffect(() => {
    if (!unsaved) return;
    const ask = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener('beforeunload', ask);
    return () => window.removeEventListener('beforeunload', ask);
  }, [unsaved]);
}
