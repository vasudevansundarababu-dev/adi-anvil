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
      window.history.replaceState(
        window.history.state,
        '',
        window.location.pathname + (qs ? `?${qs}` : ''),
      );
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
  noun,
}: {
  page?: { number: number; pages: number; total: number; per_page: number } | null;
  onPage: (n: number) => void;
  // What the list holds, read after the count ("Showing 1–10 of 120 episodes"). Optional.
  noun?: string;
}) {
  if (!page) return null;
  // UI standard 3a: "Showing 1–10 of 283" with Previous / Next under the table.
  const first = page.total ? (page.number - 1) * page.per_page + 1 : 0;
  const last = Math.min(page.total, page.number * page.per_page);
  return (
    <div className="row pager" role="navigation" aria-label="Pages">
      <button disabled={page.number <= 1} onClick={() => onPage(page.number - 1)}>
        Previous
      </button>
      <small>
        Showing {first}–{last} of {page.total}
        {noun ? ` ${noun}` : ''}
      </small>
      <button disabled={page.number >= page.pages} onClick={() => onPage(page.number + 1)}>
        Next
      </button>
    </div>
  );
}

// D-120 (owner, 27 Nov 2026: "D120 -- 10"): every pager in every app shows 10 rows a page.
export const PAGE_SIZE = 10;

// A page number kept in the URL as ?<name>_page=N (page 1 leaves the URL clean). For lists the server pages.
export function useUrlPage(name: string): [number, (n: number) => void] {
  const key = `${name}_page`;
  const [page, setPageState] = useState(1);
  useEffect(() => {
    setPageState(
      Math.max(1, Number(new URLSearchParams(window.location.search).get(key) || 1) || 1),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const setPage = (n: number) => {
    const p = new URLSearchParams(window.location.search);
    if (n > 1) p.set(key, String(n));
    else p.delete(key);
    const qs = p.toString();
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname + (qs ? `?${qs}` : ''),
    );
    setPageState(n);
  };
  return [page, setPage];
}

// UI standard 3a (owner, 26 Nov 2026): every table and list is paginated (PAGE_SIZE a page, page in the URL), and a list
// that can hold more than 10 rows has a search box at the left of the toolbar. This pages and searches rows the
// screen already has (no API change). `name` keeps two lists on one page apart in the URL (?<name>_q=…&<name>_page=…).
export function useClientList<T>(
  rows: readonly T[] | null | undefined,
  {
    name,
    text,
    perPage = PAGE_SIZE,
    alwaysSearch = true,
  }: {
    name: string;
    text: (row: T) => string;
    perPage?: number;
    // D-197 (owner, 29 Nov; every list 2 Dec): the search box shows at all times, in the list's toolbar, not only once
    // the list holds more than 10 rows (UI-STANDARD 3a.2). `false` keeps the old rule for a list that can't grow.
    alwaysSearch?: boolean;
  },
) {
  const qKey = `${name}_q`;
  const pageKey = `${name}_page`;
  const [q, setQ] = useState('');
  const [page, setPageState] = useState(1);
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    setQ(p.get(qKey) ?? '');
    setPageState(Math.max(1, Number(p.get(pageKey) || 1) || 1));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const write = (nextQ: string, nextPage: number) => {
    const p = new URLSearchParams(window.location.search);
    if (nextQ) p.set(qKey, nextQ);
    else p.delete(qKey);
    if (nextPage > 1) p.set(pageKey, String(nextPage));
    else p.delete(pageKey);
    const qs = p.toString();
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname + (qs ? `?${qs}` : ''),
    );
  };
  const all = rows ?? [];
  const needle = q.trim().toLowerCase();
  const matched = needle ? all.filter((r) => text(r).toLowerCase().includes(needle)) : all;
  const pages = Math.max(1, Math.ceil(matched.length / perPage));
  const current = Math.min(page, pages);
  const visible = matched.slice((current - 1) * perPage, current * perPage);
  const setSearch = (v: string) => {
    setQ(v);
    setPageState(1);
    write(v, 1);
  };
  const setPage = (n: number) => {
    setPageState(n);
    write(q, n);
  };
  const search = (placeholder: string) =>
    alwaysSearch || all.length > 10 || q ? (
      <Search value={q} onChange={setSearch} placeholder={placeholder} />
    ) : null;
  return {
    visible,
    total: all.length,
    matched: matched.length,
    q,
    searchable: alwaysSearch || all.length > 10 || !!q,
    // The bare search box, for a toolbar that also holds filters or the primary action.
    search,
    // UI standard 3a (D-197): the list's one toolbar above its table, search at the left, then filters or an action.
    toolbar: (placeholder: string, extra?: React.ReactNode) => (
      <div className="toolbar">
        {search(placeholder)}
        {extra}
      </div>
    ),
    // D-197: a filter outside the list (a dropdown) goes back to page 1 when it changes.
    setPage,
    setSearch,
    pager: (
      <Pager
        page={{ number: current, pages, total: matched.length, per_page: perPage }}
        onPage={setPage}
      />
    ),
    empty:
      needle && matched.length === 0 ? (
        <p className="wait">
          No matches for &lsquo;{q}&rsquo;.{' '}
          <button className="link" onClick={() => setSearch('')}>
            Clear search
          </button>
        </p>
      ) : null,
  };
}

// UI standard 3a: the same pager and search for a list that lives inside a loop or a render callback (a hook can't).
// `name` must be unique on the page, e.g. `batch_${b.id}`. Children render the visible rows (a table, a list).
export function ClientRows<T>({
  rows,
  name,
  text,
  placeholder,
  perPage = PAGE_SIZE,
  wrap,
  tools,
  children,
}: {
  rows: readonly T[] | null | undefined;
  name: string;
  text: (row: T) => string;
  placeholder?: string;
  perPage?: number;
  // D-197: the class of the box the rows sit in ("table-wrap"); the toolbar is above it, the pager under it.
  wrap?: string;
  // D-197: the list's filters and primary action, in the same toolbar after the search.
  tools?: React.ReactNode;
  children: (visible: T[]) => React.ReactNode;
}) {
  const list = useClientList<T>(rows, { name, text, perPage });
  return (
    <>
      {placeholder ? (
        list.toolbar(placeholder, tools)
      ) : tools ? (
        <div className="toolbar">{tools}</div>
      ) : null}
      {wrap ? <div className={wrap}>{children(list.visible)}</div> : children(list.visible)}
      {list.empty}
      {list.pager}
    </>
  );
}

// UI standard 3a.4: a long text block shows its first part with "Show more".
export function ShowMore({ text, limit = 400 }: { text?: string | null; limit?: number }) {
  const [open, setOpen] = useState(false);
  if (!text) return null;
  if (text.length <= limit) return <>{text}</>;
  return (
    <>
      {open ? text : `${text.slice(0, limit).trimEnd()}…`}{' '}
      <button className="link" onClick={() => setOpen(!open)}>
        {open ? 'Show less' : 'Show more'}
      </button>
    </>
  );
}
