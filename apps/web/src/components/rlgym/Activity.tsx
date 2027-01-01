'use client';

// D-079 (owner, 26 Nov 2026): every RL Gym action shows that it is working, then confirms with a link to what it
// started or shows the server's own message. One bar for every write (api.ts reports each one), and the button that
// started it is disabled while it runs, so a slow action (a re-score with a live judge) can't be clicked twice.
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { type Activity, followAction, get, onActivity, wsBase } from './api';
import { useGym } from './ui';

const VERBS: [RegExp, string][] = [
  [/\/runs\/([^/]+)\/rescore$/, 'Re-score $1'],
  [/\/runs\/([^/]+)\/cancel$/, 'Cancel $1'],
  [/\/runs\/([^/]+)\/report\/pdf$/, 'Report PDF for $1'],
  [/\/runs$/, 'Start run'],
  [/\/evaluators\/([^/]+)\/versions$/, 'New evaluator version ($1)'],
  [/\/evaluators\/([^/]+)\/test$/, 'Known-case tests ($1)'],
  [/\/live\/approvals\/([^/]+)\/revoke$/, 'Revoke approval $1'],
  [/\/live\/approvals$/, 'Live approval'],
  [/\/keys\/([^/]+)\/test$/, 'Key test'],
  [/\/keys\/([^/]+)\/rotate$/, 'Rotate key'],
  [/\/keys$/, 'Add key'],
  [/\/systems\/([^/]+)\/versions$/, 'New model version ($1)'],
  [/\/systems$/, 'New model'],
  [/\/model-sets$/, 'New model set'],
  [/\/packages$/, 'Export package'],
  [/\/comparisons$/, 'Comparison'],
  [/\/inbox-items$/, 'Send to inbox'],
  [/\/verification[^/]*$/, 'Verification'],
  [/\/data-sets\/find$/, 'Find in the bank'],
  [/\/data-sets$/, 'Save data set'],
  [/\/data-requests\/check$/, 'Check request'],
  [/\/data-studio\/requests\/[^/]+\/make$/, 'Send data request'],
  [/\/zen-grading\/intake$/, 'Read library and compile'],
  [/\/zen-grading\/take-export$/, 'Take library, Setup brief and data requests from the export'],
  [/\/zen-grading\/finding$/, 'Choose finding values from the Setup brief'],
  [/\/zen-grading\/send-back$/, 'Send back to Setup'],
  [/\/judged-points\/sme-review$/, 'Send judge disagreements to the SME'],
  [/\/zen-grading\/plan$/, 'Save eval plan'],
  [/\/zen-grading\/plan-from-export$/, 'Add step associations from the export'],
  [/\/zen-grading\/associate$/, 'Associate rule with step'],
  [/\/zen-grading\/disassociate$/, 'Disassociate rule from step'],
  [/\/zen-grading\/move$/, 'Move rule to another step'],
  [/\/zen-grading\/approve-plan$/, 'Approve eval plan'],
  [/\/zen-grading\/fact-map$/, 'Save fact map'],
  [/\/zen-grading\/checks$/, 'Solvability and deciding rule coverage'],
  [/\/zen-grading\/describe-scenario$/, 'Convert scenario to facts'],
  [/\/zen-grading\/send-data-request$/, 'Send data request'],
  [/\/zen-grading\/grade$/, 'Grade a case'],
];

export function labelFor(path: string) {
  const p = decodeURIComponent(path.split('?')[0]);
  for (const [re, label] of VERBS) {
    const m = p.match(re);
    if (m) return label.replace('$1', m[1] ?? '');
  }
  const tail = p.split('/').filter(Boolean).slice(-2).join(' ');
  return tail.replace(/[-_]/g, ' ');
}

// Where the result lives, when the answer names it.
export function linkFor(path: string, data: any): { href: string; label: string } | null {
  const p = decodeURIComponent(path.split('?')[0]);
  const run = p.match(/\/runs\/(run-[^/]+)\/(rescore|cancel)$/);
  if (run) return { href: `/gym/runs/${run[1]}/report`, label: `Open ${run[1]}` };
  if (typeof data?.id === 'string' && data.id.startsWith('run-'))
    return { href: `/gym/runs/${data.id}`, label: `Open ${data.id}` };
  const ev = p.match(/\/evaluators\/([^/]+)\/versions$/);
  if (ev && data?.version != null)
    return {
      href: `/gym/admin/evaluators/${encodeURIComponent(data.id ?? ev[1])}/${data.version}`,
      label: `Open v${data.version}`,
    };
  return null;
}

