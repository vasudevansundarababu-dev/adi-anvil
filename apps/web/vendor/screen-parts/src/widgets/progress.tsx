'use client';

import { useCallback, useRef, useState } from 'react';
import { Button, cx } from '../ui';

/**
 * 5.15 Progress indicator. For anything that takes time, and always for an AI call. It says what is happening in
 * words; over a few seconds it says roughly how long and lets the person keep working or cancel; it ends by saying
 * it finished and what it produced, or that it failed and why. Nothing is half-applied.
 */
export type ProgressState =
  | { state: 'idle' }
  | { state: 'running'; words: string; secondsLeft?: number }
  | { state: 'done'; produced: string }
  | { state: 'failed'; why: string }
  | { state: 'cancelled' };

export function Progress({ progress, onCancel }: { progress: ProgressState; onCancel?: () => void }) {
  if (progress.state === 'idle') return null;
  const box = 'flex w-full flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-3 font-sans text-base text-ink sm:text-sm';
  if (progress.state === 'running') {
    return (
      <div data-widget="progress" data-state="running" role="status" aria-live="polite" className={cx(box, 'border-line bg-panel')}>
        <span>
          <span className="font-semibold">{progress.words}</span>
          {progress.secondsLeft !== undefined ? <span> · about {Math.max(1, Math.round(progress.secondsLeft))} seconds left</span> : null}
          <span className="text-muted"> · You can keep working.</span>
        </span>
        {onCancel ? <Button onClick={onCancel}>Cancel</Button> : null}
      </div>
    );
  }
  if (progress.state === 'done') {
    return <div data-widget="progress" data-state="done" role="status" className={cx(box, 'border-good bg-good-tint')}><span><span className="font-semibold">Finished. </span>{progress.produced}</span></div>;
  }
  if (progress.state === 'cancelled') {
    return <div data-widget="progress" data-state="cancelled" role="status" className={cx(box, 'border-line bg-neutral-tint')}><span><span className="font-semibold">Cancelled. </span>Nothing was changed.</span></div>;
  }
  return <div data-widget="progress" data-state="failed" role="alert" className={cx(box, 'border-problem bg-problem-tint')}><span><span className="font-semibold">It did not finish. </span>{progress.why} Nothing was changed.</span></div>;
}

export interface TrackedCall<T> {
  /** What is happening, in words: "Reading your document". */
  words: string;
  /** Roughly how long it takes, when known. */
  aboutSeconds?: number;
  /** The call itself. It is given a signal that fires on Cancel. */
  call: (signal: AbortSignal) => Promise<T>;
  /** What it produced, in words, from the result. */
  produced: (result: T) => string;
  /** What went wrong, in plain words. Without it the error's own message is used. */
  whyFailed?: (error: unknown) => string;
}

/**
 * Runs one call and reports each state. The result is handed back only when the call finished; a failed or
 * cancelled call hands back nothing, so nothing is half-applied.
 */
export async function runTracked<T>(tracked: TrackedCall<T>, report: (state: ProgressState) => void, signal?: AbortSignal): Promise<{ ok: true; result: T } | { ok: false }> {
  const own = new AbortController();
  signal?.addEventListener('abort', () => own.abort());
  report({ state: 'running', words: tracked.words, secondsLeft: tracked.aboutSeconds });
  try {
    const result = await tracked.call(own.signal);
    if (own.signal.aborted) { report({ state: 'cancelled' }); return { ok: false }; }
    report({ state: 'done', produced: tracked.produced(result) });
    return { ok: true, result };
  } catch (error) {
    if (own.signal.aborted) { report({ state: 'cancelled' }); return { ok: false }; }
    const why = tracked.whyFailed ? tracked.whyFailed(error) : error instanceof Error && error.message ? error.message : 'The reason was not given.';
    report({ state: 'failed', why });
    return { ok: false };
  }
}

/** The same, as a hook: the current state for the Progress widget, a way to start, and a way to cancel. */
export function useTracked() {
  const [progress, setProgress] = useState<ProgressState>({ state: 'idle' });
  const stop = useRef<AbortController | null>(null);
  const run = useCallback(<T,>(tracked: TrackedCall<T>) => {
    stop.current = new AbortController();
    return runTracked(tracked, setProgress, stop.current.signal);
  }, []);
  const cancel = useCallback(() => stop.current?.abort(), []);
  return { progress, run, cancel };
}
