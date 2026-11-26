'use client';

import Link from 'next/link';
import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { GymApiError, get } from './api';

export type Gym = {
  ws: string;
  me: { id: string; name: string; profile: string; binding_approver: boolean };
  say: (message: string) => void;
  refreshTodo: () => void;
};

export const GymContext = createContext<Gym | null>(null);
export const useGym = () => useContext(GymContext) as Gym;

export function useData<T = any>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<GymApiError | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => {
    if (!path) return;
    let live = true;
    get<T>(path)
      .then((d) => live && (setData(d), setError(null)))
      .catch((e) => live && setError(e));
    return () => {
      live = false;
    };
  }, [path, tick]);
  return { data, error, reload };
}

export function Failure({ error }: { error: GymApiError | null }) {
  if (!error) return null;
  return (
    <p className="error" role="alert">
      {error.error?.message ?? error.message}
      {error.error?.code ? <small> · {error.error.code}</small> : null}
    </p>
  );
}

export function Loading({
  data,
  error,
  children,
}: {
  data: unknown;
  error: GymApiError | null;
  children: () => React.ReactNode;
}) {
  if (error) return <Failure error={error} />;
  if (data === null) return <p className="wait">Loading…</p>;
  return <>{children()}</>;
}

const TONE: Record<string, string> = {
  ready: 'good',
  qualified: 'good',
  active: 'good',
  approved: 'good',
  released: 'good',
  pass: 'good',
  blocked: 'bad',
  failed: 'bad',
  revoked: 'bad',
  rejected: 'bad',
  declined: 'bad',
  fail: 'bad',
  requested: 'draft',
  deprecated: 'draft',
  registered: 'progress',
  received: 'progress',
  planned: 'progress',
  sent: 'progress',
  queued: 'progress',
  superseded: 'draft',
  removed: 'draft',
};

export function Badge({ state, label }: { state?: string | null; label?: string }) {
  const s = (state ?? '').toLowerCase();
  return (
    <span className="badge" data-s={TONE[s] ?? 'progress'}>
      {label ?? (s ? s[0].toUpperCase() + s.slice(1).replace(/_/g, ' ') : '—')}
    </span>
  );
}

export function Env({ ok, label, title }: { ok: boolean; label: string; title?: string }) {
  return (
    <span className={`env ${ok ? 'okc' : 'noc'}`} title={title}>
      <span className={`dot ${ok ? 'ok' : 'no'}`} aria-hidden="true" />
      {label}
    </span>
  );
}

export function Tabs({
  items,
  current,
}: {
  items: { href: string; label: string; key: string; badge?: number }[];
  current: string;
}) {
  return (
    <nav className="tabs" aria-label="Sections">
      {items.map((t) => (
        <Link key={t.key} href={t.href} aria-current={t.key === current ? 'page' : undefined}>
          {t.label}
          {t.badge ? (
            <span className="badge" data-s="draft" style={{ marginInlineStart: 6 }}>
              {t.badge}
            </span>
          ) : null}
        </Link>
      ))}
    </nav>
  );
}

export function Hash({ value }: { value?: string | null }) {
  if (!value) return <span>—</span>;
  return <code title={value}>{value.replace('sha256:', '').slice(0, 12)}</code>;
}

export function Search({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
}) {
  return (
    <form className="search" role="search" onSubmit={(e) => e.preventDefault()}>
      <input
        aria-label={placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </form>
  );
}

// B (owner, 26 Nov 2026): list search and pages kept in the URL (?q=…&page=…&state=…), so a reload or a shared link
// shows the same page. Read after mount (no hydration mismatch); written back with history.replaceState. Changing the
// search or a filter goes back to page 1.
export function useListQuery(filters: string[] = []) {
  const keys = ['q', 'page', ...filters];
  const [state, setState] = useState<Record<string, string>>({});
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    const s: Record<string, string> = {};
    for (const k of keys) {
      const v = p.get(k);
      if (v) s[k] = v;
    }
    setState(s);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const set = (k: string, v: string) =>
    setState((prev) => {
      const next: Record<string, string> = { ...prev, [k]: v };
      if (!v) delete next[k];
      if (k !== 'page') delete next.page;
      const p = new URLSearchParams(window.location.search);
      for (const key of keys) {
        if (next[key]) p.set(key, next[key]);
        else p.delete(key);
      }
      const qs = p.toString();
      window.history.replaceState(window.history.state, '', window.location.pathname + (qs ? `?${qs}` : ''));
      return next;
    });
  const page = Math.max(1, Number(state.page || 1) || 1);
  const params = new URLSearchParams({
    page: String(page),
    ...(state.q ? { q: state.q } : {}),
    ...Object.fromEntries(filters.filter((k) => state[k]).map((k) => [k, state[k]])),
  }).toString();
  return {
    q: state.q ?? '',
    page,
    get: (k: string) => state[k] ?? '',
    set,
    setPage: (n: number) => set('page', n > 1 ? String(n) : ''),
    params,
  };
}

export function Pager({
  page,
  onPage,
}: {
  page?: { number: number; pages: number; total: number; per_page: number } | null;
  onPage: (n: number) => void;
}) {
  if (!page) return null;
  return (
    <div className="row pager" role="navigation" aria-label="Pages">
      <button disabled={page.number <= 1} onClick={() => onPage(page.number - 1)}>
        ← Prev
      </button>
      <small>
        Page {page.number} of {page.pages} · {page.total} {page.total === 1 ? 'item' : 'items'} ({page.per_page} per
        page)
      </small>
      <button disabled={page.number >= page.pages} onClick={() => onPage(page.number + 1)}>
        Next →
      </button>
    </div>
  );
}
