import type { ButtonHTMLAttributes, ReactNode } from 'react';

/** Joins class names, leaving out anything empty. */
export const cx = (...parts: Array<string | false | null | undefined>) => parts.filter(Boolean).join(' ');

/** The same focus ring on everything that can be reached by keyboard. */
export const focusRing = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus';

/** The same box for every control that is typed into: same height, same edge, 16 px text on a phone so it does not zoom. */
export const controlBox = cx(
  'block min-h-11 rounded-md border border-control bg-field px-3 py-2 font-sans text-base text-ink sm:min-h-10 sm:text-sm',
  'placeholder:text-muted disabled:cursor-not-allowed disabled:opacity-60',
  focusRing,
);

export const panel = 'rounded-xl border border-line bg-panel shadow-panel';
export const smallLabel = 'font-sans text-xs font-semibold uppercase tracking-wide text-muted';
export const linkLook = cx('font-sans text-action underline underline-offset-2', focusRing);

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { look?: 'main' | 'plain' | 'quiet'; children: ReactNode };

/**
 * The one button. "main" is the filled button, one per page; "plain" is every other button; "quiet" has no edge.
 * At least 44 px tall on a phone.
 */
export function Button({ look = 'plain', className, type = 'button', children, ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={cx(
        'inline-flex min-h-11 items-center justify-center gap-2 rounded-lg px-4 py-2 text-base font-semibold sm:min-h-10 sm:text-sm',
        'disabled:cursor-not-allowed disabled:opacity-60',
        look === 'main' && 'bg-action font-display text-on-action',
        look === 'plain' && 'border border-control bg-panel font-sans text-ink',
        look === 'quiet' && 'font-sans text-action',
        focusRing,
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
}
