'use client';

import { useState, type ReactNode } from 'react';
import { SkillsIcon } from '../skills/skills-icon';
import { cx, focusRing, linkLook } from '../ui';

/** The family's name. The frame holds this and nothing of any one product. */
export const FAMILY = 'ADI Labs Forge';

export interface MenuItem {
  label: string;
  href: string;
  /** The page the person is on. */
  current?: boolean;
}
export interface Notification {
  id: string;
  text: string;
  /** Where it links: what it is about. */
  href: string;
  /** When it happened, as an ISO moment, used to put the newest first. */
  at?: string;
  /** When it happened, as the person reads it. */
  when?: string;
  detail?: string;
}
export interface PageHead {
  /** A back link where there is a parent page. */
  back?: { label: string; href: string };
  title: string;
  /** The page's status pill. */
  pill?: ReactNode;
  /** One line under the title. */
  help?: string;
  /** The page's main actions, on the right. */
  actions?: ReactNode;
}

export interface PageFrameProps {
  /** The product supplies its own name and home. */
  product: { name: string; homeHref: string };
  /** Who and where: the workspace, the person's name and their role. */
  who: { workspace: string; person: string; role: string };
  /** The product's main areas: the same items in the same order on every page. */
  menu: MenuItem[];
  notifications: Notification[];
  notificationsUnavailable?: boolean;
  /** Product controls such as the theme switch. */
  barActions?: ReactNode;
  /** Given in Studio, the RL Gym and Authoring: where the Skills icon leads. Left out in the SME app. */
  skills?: { href: string; onOpen?: () => void; current?: boolean };
  signOut: { href?: string; onSignOut?: () => void };
  /** The family's mark, drawn by the product from its own brand files. Without it the family's name is shown in words. */
  mark?: ReactNode;
  /** Omit when the routed content already supplies its own page heading. */
  head?: PageHead;
  children: ReactNode;
}

/** Newest first. */
export const newestFirst = (list: Notification[]) => [...list].sort((a, b) => (b.at ?? '').localeCompare(a.at ?? ''));

const barButton = cx('inline-flex min-h-11 min-w-11 items-center justify-center gap-1 rounded-lg border border-bar-line px-2 font-sans text-sm text-on-bar', focusRing);
const Bell = () => (
  <svg aria-hidden="true" viewBox="0 0 24 24" className="size-5 fill-none stroke-current stroke-2"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8" strokeLinecap="round" strokeLinejoin="round" /><path d="M10 20a2 2 0 0 0 4 0" strokeLinecap="round" /></svg>
);
const MenuMark = () => (
  <svg aria-hidden="true" viewBox="0 0 24 24" className="size-5 fill-none stroke-current stroke-2"><path d="M4 7h16M4 12h16M4 17h16" strokeLinecap="round" /></svg>
);

/**
 * The page frame (guidelines 8a): the same on every page of every product. Branding top left; who and where under
 * it; the top menu in the centre; notifications, then Skills where the product has it, then Sign out far right; the
 * page head below the bar; then one centred column of the same width on every page.
 * On a phone the menu folds into one menu button; notifications and sign out stay one tap away.
 */
