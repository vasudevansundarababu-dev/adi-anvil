export function RuleNotebookLink({ rule }: { rule?: string }) {
  const template = process.env.NEXT_PUBLIC_RULE_NOTEBOOK_URL;
  const label = rule ?? 'Open Rule notebook';
  const hasRule = template?.includes('{rule}');
  const href =
    template && (!rule || hasRule)
      ? template.replaceAll('{rule}', encodeURIComponent(rule ?? ''))
      : undefined;
  try {
    if (!href) return rule ? <>{label}</> : <p>Rule notebook link is unavailable.</p>;
    const url = new URL(href);
    if (url.protocol === 'https:' || url.protocol === 'http:') {
      const destination = !rule && hasRule ? url.origin : url.href;
      return (
        <a className="link" href={destination} target="_blank" rel="noreferrer">
          {label}
        </a>
      );
    }
  } catch {
    // An invalid configured URL should never become a clickable destination.
  }
  return rule ? <>{label}</> : <p>Rule notebook link is unavailable.</p>;
}
