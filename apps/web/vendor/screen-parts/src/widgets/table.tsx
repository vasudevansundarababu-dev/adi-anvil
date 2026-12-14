'use client';

import { useMemo, useState, type ReactNode } from 'react';
import { Button, controlBox, cx, focusRing, linkLook, panel, smallLabel } from '../ui';
import { Message } from './message';
import { countText, filterRows, nextSort, pageCount, pageRows, PAGE_SIZES, searchRows, sortRows, type Column, type Filter, type PageSize, type Row, type Sort } from './table-logic';

export interface RowAction {
  label: string;
  onAction: (row: Row) => void;
}

export interface TableProps {
  /** What the list holds, in a word or two: "Steps". Used for the heading and the search label. */
  title: string;
  columns: Column[];
  rows: Row[];
  /** How a value is drawn when it is more than text, such as a status pill. The value itself is still what is searched and sorted. */
  draw?: (row: Row, column: Column) => ReactNode | undefined;
  filters?: Filter[];
  /** The one main action, top right. */
  mainAction?: { label: string; onAction: () => void };
  rowActions?: RowAction[];
  defaultSort?: Sort;
  state?: 'ready' | 'loading' | 'error';
  /** What went wrong and what to do, when the state is "error". */
  errorText?: string;
  /** Says what goes here, when there are no rows at all. */
  emptyText: string;
  /** A note under the table. */
  note?: string;
  /** The title is said by the field's own label just above; it is kept for screen readers only. */
  titleHidden?: boolean;
}

/**
 * 5.2 Table. For a list of like things. Search on the left, filters beside it, one main action top right, sortable
 * columns, row actions in the last column, a count, and paging with a choice of 10, 25 or 50 rows (starts at 10).
 * On a phone each row becomes a card showing the same columns as label and value, with the row's actions at its foot.
 */
