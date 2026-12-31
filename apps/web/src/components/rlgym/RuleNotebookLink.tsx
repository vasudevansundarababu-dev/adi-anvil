export function RuleNotebookLink({ rule }: { rule: string }) {
  const template = process.env.NEXT_PUBLIC_RULE_NOTEBOOK_URL;
  if (!template?.includes('{rule}')) return <>{rule}</>;
  try {
    const url = new URL(template.replaceAll('{rule}', encodeURIComponent(rule)));
    if (url.protocol === 'https:' || url.protocol === 'http:') {
      return <a className="link" href={url.href} target="_blank" rel="noreferrer">{rule}</a>;
    }
  } catch {
    return <>{rule}</>;
  }
  return <>{rule}</>;
}
