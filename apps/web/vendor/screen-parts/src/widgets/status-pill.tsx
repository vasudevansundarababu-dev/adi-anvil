import type { ReactNode } from 'react';
import { cx } from '../ui';

/** 5.10 Status pill. Five looks only, always with words, never colour alone. */
export const STATUS_LOOKS = ['good', 'attention', 'problem', 'neutral', 'proposed'] as const;
export type StatusLook = (typeof STATUS_LOOKS)[number];

const TINT: Record<StatusLook, string> = {
  good: 'bg-good-tint',
  attention: 'bg-attention-tint',
  problem: 'bg-problem-tint',
  neutral: 'bg-neutral-tint',
  proposed: 'bg-proposed-tint',
};
const DOT: Record<StatusLook, string> = {
  good: 'bg-good',
  attention: 'bg-attention',
  problem: 'bg-problem',
  neutral: 'bg-neutral',
  proposed: 'bg-proposed',
};

export function StatusPill({ look, children }: { look: StatusLook; children: ReactNode }) {
  if (!STATUS_LOOKS.includes(look)) throw new Error(`A status pill has five looks only. "${String(look)}" is not one of them.`);
  if (children === null || children === undefined || children === '' || children === false) throw new Error('A status pill always carries words.');
  return (
    <span data-widget="status-pill" data-look={look} className={cx('inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 font-mono text-xs font-semibold text-ink', TINT[look])}>
      <span aria-hidden="true" className={cx('size-1.5 rounded-full', DOT[look])} />
      {children}
    </span>
  );
}
