import { cx } from '../ui';

/**
 * The Skills icon for the top bar: the orange character in a simple flat form, at icon size. Its colours are the
 * theme's "skills" orange and the dark of the character's face. The full image is shown inside the Skills screen.
 */
export function SkillsIcon({ className }: { className?: string }) {
  return (
    <svg data-skills-icon viewBox="0 0 24 24" aria-hidden="true" focusable="false" className={cx('size-6', className)}>
      <path className="fill-skills" d="M12 5.2c2.4 0 3.6 1.1 5 1.1.9 0 1.5-.5 2.2-.2 1.6.8 2.6 3.9 2.6 6.9 0 4.6-3.9 7.8-9.6 7.8-5.9 0-10-3-10-7.900C2.2 8.3 6.3 5.2 12 5.200z" />
      <circle className="fill-skills" cx="19.6" cy="3.4" r="1.7" />
      <ellipse className="fill-skills-ink" cx="8.7" cy="12.6" rx="1.3" ry="1.8" />
      <ellipse className="fill-skills-ink" cx="14.9" cy="12.6" rx="1.3" ry="1.8" />
      <path className="fill-none stroke-skills-ink" strokeWidth="1.2" strokeLinecap="round" d="M10.3 16c.9.9 2.2.900 3.1 0" />
    </svg>
  );
}
