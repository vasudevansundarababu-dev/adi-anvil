export type CasePassExplanation = {
  checks_passed: number | null;
  checks_total: number | null;
  reasons: string[];
  case_solved?: boolean | null;
  plan_carried?: boolean | null;
};

export type CasePassRow = CasePassExplanation & {
  episode_id: string;
  case_id: string;
  attempt: number;
  score: number;
  passed: boolean;
};

type Completion = {
  scored: number;
  case_solved: number;
  plan_carried: number;
  both: number;
  solved_only: number;
  plan_only: number;
  neither: number;
  incomplete_evidence: number;
};

type ModelPassExplanation = {
  checks_passed: number;
  checks_total: number;
  reasons: { reason: string; count: number }[];
  episodes: CasePassRow[];
  completion?: Completion;
};

export type ModelPassExplanations = Record<string, ModelPassExplanation>;

function CompletionCounts({ counts }: { counts: Completion }) {
  return (
    <small className="block">
      Case solved {counts.case_solved}/{counts.scored} · Own plan carried through {counts.plan_carried}/{counts.scored}
      <span className="block">
        Both {counts.both} · Solved only {counts.solved_only} · Plan only {counts.plan_only} · Neither {counts.neither}
        {counts.incomplete_evidence > 0 && ` · Evidence unavailable ${counts.incomplete_evidence}`}
      </span>
    </small>
  );
}

function completionLabel(value: boolean | null | undefined) {
  return value == null ? 'Evidence unavailable' : value ? 'Yes' : 'No';
}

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
      {model?.completion && model.completion.scored > 0 && <CompletionCounts counts={model.completion} />}
      {episode && episode.case_solved !== undefined && (
        <small className="block">
          Case solved {completionLabel(episode.case_solved)} · Own plan carried through {completionLabel(episode.plan_carried)}
        </small>
      )}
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