export function Table(p: TableProps) {
  const [typed, setTyped] = useState('');
  const [picked, setPicked] = useState<Record<string, string>>({});
  const [sort, setSort] = useState<Sort | null>(p.defaultSort ?? null);
  const [size, setSize] = useState<PageSize>(10);
  const [page, setPage] = useState(1);

  const found = useMemo(() => sortRows(filterRows(searchRows(p.rows, p.columns, typed), picked), sort), [p.rows, p.columns, typed, picked, sort]);
  const pages = pageCount(found.length, size);
  const at = Math.min(page, pages);
  const shown = pageRows(found, at, size);
  const narrowed = typed.trim() !== '' || Object.values(picked).some((v) => v !== '');
  const clear = () => { setTyped(''); setPicked({}); setPage(1); };
  const state = p.state ?? 'ready';
  const searchId = `search-${p.title.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
  const cell = (row: Row, c: Column) => p.draw?.(row, c) ?? String(row.values[c.id] ?? '');

  return (
    <section data-widget="table" data-state={state} className={cx(panel, 'flex w-full min-w-0 flex-col gap-3 p-4')}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className={p.titleHidden ? 'sr-only' : 'font-display text-lg font-semibold text-ink'}>{p.title}</h2>
        {p.mainAction ? <Button look="main" data-action="main" onClick={p.mainAction.onAction}>{p.mainAction.label}</Button> : null}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label htmlFor={searchId} className="flex min-w-0 flex-1 flex-col gap-1 font-sans text-sm font-semibold text-ink sm:max-w-sm">
          Search {p.title.toLowerCase()}
          <input id={searchId} type="search" data-table-search className={cx(controlBox, 'w-full font-normal')} value={typed} onChange={(e) => { setTyped(e.target.value); setPage(1); }} />
        </label>
        {(p.filters ?? []).map((f) => (
          <label key={f.columnId} className="flex flex-col gap-1 font-sans text-sm font-semibold text-ink">
            {f.label}
            <select data-table-filter={f.columnId} className={cx(controlBox, 'font-normal')} value={picked[f.columnId] ?? ''} onChange={(e) => { setPicked({ ...picked, [f.columnId]: e.target.value }); setPage(1); }}>
              <option value="">All</option>
              {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          </label>
        ))}
        {narrowed ? <Button data-action="clear" onClick={clear}>Clear</Button> : null}
      </div>

      {state === 'loading' ? (
        <p role="status" data-table-loading className="rounded-lg bg-neutral-tint px-4 py-6 font-sans text-base text-ink sm:text-sm">Loading {p.title.toLowerCase()}…</p>
      ) : state === 'error' ? (
        <Message kind="error" title={`${p.title} could not be loaded`}>{p.errorText ?? 'Check the connection and open the page again.'}</Message>
      ) : p.rows.length === 0 ? (
        <div data-table-empty className="flex flex-wrap items-center gap-3 rounded-lg bg-neutral-tint px-4 py-6 font-sans text-base text-ink sm:text-sm">
          <span>{p.emptyText}</span>
          {p.mainAction ? <Button onClick={p.mainAction.onAction}>{p.mainAction.label}</Button> : null}
        </div>
      ) : found.length === 0 ? (
        <p data-table-no-matches className="rounded-lg bg-neutral-tint px-4 py-6 font-sans text-base text-ink sm:text-sm">
          {typed.trim() ? `No matches for '${typed.trim()}'. ` : 'No matches for these filters. '}
          <button type="button" className={linkLook} onClick={clear}>Clear search.</button>
        </p>
      ) : (
        <>
          <div data-desktop-form="table" className="hidden w-full overflow-x-auto rounded-lg border border-line sm:block">
            <table className="w-full border-collapse font-sans text-sm text-ink">
              <thead>
                <tr>
                  {p.columns.map((c) => (
                    <th key={c.id} scope="col" aria-sort={sort?.columnId === c.id ? sort.direction : undefined} className={cx('border-b border-line px-3 py-2', smallLabel, c.number ? 'text-right' : 'text-left')}>
                      {c.sortable ? (
                        <button type="button" data-sort={c.id} className={cx('inline-flex items-center gap-1 uppercase', smallLabel, focusRing)} onClick={() => { setSort(nextSort(sort, c.id)); setPage(1); }}>
                          {c.label}
                          <span aria-hidden="true">{sort?.columnId === c.id ? (sort.direction === 'ascending' ? '▲' : '▼') : '↕'}</span>
                        </button>
                      ) : c.label}
                    </th>
                  ))}
                  {p.rowActions?.length ? <th scope="col" className={cx('border-b border-line px-3 py-2 text-left', smallLabel)}>Actions</th> : null}
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.id} data-row={r.id} className="border-b border-line last:border-b-0">
                    {p.columns.map((c, i) => i === 0
                      ? <th key={c.id} scope="row" className="px-3 py-2 text-left align-top font-semibold">{cell(r, c)}</th>
                      : <td key={c.id} className={cx('px-3 py-2 align-top', c.number && 'text-right font-mono tabular-nums')}>{cell(r, c)}</td>)}
                    {p.rowActions?.length ? (
                      <td className="px-3 py-2 align-top">
                        <span className="flex flex-wrap gap-3">{p.rowActions.map((a) => <button key={a.label} type="button" data-row-action={a.label} className={linkLook} onClick={() => a.onAction(r)}>{a.label}</button>)}</span>
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ul data-phone-form="cards" className="m-0 flex list-none flex-col gap-3 p-0 sm:hidden">
            {shown.map((r) => (
              <li key={r.id} data-card={r.id} className="flex flex-col gap-2 rounded-lg border border-line bg-panel p-3 font-sans text-base text-ink">
                <dl className="m-0 flex flex-col gap-2">
                  {p.columns.map((c, i) => (
                    <div key={c.id} className="flex items-start justify-between gap-3">
                      <dt className={smallLabel}>{c.label}</dt>
                      <dd className={cx('m-0 min-w-0 text-right break-words', i === 0 && 'font-semibold')}>{cell(r, c)}</dd>
                    </div>
                  ))}
                </dl>
                {p.rowActions?.length ? (
                  <div data-card-actions className="flex flex-wrap gap-4 border-t border-line pt-2">
                    {p.rowActions.map((a) => <button key={a.label} type="button" data-row-action={a.label} className={cx(linkLook, 'min-h-11')} onClick={() => a.onAction(r)}>{a.label}</button>)}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center justify-between gap-3 font-sans text-sm text-muted">
            <span data-table-count>{countText(found.length, at, size)}</span>
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex items-center gap-2">
                Rows per page
                <select data-table-size className={cx(controlBox, 'py-1')} value={size} onChange={(e) => { setSize(Number(e.target.value) as PageSize); setPage(1); }}>
                  {PAGE_SIZES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </label>
              <Button data-action="previous" disabled={at <= 1} onClick={() => setPage(at - 1)}>Previous</Button>
              <span>Page {at} of {pages}</span>
              <Button data-action="next" disabled={at >= pages} onClick={() => setPage(at + 1)}>Next</Button>
            </div>
          </div>
        </>
      )}
      {p.note ? <p className="font-sans text-sm text-muted">{p.note}</p> : null}
    </section>
  );
}