type Shown = Activity & { label: string; started: number; ended?: number };

export function ActivityBar() {
  const { ws } = useGym();
  const [items, setItems] = useState<Shown[]>([]);
  const [, tick] = useState(0);
  const lastClick = useRef<{ el: HTMLButtonElement; at: number } | null>(null);
  const held = useRef(new Map<number | string, { el: HTMLButtonElement; was: boolean }>());

  useEffect(() => {
    // The button that started an action is the last one clicked (a window.confirm in between is fine).
    const onClick = (e: MouseEvent) => {
      const el = (e.target as HTMLElement | null)?.closest?.('button');
      if (el) lastClick.current = { el: el as HTMLButtonElement, at: Date.now() };
    };
    document.addEventListener('click', onClick, true);
    const off = onActivity((a) => {
      if (a.phase === 'busy') {
        const c = lastClick.current;
        if (c && Date.now() - c.at < 120_000 && c.el.isConnected) {
          held.current.set(a.id, { el: c.el, was: c.el.disabled });
          c.el.disabled = true;
          c.el.setAttribute('aria-busy', 'true');
          lastClick.current = null;
        }
        // A background action reports busy again when it moves from queued to running: update it in place.
        setItems((xs) =>
          xs.some((x) => x.id === a.id)
            ? xs.map((x) => (x.id === a.id ? { ...x, ...a, label: a.label ?? x.label } : x))
            : [...xs, { ...a, label: a.label ?? labelFor(a.path), started: Date.now() }],
        );
        return;
      }
      const h = held.current.get(a.id);
      if (h) {
        h.el.disabled = h.was;
        h.el.removeAttribute('aria-busy');
        held.current.delete(a.id);
      }
      setItems((xs) =>
        xs.map((x) =>
          x.id === a.id ? { ...x, ...a, label: a.label ?? x.label, ended: Date.now() } : x,
        ),
      );
      if (a.phase === 'done')
        setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== a.id)), 15_000);
    });
    const t = setInterval(() => tick((n) => n + 1), 1000);
    // D-082: after a reload, actions still queued or running in this workspace are shown and followed again.
    if (ws)
      get<{ items: any[] }>(`${wsBase(ws)}/actions`)
        .then((d) =>
          (d?.items ?? [])
            .filter((j) => j.state === 'queued' || j.state === 'running')
            .forEach((j) => followAction(ws, j).catch(() => undefined)),
        )
        .catch(() => undefined);
    return () => {
      document.removeEventListener('click', onClick, true);
      off();
      clearInterval(t);
    };
  }, [ws]);

  if (!items.length) return null;
  return (
    <div className="activity" aria-live="polite">
      {items.map((x) => {
        const secs = Math.round(((x.ended ?? Date.now()) - x.started) / 1000);
        const link =
          x.phase !== 'done'
            ? null
            : x.href
              ? { href: x.href, label: 'Open the result' }
              : linkFor(x.path, x.data);
        return (
          <p key={x.id} data-phase={x.phase} role={x.phase === 'error' ? 'alert' : 'status'}>
            {x.phase === 'busy' && (
              <>
                <span className="spinner" aria-hidden="true" /> {x.label}:{' '}
                {x.state === 'queued' ? 'queued' : 'working'}… {secs}s
                {secs >= 10 && (
                  <small>
                    {' '}
                    · a live judge or model can take a few minutes; keep this page open
                  </small>
                )}
              </>
            )}
            {x.phase === 'done' && (
              <>
                ✓ {x.label}: done ({secs}s)
                {link && (
                  <>
                    {' '}
                    · <Link href={link.href}>{link.label}</Link>
                  </>
                )}
              </>
            )}
            {x.phase === 'error' && (
              <>
                {x.label}: {x.error?.message}
                {x.error?.code && <small> · {x.error.code}</small>}
              </>
            )}
            {x.phase !== 'busy' && (
              <button
                className="link"
                aria-label="Dismiss"
                onClick={() => setItems((xs) => xs.filter((y) => y.id !== x.id))}
              >
                ×
              </button>
            )}
          </p>
        );
      })}
    </div>
  );
}
