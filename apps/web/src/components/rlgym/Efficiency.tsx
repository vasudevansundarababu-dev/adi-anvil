'use client';

import { ClientRows } from './ui';

const tokenLabels = {
  input: 'Input',
  output: 'Output',
  cache_read: 'Cache read',
  cache_write: 'Cache write',
} as const;
type TokenKey = keyof typeof tokenLabels;
const tokenKeys = Object.keys(tokenLabels) as TokenKey[];
type Usage = {
  value: number | null;
  known_subtotal: number | null;
  known_calls: number;
  calls: number;
};
type Overhead = {
  calls: number;
  cost_usd: number;
  cost_share_pct: number | null;
  token_share_pct: Record<TokenKey, number | null>;
  unattributed_calls: number;
};
type Distribution = { median: number | null; p90: number | null; n: number; eligible: number };
type Model = {
  system_id: string;
  name: string;
  version: number;
  mock: boolean;
  assigned_cases: number;
  scored_cases: number;
  passed_cases: number;
  refused_cases: number;
  runtime_errors: number;
  cost_usd: number;
  case_cost_usd: number;
  cost_per_scored_case: number | null;
  cost_per_passed_case: number | null;
  tokens: Record<TokenKey, Usage>;
  output_share_pct: number | null;
  overhead: Overhead;
  distributions: Record<string, Record<string, Distribution>>;
};
export type EfficiencyData = {
  recorded_run_cost_usd: number;
  agent_cost_usd: number;
  other_cost_usd: number;
  unattributed_agent_cost_usd: number;
  estimated_cost_usd: number;
  models: Model[];
  ordinary_case_cost: Pick<
    Model,
    | 'assigned_cases'
    | 'scored_cases'
    | 'passed_cases'
    | 'case_cost_usd'
    | 'cost_per_scored_case'
    | 'cost_per_passed_case'
  >;
};
type EpisodeData = {
  mock: boolean;
  tokens: Record<TokenKey, Usage>;
  model_turns: number | null;
  tool_calls: number | null;
  tool_errors: number | null;
  wall_ms: number | null;
  model_turn_ms: number | null;
  tool_ms: number | null;
  cost_usd: number;
  estimated_cost_usd: number;
  overhead: Overhead;
};
const usd = (value: number) => `$${Number(value).toFixed(4)}`;
const number = (value: number | null) =>
  value === null ? 'Unknown' : value.toLocaleString('en-US');
const pct = (value: number | null) => (value === null ? 'Unknown' : `${value}%`);
const seconds = (value: number | null) =>
  value === null ? 'Unknown' : `${(value / 1000).toFixed(2)} s`;

function TokenValue({ usage, mock }: { usage: Usage; mock: boolean }) {
  if (mock) return <>Mock</>;
  if (usage.value !== null) return <>{number(usage.value)}</>;
  return (
    <>
      Unknown
      {usage.known_subtotal !== null && (
        <small className="block">
          Known subtotal {number(usage.known_subtotal)} · {usage.known_calls}/{usage.calls} calls
        </small>
      )}
    </>
  );
}

const distributionLabels: Record<string, string> = {
  input: 'Input tokens',
  output: 'Output tokens',
  model_turns: 'Model turns',
  tool_calls: 'Tool calls',
};

