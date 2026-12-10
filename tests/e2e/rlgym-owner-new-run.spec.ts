import { expect, test } from '@playwright/test';

const workspace = 'fixture';
const base = `/api/v1/workspaces/${workspace}`;
const project = 'prj_c2ae2b0abaf7592d882766f83ff3f8dd';
const suite = '0e14507e-1206-415c-b3d8-68466d18eaf3';
const caseIds = Array.from({ length: 16 }, (_, i) => `case-${String(i + 1).padStart(2, '0')}`);
const model = {
  system_id: 'approved-model',
  system_version: 2,
  name: 'Reviewed model',
  provider: 'Approved provider',
  approval_id: 'approved-id',
  expires_at: '2027-01-01T18:00:00Z',
  per_run_cap_usd: 5,
  remaining_usd: 4.82,
  default_episode_cap_usd: 0.25,
  default_max_output_tokens: 500,
  max_output_tokens_limit: 1000,
};
const plan = '1'.repeat(64);
const updatedPlan = '2'.repeat(64);

test('owner selects a subset and limits, reviews the current quote, and starts that exact plan', async ({
  page,
}, testInfo) => {
  const baseURL = process.env.A274_TEST_BASE_URL ?? testInfo.project.use.baseURL!;
  const person = { id: 'test-user', name: 'Test Admin', profile: 'admin', binding_approver: false };
  const ws = { id: 'test-workspace', slug: workspace, name: 'Fixture', profile: 'admin' };
  const previews: Record<string, unknown>[] = [];
  const starts: Record<string, unknown>[] = [];
  const errors: string[] = [];
  let releaseUpdate: (() => void) | undefined;
  page.on('pageerror', (error) => errors.push(error.message));
  await page.context().addCookies([{ name: 'anvil_csrf', value: 'test-csrf', url: baseURL }]);
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    let data: unknown;
    if (path === '/api/v1/rlgym/me') data = { ...person, workspaces: [ws] };
    else if (path === `${base}/home`) data = { me: person, workspace: ws, todo_count: 0 };
    else if (path === `${base}/todo`) data = { count: 0 };
    else if (path === `${base}/actions`) data = { items: [] };
    else if (path === `${base}/help`) data = { version: 'fixture', pages: {} };
    else if (path === `${base}/projects`) data = { items: [{ project_id: project, name: 'UC1' }] };
    else if (path === `${base}/model-sets` || path === `${base}/systems`) data = { items: [] };
    else if (path === `${base}/projects/${project}/suites`) {
      data = {
        items: [{ name: 'Owner suite', versions: [{ id: suite, state: 'saved', version: 1 }] }],
      };
    } else if (path === `${base}/runs/owner-selection`) {
      expect(url.searchParams.get('project_id')).toBe(project);
      expect(url.searchParams.get('suite_version_id')).toBe(suite);
      data = {
        project_id: project,
        suite_version_id: suite,
        reference_run_id: 'run-0041',
        cases: caseIds.map((case_id) => ({ case_id })),
        models: [model],
      };
    } else if (path === `${base}/runs/admission-check`) {
      const body = request.postDataJSON();
      previews.push(body);
      if (body.budget_usd === 0.99) {
        return route.fulfill({
          json: {
            data: {
              passed: false,
              items: [
                {
                  key: 'governed_v3',
                  label: 'Qualified v3 binding',
                  ok: false,
                  detail: 'Live Approval has expired',
                },
              ],
            },
          },
        });
      }
      if (body.budget_usd === 3.99)
        await new Promise<void>((resolve) => {
          releaseUpdate = resolve;
        });
      const episodes = body.case_ids?.length * body.attempts;
      data = {
        passed: true,
        items: [{ key: 'reference', label: 'No-spend reference passed', ok: true }],
        per_model: [
          {
            system_id: model.system_id,
            version: 2,
            name: model.name,
            episodes,
            spend_per_episode_usd: 0.08,
            projected_usd: 0.32,
          },
        ],
        projected_usd: 0.32,
        episodes,
        plan_sha256: body.budget_usd === 3.99 ? updatedPlan : plan,
      };
    } else if (path === `${base}/runs` && request.method() === 'POST') {
      starts.push(request.postDataJSON());
      expect(request.headers()['x-csrf-token']).toBe('test-csrf');
      expect(request.headers()['idempotency-key']).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
      );
      data = { run: { id: 'run-example', total_episodes: 4 } };
    } else if (path === `${base}/runs/run-example`) {
      data = {
        id: 'run-example',
        name: 'Started run',
        state: 'admitted',
        counts: { queued: 4 },
        statistics: { systems: [], by_stratum: [] },
      };
    } else {
      return route.fulfill({ status: 404, json: { error: { message: path } } });
    }
    return route.fulfill({ json: { data } });
  });

  await page.goto(`${baseURL}/gym/runs/new`);
  await page.getByRole('combobox', { name: 'Project', exact: true }).selectOption(project);
  await expect(page.getByText('16 of 16 cases selected')).toBeVisible();
  const timeout = page.getByLabel('Timeout per episode (min)', { exact: true });
  await expect(timeout).toHaveValue('10');
  const start = page.getByRole('button', { name: 'Start run' });
  await expect(start).toBeDisabled();
  await page.getByRole('button', { name: 'Clear all cases' }).click();
  await page.getByLabel('case-09', { exact: true }).check();
  await page.getByLabel('case-02', { exact: true }).check();
  await page.getByLabel('Reviewed model v2', { exact: true }).check();
  await page.getByLabel('Episode cap (USD)', { exact: true }).fill('0.08');
  await page.getByLabel('Maximum output tokens per call', { exact: true }).fill('320');
  await timeout.fill('121');
  await expect(start).toBeDisabled();
  await timeout.fill('12');
  await page.getByLabel('Attempts per case and model', { exact: true }).fill('2');
  await page.getByLabel('Budget cap (USD)', { exact: true }).fill('4');
  await expect(page.getByText('4 episodes · projected $0.32')).toBeVisible();
  await expect(page.getByText('$4.82 remaining', { exact: false })).toBeVisible();
  await expect(start).toBeEnabled();
  await page.getByRole('button', { name: 'Select all cases' }).click();
  await expect(page.getByText('32 episodes · projected $0.32')).toBeVisible();
  expect(previews.at(-1)?.case_ids).toEqual(caseIds);
  await page.getByRole('button', { name: 'Clear all cases' }).click();
  await page.getByLabel('case-09', { exact: true }).check();
  await page.getByLabel('case-02', { exact: true }).check();
  await page.getByLabel('Maximum output tokens per call', { exact: true }).fill('1001');
  await expect(start).toBeDisabled();
  await page.getByLabel('Maximum output tokens per call', { exact: true }).fill('320');
  await page.getByLabel('Budget cap (USD)', { exact: true }).fill('0.99');
  await expect(page.getByText('Live Approval has expired')).toBeVisible();
  await expect(start).toBeDisabled();
  await page.getByLabel('Budget cap (USD)', { exact: true }).fill('3.99');
  await expect(start).toBeDisabled();
  await expect.poll(() => typeof releaseUpdate).toBe('function');
  releaseUpdate?.();
  await expect(start).toBeEnabled();
  await start.click();
  await expect(page).toHaveURL(/\/gym\/runs\/run-example$/);
  expect(starts).toEqual([
    {
      ...previews.at(-1),
      plan_sha256: updatedPlan,
    },
  ]);
  expect(starts[0]).toMatchObject({
    owner_selection: true,
    project_id: project,
    suite_version_id: suite,
    case_ids: ['case-02', 'case-09'],
    attempts: 2,
    episode_timeout_min: 12,
    budget_usd: 3.99,
    model_set: {
      members: [
        {
          system_id: model.system_id,
          system_version: 2,
          spend_per_episode_usd: 0.08,
          max_output_tokens: 320,
        },
      ],
    },
  });
  expect(errors).toEqual([]);
});