export function PageFrame(p: PageFrameProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [bellOpen, setBellOpen] = useState(false);
  const list = newestFirst(p.notifications);
  const menuLink = (m: MenuItem, phone: boolean) => (
    <a key={m.href} href={m.href} aria-current={m.current ? 'page' : undefined} className={cx('inline-flex items-center rounded-lg border px-3 font-sans text-sm text-on-bar', phone ? 'min-h-11' : 'min-h-9', m.current ? 'border-on-bar-muted bg-bar-current font-semibold' : 'border-bar-line', focusRing)}>{m.label}</a>
  );
  return (
    <div data-frame data-product={p.product.name} className="flex min-h-screen w-full flex-col bg-page font-sans text-ink">
      <header className="relative bg-bar text-on-bar">
        <div className="mx-auto flex w-full max-w-6xl flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3 sm:px-6">
          <div data-frame-part="branding" className="flex min-w-0 flex-col">
            <a href={p.product.homeHref} className={cx('inline-flex items-center gap-2 font-display text-sm font-semibold uppercase tracking-wide text-on-bar', focusRing)}>
              {p.mark}
              <span>{FAMILY}</span>
              <span aria-hidden="true" className="text-on-bar-muted">|</span>
              <span data-product-name className="text-on-bar-muted">{p.product.name}</span>
            </a>
            <span data-frame-part="who-and-where" className="truncate font-sans text-xs text-on-bar-muted">
              <span className="hidden sm:inline">Workspace {p.who.workspace} · </span>{p.who.person}<span className="hidden sm:inline"> · {p.who.role}</span>
            </span>
          </div>
          <nav data-frame-part="top-menu" aria-label={`${p.product.name} main areas`} className="hidden flex-wrap items-center gap-1.5 md:flex">
            {p.menu.map((m) => menuLink(m, false))}
          </nav>
          <div className="flex items-center gap-2">
            <button type="button" data-frame-part="notifications" aria-expanded={bellOpen} aria-controls="frame-notifications" aria-label={p.notificationsUnavailable ? 'Notifications could not be loaded' : list.length === 1 ? 'Notifications, 1 new' : `Notifications, ${list.length} new`} className={barButton} onClick={() => { setBellOpen((o) => !o); setMenuOpen(false); }}>
              <Bell />
              <span data-notification-count className="font-mono text-xs tabular-nums">{list.length}</span>
            </button>
            {p.skills ? (
              <a data-frame-part="skills" href={p.skills.href} aria-label="Skills" aria-current={p.skills.current ? 'page' : undefined} className={cx(barButton, p.skills.current && 'bg-bar-current')} onClick={p.skills.onOpen}>
                <SkillsIcon />
              </a>
            ) : null}
            <button type="button" data-frame-part="menu-button" data-phone-form="menu-folds-into-one-button" aria-expanded={menuOpen} aria-controls="frame-phone-menu" aria-label="Menu" className={cx(barButton, 'md:hidden')} onClick={() => { setMenuOpen((o) => !o); setBellOpen(false); }}>
              <MenuMark />
            </button>
            {p.barActions}
            {p.signOut.href
              ? <a data-frame-part="sign-out" href={p.signOut.href} className={cx(barButton, 'border-transparent')} onClick={p.signOut.onSignOut}>Sign out</a>
              : <button type="button" data-frame-part="sign-out" className={cx(barButton, 'border-transparent')} onClick={p.signOut.onSignOut}>Sign out</button>}
          </div>
        </div>
        {menuOpen ? (
          <nav id="frame-phone-menu" aria-label={`${p.product.name} main areas`} className="mx-auto flex w-full max-w-6xl flex-col gap-1.5 px-4 pb-3 md:hidden">
            {p.menu.map((m) => menuLink(m, true))}
            <span className="font-sans text-xs text-on-bar-muted">Workspace {p.who.workspace} · {p.who.role}</span>
          </nav>
        ) : null}
        <div aria-hidden="true" className="h-1 w-full bg-bar-rule" />
        {bellOpen ? (
          <section id="frame-notifications" aria-label="Notifications" className="absolute inset-x-2 top-full z-40 mt-1 flex flex-col gap-1 rounded-xl border border-line bg-panel p-3 text-ink shadow-panel sm:inset-x-auto sm:right-6 sm:w-96">
            <h2 className="font-display text-base font-semibold">Notifications</h2>
            {p.notificationsUnavailable ? <p className="font-sans text-sm text-muted">Notifications could not be loaded. Reload the page to try again.</p> : list.length === 0 ? <p className="font-sans text-sm text-muted">Nothing new.</p> : (
              <ul className="m-0 flex list-none flex-col p-0">
                {list.map((n) => (
                  <li key={n.id} className="border-b border-line py-2 last:border-b-0">
                    <a href={n.href} className={cx(linkLook, 'block text-base sm:text-sm')}>{n.text}</a>
                    {n.detail ? <span className="block font-sans text-xs text-muted">{n.detail}</span> : null}
                    {n.when ? <span className="font-sans text-xs text-muted">{n.when}</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </section>
        ) : null}
      </header>
      <main className="mx-auto flex w-full max-w-6xl min-w-0 flex-1 flex-col gap-4 px-4 py-6 sm:px-6">
        {p.head ? <div data-frame-part="page-head" className="flex flex-col gap-2">
          {p.head.back ? <div><a href={p.head.back.href} className={linkLook}><span aria-hidden="true">← </span>{p.head.back.label}</a></div> : null}
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex min-w-0 flex-col gap-1">
              <div className="flex flex-wrap items-center gap-3">
                <h1 className="font-display text-2xl font-semibold text-ink">{p.head.title}</h1>
                {p.head.pill}
              </div>
              {p.head.help ? <p className="font-sans text-sm text-muted">{p.head.help}</p> : null}
            </div>
            {p.head.actions ? <div className="flex flex-wrap items-center gap-3">{p.head.actions}</div> : null}
          </div>
        </div> : null}
        <div data-frame-part="content" className="flex min-w-0 flex-col gap-4">{p.children}</div>
      </main>
    </div>
  );
}