export function EfficiencyReport({
  data,
  id,
  label = 'Cost and effort',
}: {
  data: EfficiencyData;
  id: string;
  label?: string;
}) {
  return (
    <section className="card">
      <h3>{label}</h3>
      <p>
        {usd(data.recorded_run_cost_usd)} recorded run spend · {usd(data.agent_cost_usd)} agent ·{' '}
        {usd(data.other_cost_usd)} other
        {data.estimated_cost_usd > 0 && (
          <> · {usd(data.estimated_cost_usd)} estimated on ambiguous calls</>
        )}
        {data.unattributed_agent_cost_usd > 0 && (
          <> · {usd(data.unattributed_agent_cost_usd)} agent spend without an episode</>
        )}
      </p>
      <p>
        {usd(data.ordinary_case_cost.case_cost_usd)} ordinary-case spend across{' '}
        {data.ordinary_case_cost.assigned_cases} assignments
        {' · '}
        {data.ordinary_case_cost.cost_per_scored_case === null
          ? 'No scored cases'
          : `${usd(data.ordinary_case_cost.cost_per_scored_case)} per scored case`}
        {' · '}
        {data.ordinary_case_cost.cost_per_passed_case === null
          ? 'No passes'
          : `${usd(data.ordinary_case_cost.cost_per_passed_case)} per passed case`}
      </p>
      <p>
        Each model counts tokens with its own tokenizer. Cost per passed case uses ordinary-case
        spend, including refusals and failed attempts.
      </p>
      <details>
        <summary>Help with cost and effort</summary>
        <p>
          Input and output are provider token counts. Cache reads and writes are shown separately
          when reported. A turn is a provider reply. Output share divides output by input plus
          output. Infrastructure overhead covers failed calls and unsuccessful execution attempts.
        </p>
      </details>
      <ClientRows
        rows={data.models}
        name={'efficiency-' + id}
        perPage={10}
        wrap="table-wrap"
        placeholder="Search models"
        text={(row) => `${row.name} ${row.version}`}
      >
        {(models) => (
          <table>
            <thead>
              <tr>
                <th>Model</th>
                {tokenKeys.map((key) => (
                  <th key={key}>{tokenLabels[key]} tokens</th>
                ))}
                <th>Agent spend</th>
                <th>Cost per scored case</th>
                <th>Cost per passed case</th>
                <th>Output share</th>
                <th>Infrastructure overhead</th>
              </tr>
            </thead>
            <tbody>
              {models.map((m) => (
                <tr key={m.system_id}>
                  <th scope="row">
                    {m.name} v{m.version}
                    {m.mock && ' (mock)'}
                    <small className="block">
                      {m.passed_cases}/{m.assigned_cases} passed · {m.refused_cases} refused ·{' '}
                      {m.runtime_errors} runtime errors
                    </small>
                    <details>
                      <summary>Episode distributions</summary>
                      {Object.entries(m.distributions).map(([cohort, stats]) => (
                        <div key={cohort}>
                          <strong>
                            {cohort === 'failed'
                              ? 'Rubric failures'
                              : cohort === 'all'
                                ? 'All ordinary cases'
                                : 'Passed cases'}
                          </strong>
                          {Object.entries(stats).map(([key, stat]) => (
                            <small className="block" key={key}>
                              {distributionLabels[key]} · median {number(stat.median)} · p90{' '}
                              {number(stat.p90)} · {stat.n}/{stat.eligible} eligible
                            </small>
                          ))}
                        </div>
                      ))}
                    </details>
                  </th>
                  {tokenKeys.map((key) => (
                    <td key={key}>
                      <TokenValue usage={m.tokens[key]} mock={m.mock} />
                    </td>
                  ))}
                  <td>
                    {usd(m.cost_usd)}
                    <small className="block">{usd(m.case_cost_usd)} ordinary cases</small>
                  </td>
                  <td>
                    {m.cost_per_scored_case === null
                      ? 'No scored cases'
                      : usd(m.cost_per_scored_case)}
                    <small className="block">{m.scored_cases} scored cases</small>
                  </td>
                  <td>
                    {m.cost_per_passed_case === null ? 'No passes' : usd(m.cost_per_passed_case)}
                    <small className="block">{m.passed_cases} official passes</small>
                  </td>
                  <td>{pct(m.output_share_pct)}</td>
                  <td>
                    {m.overhead.calls} calls · {usd(m.overhead.cost_usd)} ·{' '}
                    {pct(m.overhead.cost_share_pct)}
                    <small className="block">
                      Input {pct(m.overhead.token_share_pct.input)} · output{' '}
                      {pct(m.overhead.token_share_pct.output)}
                    </small>
                    {m.overhead.unattributed_calls > 0 && (
                      <small className="block">
                        {m.overhead.unattributed_calls} calls lack attempt attribution
                      </small>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </ClientRows>
    </section>
  );
}

export function EpisodeEfficiency({ data }: { data: EpisodeData }) {
  return (
    <section className="card">
      <h4>Cost and effort{data.mock ? ' (mock)' : ''}</h4>
      <dl className="grid3">
        {tokenKeys.map((key) => (
          <div key={key}>
            <dt>{tokenLabels[key]} tokens</dt>
            <dd>
              <TokenValue usage={data.tokens[key]} mock={data.mock} />
            </dd>
          </div>
        ))}
        <div>
          <dt>Model turns</dt>
          <dd>{number(data.model_turns)}</dd>
        </div>
        <div>
          <dt>Tool calls and errors</dt>
          <dd>
            {number(data.tool_calls)} calls · {number(data.tool_errors)} errors
          </dd>
        </div>
        <div>
          <dt>Wall time</dt>
          <dd>{seconds(data.wall_ms)}</dd>
        </div>
        <div>
          <dt>Model turn time</dt>
          <dd>{seconds(data.model_turn_ms)}</dd>
        </div>
        <div>
          <dt>Tool time</dt>
          <dd>{seconds(data.tool_ms)}</dd>
        </div>
        <div>
          <dt>Recorded spend</dt>
          <dd>
            {usd(data.cost_usd)}
            {data.estimated_cost_usd > 0 && <> · {usd(data.estimated_cost_usd)} estimated</>}
          </dd>
        </div>
        <div>
          <dt>Infrastructure overhead</dt>
          <dd>
            {data.overhead.calls} calls · {usd(data.overhead.cost_usd)}
          </dd>
        </div>
      </dl>
    </section>
  );
}
