import { expect, test } from '@playwright/test';

const workspace = { id: 'workspace-fixture', slug: 'fixture', name: 'Fixture', profile: 'viewer' };
const person = { id: 'user-fixture', name: 'Fixture user', profile: 'viewer' };
const workspacePath = '/api/v1/workspaces/fixture';

test('the top-bar Runs page lists every project current runs, then the archived runs', async ({ page }) => {
  const run = (id: string, number: number, project: string, state: string, progress: object, scores: unknown) => ({
    id, number, project_id: `prj-${project}`, project_name: `Project ${project}`, project_state: 'active',
    suite_version_id: 'suite', suite_version: 3, state, attempts: 1, agent: { label: `Mock model ${number}` },
    judge: {}, progress, started_by_name: 'RL Admin', created_at: '2026-12-31T10:00:00Z', scores,
  });
  let reads = 0;
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const respond = (data: unknown) => route.fulfill({ json: { data } });
    switch (url.pathname) {
      case '/api/v1/rlgym/me':
        return respond({ ...person, workspaces: [workspace] });
      case `${workspacePath}/home`:
        return respond({ me: person, workspace, todo_count: 0 });
      case `${workspacePath}/todo`:
        return respond({ count: 0 });
      case `${workspacePath}/suite-runs`:
        reads += 1;
        return respond({ items: [
          run('run-b', 2, 'B', 'running', { done: reads, total: 18, stage: 'Playing and grading cases' },
            { cases_graded: reads, counted: reads, passed: 0, solved: 0, mean_score: 0.5 }),
          run('run-a', 1, 'A', 'graded', { done: 18, total: 18, stage: 'Graded' }, null),
        ] });
      case `${workspacePath}/runs`:
        return respond({ items: [{ id: 'old-run', name: 'Old pilot run', state: 'completed',
          created_at: '2026-11-01T10:00:00Z', project_id: 'prj-old', project_name: 'Old project' }] });
      default:
        return route.fulfill({ status: 404, json: { error: { message: url.pathname } } });
    }
  });

  await page.goto('/gym/runs');
  const current = page.getByRole('region', { name: 'Current runs' });
  await expect(current.getByRole('link', { name: 'Run 2' }).first()).toHaveAttribute('href', '/gym/suite-runs/run-b');
  await expect(current.getByRole('link', { name: 'Project B' }).first()).toHaveAttribute('href', '/gym/projects/prj-B/run');
  await expect(current.getByRole('cell', { name: 'Graded', exact: true }).first()).toBeVisible();
  // A running run is polled: its progress moves without a reload.
  await expect(current.getByText(/Playing and grading cases: [2-9] of 18 episodes/).first()).toBeVisible({ timeout: 10000 });
  await expect(current.getByText(/counted cases passed/).first()).toBeVisible();
  const archived = page.getByRole('region', { name: 'Archived runs' });
  await expect(archived.getByRole('link', { name: 'Old pilot run' })).toHaveAttribute('href', '/gym/runs/old-run');
});
