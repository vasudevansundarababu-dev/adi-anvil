export type CasePassExplanation = {
  checks_passed: number | null;
  checks_total: number | null;
  reasons: string[];
};

export type CasePassRow = CasePassExplanation & {
  episode_id: string;
  case_id: string;
  attempt: number;
  score: number;
  passed: boolean;
};

type ModelPassExplanation = {
  checks_passed: number;
  checks_total: number;
  reasons: { reason: string; count: number }[];
  episodes: CasePassRow[];
};

export type ModelPassExplanations = Record<string, ModelPassExplanation>;

export function PassEvidence({
  model,
  episode,
}: {
  model?: ModelPassExplanation;
  episode?: CasePassExplanation;
}) {
  const data = model ?? episode;
  if (!data) return null;
  return (
    <>
      <small className="block">
        {data.checks_total
          ? `${data.checks_passed} of ${data.checks_total} checks passed${model ? ' across scored cases' : ''}`
          : 'Check counts unavailable'}
      </small>
      {model && model.reasons.length > 0 && (
        <small className="block">
          {model.reasons.map(({ reason, count }) => `${reason} (${count})`).join(' · ')}
        </small>
      )}
      {episode && episode.reasons.length > 0 && (
        <small className="block">{episode.reasons.join(' · ')}</small>
      )}
    </>
  );
}

export function isPassMeasure(id: string) {
  return id === 'E01' || id === 'E02' || id.startsWith('pass_all_');
}
