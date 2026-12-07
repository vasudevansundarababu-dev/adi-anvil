'use client';
// Page help (owner, 26 Nov 2026: "Every page has help"). A collapsed "Help" box on every /gym screen, showing that
// screen's part of the RL Gym help pack (services/backend/src/anvil/rlgym_help_pack.py), read once from
// GET /workspaces/{ws}/help. Text only: no model is called. If the pack can't be read, the box says so quietly.
import { Fragment, useEffect, useState } from 'react';
import { get, wsBase } from './api';
import { useGym } from './ui';

type Term = { term: string; what: string; why: string; next: string; example?: string };
type Page = { title: string; does: string; terms: Term[] };
type Pack = { version: string; pages: Record<string, Page> };

// One read per workspace per page load, shared by every box.
const packs = new Map<string, Promise<Pack>>();
function loadPack(ws: string) {
  let p = packs.get(ws);
  if (!p) {
    p = get<Pack>(`${wsBase(ws)}/help`);
    p.catch(() => packs.delete(ws));
    packs.set(ws, p);
  }
  return p;
}

export function PageHelp({ page }: { page: string }) {
  const { ws } = useGym();
  const [pack, setPack] = useState<Pack | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    loadPack(ws)
      .then((p) => live && setPack(p))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [ws]);
  const h = pack?.pages[page];
  return (
    <details className="help" data-page={page}>
      <summary>Help{h ? ` · ${h.title}` : ''}</summary>
      {failed && <p>Help could not be loaded. Reload the page to try again.</p>}
      {!failed && !pack && <p>Loading help…</p>}
      {pack && !h && <p>No help is written for this page yet.</p>}
      {h && (
        <>
          <p>{h.does}</p>
          <dl>
            {h.terms.map((t) => (
              <Fragment key={t.term}>
                <dt>{t.term}</dt>
                <dd>
                  <p>{t.what}</p>
                  <p>
                    <strong>Why it matters.</strong> {t.why}
                  </p>
                  <p>
                    <strong>What to do.</strong> {t.next}
                  </p>
                  {t.example && (
                    <p>
                      <strong>Example.</strong> {t.example}
                    </p>
                  )}
                </dd>
              </Fragment>
            ))}
          </dl>
        </>
      )}
    </details>
  );
}
