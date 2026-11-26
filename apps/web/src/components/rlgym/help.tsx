'use client';
// Page help (owner, 26 Nov 2026: "recheck every page help text in all of the application and fix this. I want to make
// it easy for them"). Static text only: one collapsed "Help" panel per screen, for an admin or reviewer who isn't an
// engineer. Each term says what it is, why it matters, what to do next and, where one exists, a real example from
// this workspace. Every statement was checked against the code (sources in the audit note rlgym-help-text-audit.md).
// When behaviour changes, change the text here in the same commit.
import { Fragment } from 'react';
import { HELP, type HelpPage, type PageHelpText } from './helpText';

export { HELP, type HelpPage };

export function PageHelp({ page }: { page: HelpPage }) {
  const h: PageHelpText = HELP[page];
  return (
    <details className="help">
      <summary>Help · {h.title}</summary>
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
    </details>
  );
}
