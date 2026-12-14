'use client';

import type { ReactNode } from 'react';
import { Button, cx, panel } from '../ui';
import { Progress, type ProgressState } from './progress';
import { StatusPill } from './status-pill';

/** 5.6 Request form with preview. For asking for something to be generated. */
export type RequestState = 'draft' | 'checking' | 'ready' | 'done' | 'refused';

export interface Preview {
  /** What will be made, one line each. */
  willMake: string[];
  /** What is refused, each with its reason. */
  refused: Array<{ what: string; why: string }>;
}

interface Props {
  title: string;
  state: RequestState;
  /** The Form that takes the request. */
  form: ReactNode;
  /** The check in progress, shown while the state is "checking". */
  progress?: ProgressState;
  onCancelCheck?: () => void;
  preview?: Preview;
  onCheck: () => void;
  onConfirm: () => void;
  /** What was made, in words, once done. */
  doneText?: string;
}

const STATE: Record<RequestState, { look: 'neutral' | 'attention' | 'good' | 'problem'; words: string }> = {
  draft: { look: 'neutral', words: 'Draft' },
  checking: { look: 'attention', words: 'Checking' },
  ready: { look: 'attention', words: 'Ready to confirm' },
  done: { look: 'good', words: 'Done' },
  refused: { look: 'problem', words: 'Refused' },
};

export function RequestForm(p: Props) {
  const canConfirm = p.state === 'ready' && (p.preview?.willMake.length ?? 0) > 0;
  return (
    <div data-widget="request-form" data-state={p.state} className="flex w-full min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-display text-lg font-semibold text-ink">{p.title}</h2>
        <StatusPill look={STATE[p.state].look}>{STATE[p.state].words}</StatusPill>
      </div>
      {p.form}
      {p.state === 'draft' ? <div><Button onClick={p.onCheck}>Check and preview</Button></div> : null}
      {p.state === 'checking' && p.progress ? <Progress progress={p.progress} onCancel={p.onCancelCheck} /> : null}
      {p.preview && p.state !== 'draft' && p.state !== 'checking' ? (
        <section data-preview className={cx(panel, 'flex flex-col gap-3 p-4 font-sans text-base text-ink sm:text-sm')}>
          <h3 className="font-display text-base font-semibold">What will be made</h3>
          {p.preview.willMake.length ? <ul className="m-0 flex list-disc flex-col gap-1 pl-5">{p.preview.willMake.map((w) => <li key={w}>{w}</li>)}</ul> : <p className="text-muted">Nothing will be made.</p>}
          <h3 className="font-display text-base font-semibold">What is refused, and why</h3>
          {p.preview.refused.length ? (
            <ul data-refused className="m-0 flex list-disc flex-col gap-1 pl-5">{p.preview.refused.map((r) => <li key={r.what}><span className="font-semibold">{r.what}: </span>{r.why}</li>)}</ul>
          ) : <p className="text-muted">Nothing is refused.</p>}
          {p.state === 'ready' || p.state === 'refused' ? (
            <div className="flex flex-wrap items-center gap-3">
              <Button look="main" data-action="confirm" disabled={!canConfirm} onClick={p.onConfirm}>Confirm</Button>
              {!canConfirm ? <span className="text-muted">Confirm is off: nothing in this request can be made.</span> : <span className="text-muted">Nothing is made until you confirm.</span>}
            </div>
          ) : null}
        </section>
      ) : null}
      {p.state === 'done' ? <Progress progress={{ state: 'done', produced: p.doneText ?? 'The request was carried out.' }} /> : null}
    </div>
  );
}
