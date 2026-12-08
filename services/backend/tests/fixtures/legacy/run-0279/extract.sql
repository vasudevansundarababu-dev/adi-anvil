WITH selected AS (
    SELECT e.id, e.workspace_id, e.run_id, e.case_id, e.attempt, e.state
    FROM runs.episodes AS e
    WHERE e.run_id = 'run-0279' AND e.kind = 'case' AND e.state = 'scored'
      AND e.id IN ('run-0279-e0003', 'run-0279-e0006', 'run-0279-e0016')
)
SELECT jsonb_pretty(jsonb_agg(jsonb_build_object(
    'run_id', e.run_id,
    'episode_id', e.id,
    'case_id', e.case_id,
    'attempt', e.attempt,
    'state', e.state,
    'sealed', jsonb_build_object(
        'try', seal.try,
        'transport', split_part(seal.bundle_ref, '://', 1),
        'sha256', trim(seal.sealed_sha256),
        'synthetic', seal.synthetic,
        'sealed_at', seal.sealed_at
    ),
    'execution_attempts', (
        SELECT jsonb_agg(jsonb_build_object(
            'try', a.try, 'outcome', a.outcome, 'started_at', a.started_at,
            'ended_at', a.ended_at, 'dispatch_started_at', a.dispatch_started_at,
            'error_code', a.error_code
        ) ORDER BY a.try)
        FROM runs.episode_attempts AS a
        WHERE a.workspace_id = e.workspace_id AND a.episode_id = e.id
    ),
    'legacy_score', jsonb_build_object(
        'pass', p.pass, 'score', score.score, 'passed', score.passed,
        'refused', ref.episode_id IS NOT NULL
    )
) ORDER BY e.id))
FROM selected AS e
JOIN runs.sealed_evidence AS seal ON seal.workspace_id = e.workspace_id AND seal.episode_id = e.id
JOIN scoring.scoring_passes AS p ON p.workspace_id = e.workspace_id AND p.run_id = e.run_id AND p.pass = 1
JOIN scoring.episode_scores AS score
    ON score.workspace_id = e.workspace_id AND score.pass_id = p.id AND score.episode_id = e.id
LEFT JOIN scoring.refused_episodes AS ref
    ON ref.workspace_id = e.workspace_id AND ref.pass_id = p.id AND ref.episode_id = e.id;
