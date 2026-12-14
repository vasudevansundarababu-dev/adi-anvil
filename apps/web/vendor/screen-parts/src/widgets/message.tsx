import type { ReactNode } from 'react';
import { cx, linkLook } from '../ui';

/** 5.16 Message. Three kinds: error, warning, information. */
export const MESSAGE_KINDS = ['error', 'warning', 'information'] as const;
export type MessageKind = (typeof MESSAGE_KINDS)[number];

const LOOK: Record<MessageKind, { box: string; word: string }> = {
  error: { box: 'border-problem bg-problem-tint', word: 'Error' },
  warning: { box: 'border-attention bg-attention-tint', word: 'Warning' },
  information: { box: 'border-line bg-neutral-tint', word: 'Note' },
};

/**
 * Whether a message is plain enough to show. Never a code on its own, and never "Something went wrong".
 * Returns the reason it is not acceptable, or null.
 */
export function refuseMessageText(text: string): string | null {
  const t = text.trim();
  if (!t) return 'A message must say something.';
  if (/^something went wrong\.?$/i.test(t)) return 'A message must say what went wrong, where, and what to do next.';
  if (/^[A-Z0-9_.:-]+$/.test(t) && !/\s/.test(t)) return 'A code on its own is never shown to a person.';
  return null;
}

interface MessageProps {
  kind: MessageKind;
  /** What happened, in plain words. */
  title: string;
  /** Where it is and what to do next. */
  children?: ReactNode;
}

/** A message stays on the screen until it is dealt with. It is never a pop-up that disappears, and never a colour change alone. */
export function Message({ kind, title, children }: MessageProps) {
  const why = refuseMessageText(title);
  if (why) throw new Error(why);
  return (
    <div data-widget="message" data-kind={kind} role={kind === 'error' ? 'alert' : 'status'} className={cx('flex w-full flex-col gap-1 rounded-lg border px-4 py-3 font-sans text-base text-ink sm:text-sm', LOOK[kind].box)}>
      <p className="font-semibold"><span>{LOOK[kind].word}: </span>{title}</p>
      {children ? <div>{children}</div> : null}
    </div>
  );
}

export interface FieldError {
  /** The id of the field it is about. */
  fieldId: string;
  /** Which field, as the person sees it named. */
  where: string;
  /** What is wrong and what to do. */
  text: string;
  /** The tab the field is on, when the screen has tabs. */
  tab?: string;
}

/** All errors listed together at the top of the screen, each linking to its field. The same text is shown beside the field. */
export function ErrorSummary({ errors, onGoTo }: { errors: FieldError[]; onGoTo?: (error: FieldError) => void }) {
  if (errors.length === 0) return null;
  return (
    <Message kind="error" title={errors.length === 1 ? '1 thing to fix' : `${errors.length} things to fix`}>
      <ul data-error-list className="m-0 flex list-none flex-col gap-1 p-0">
        {errors.map((e) => (
          <li key={e.fieldId}>
            <a href={`#${e.fieldId}`} className={linkLook} onClick={onGoTo ? (ev) => { ev.preventDefault(); onGoTo(e); } : undefined}>{e.where}: {e.text}</a>
          </li>
        ))}
      </ul>
    </Message>
  );
}

/** A refusal by the product says which rule refused it and who can fix it. */
export function Refusal({ what, rule, whoCanFix }: { what: string; rule: string; whoCanFix: string }) {
  return (
    <Message kind="error" title={what}>
      <p data-refusal><span className="font-semibold">Rule: </span>{rule}</p>
      <p><span className="font-semibold">Who can fix it: </span>{whoCanFix}</p>
    </Message>
  );
}
