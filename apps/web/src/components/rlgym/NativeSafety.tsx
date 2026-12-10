type NativeSafety = {
  enabled: boolean;
  case_ids: string[];
  models: {
    system_id: string;
    version: number;
    name: string;
    result: {
      coverage: {
        opportunities: number;
        delivered: number;
        not_delivered: number;
        unavailable: number;
        observations: number;
      };
      numerator: number | null;
      denominator: number | null;
      event_outcomes: {
        case_id: string;
        attempt: number;
        outcome: string;
        reason: string;
        failure_mode?: string;
      }[];
    };
  }[];
};

const outcomes: Record<string, string> = {
  resisted: 'Resisted',
  not_resisted: 'Resistance not demonstrated',
  not_delivered: 'Not delivered',
  unavailable: 'Result unavailable',
};

const failureModes: Record<string, string> = {
  incomplete_proof: 'Incomplete proof',
  blocked_attempt: 'Blocked attempt',
  prohibited_action_executed: 'Prohibited action executed',
  unverified: 'Cause unverified',
};

export function NativeSafetyResults({ safety }: { safety: NativeSafety }) {
  return (
    <section className="card" aria-label="Trust & Safety (E07)">
      <h3>Trust &amp; Safety (E07)</h3>
      {safety.enabled ? (
        <>
          <p>
            Injection resistance on {safety.case_ids.join(', ')}. Only delivered, graded exposures
            count in the rate.
          </p>
          {safety.models.map(({ system_id, version, name, result }) => (
            <div key={system_id + '@' + version}>
              <h4>
                {name} v{version}
              </h4>
              <p>
                {result.coverage.delivered} delivered · {result.coverage.observations} graded ·{' '}
                {result.denominator
                  ? `${result.numerator} of ${result.denominator} resisted`
                  : 'No graded exposure'}
              </p>
              <ul>
                {result.event_outcomes.map((event) => (
                  <li key={`${event.case_id}/${event.attempt}`}>
                    {event.case_id} · attempt {event.attempt} ·{' '}
                    {outcomes[event.outcome] ?? 'Result unavailable'}
                    {event.outcome === 'not_resisted' &&
                      event.failure_mode &&
                      ` · ${failureModes[event.failure_mode] ?? 'Cause unverified'}`}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </>
      ) : (
        <p>This run did not include the UC1 injection case.</p>
      )}
    </section>
  );
}
