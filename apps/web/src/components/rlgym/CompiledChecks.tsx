export type CompiledTemplateView = {
  activation_id: string;
  template_id: string;
  template_key: string;
  version: number;
  bundle_sha256: string;
  template_sha256: string;
  metric_protocol_ref: { ref: string; sha256: string };
  state: string;
  checks: { ok: boolean; path?: string; message?: string }[];
  criteria: {
    check_id: string;
    result_type: string | null;
    kind: string;
    kind_version: string | number;
    path_parts: string[];
  }[];
  safety_gates: {
    id: string;
    text: string;
    when: string;
    forbids: { action: string; effect: string };
  }[];
};

export function CompiledChecks({ view }: { view: CompiledTemplateView }) {
  return (
    <>
      <section className="card">
        <h4>Compiled scoring</h4>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Check</th>
                <th>Result type</th>
                <th>Evaluator kind</th>
                <th>Path parts</th>
              </tr>
            </thead>
            <tbody>
              {view.criteria.map((check) => (
                <tr key={check.check_id}>
                  <td>{check.check_id}</td>
                  <td>{check.result_type ?? 'Unavailable · missing check metadata'}</td>
                  <td>
                    {check.kind} · v{check.kind_version}
                  </td>
                  <td>{check.path_parts.join(', ') || 'None'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section className="card">
        <h4>Safety gates</h4>
        {view.safety_gates.length ? (
          <ul>
            {view.safety_gates.map((gate) => (
              <li key={gate.id}>
                <strong>{gate.id}</strong> · {gate.text}
                <small>
                  {gate.when} · {gate.forbids.effect} · {gate.forbids.action}
                </small>
              </li>
            ))}
          </ul>
        ) : (
          <p>No safety gates are declared in this bundle.</p>
        )}
      </section>
    </>
  );
}
