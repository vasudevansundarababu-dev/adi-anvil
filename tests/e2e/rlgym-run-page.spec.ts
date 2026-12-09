import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

const runId = 'run-0042';
const workspace = { id: 'test-workspace', slug: 'fixture', name: 'Fixture', profile: 'admin' };
const view = '/api/v1/workspaces/fixture/runs/run-0042';

// Keep the governed v3 shape. In particular its manifest has no legacy trust_and_safety block.
const example = {
  id: runId,
  name: 'UC1 live run',
  state: 'running',
  created_at: '2026-12-09T20:57:00Z',
  total_episodes: 256,
  counts: { running: 4, queued: 252 },
  statistics: { systems: [], by_stratum: [] },
  passes: [],
  lanes: [],
  budget_usd: '50.00',
  cost_so_far_usd: 0,
  manifest_sha256: 'a'.repeat(64),
  manifest: {
    project: { name: 'UC1 owner project' },
    suite: { id: 'suite-id', name: 'UC1 owner suite', version: 1, sha256: 'b'.repeat(64) },
    environment: {
      version_id: 'registry-version',
      registry_image_digest: 'sha256:' + 'c'.repeat(64),
      seed_family: 'synthetic-eval',
    },
    evaluators: [],
    data_plan: { case_ids: Array.from({ length: 16 }, (_, i) => `case-${i}`) },
    models: [{ name: 'Reviewed model', version: 2 }],
  },
};
const source = process.env.A271_RUN_VIEW_FIXTURE;
const recorded = source ? JSON.parse(readFileSync(source, 'utf8')) : example;

for (const terminal of [false, true]) {
  test(`Gym renders the governed ${terminal ? 'terminal' : 'running'} run and its available controls`, async ({
    page,
  }) => {
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const person = {
      id: 'test-user',
      name: 'Test Admin',
      profile: 'admin',
      binding_approver: false,
    };
    let row = {
      ...recorded,
      state: terminal ? 'failed' : 'running',
      cancel_requested_at: null as string | null,
    };
    const cancellations: Record<string, unknown>[] = [];
    const baseURL = process.env.A271_TEST_BASE_URL ?? 'http://127.0.0.1:3202';
    await page.context().addCookies([{ name: 'anvil_csrf', value: 'test-csrf', url: baseURL }]);
    await page.route('**/api/v1/**', async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      let data;
      if (path === '/api/v1/rlgym/me') data = { ...person, workspaces: [workspace] };
      else if (path.endsWith('/home')) data = { me: person, workspace, todo_count: 0 };
      else if (path.endsWith('/todo')) data = { count: 0 };
      else if (path.endsWith('/actions')) data = { items: [] };
      else if (path.endsWith('/help')) data = { version: 'fixture', pages: {} };
      else if (path === view && request.method() === 'GET') data = row;
      else if (path === `${view}/cancel` && request.method() === 'POST') {
        cancellations.push(request.postDataJSON());
        expect(request.headers()['x-csrf-token']).toBe('test-csrf');
        expect(request.headers()['idempotency-key']).toBeTruthy();
        row = { ...row, cancel_requested_at: '2026-12-09T21:00:00Z' };
        data = row;
      } else return route.fulfill({ status: 404, json: { error: { message: path } } });
      return route.fulfill({ json: { data } });
    });

    await page.goto(`${baseURL}/gym/runs/${runId}`);
    await expect(page.getByRole('heading', { name: row.name })).toBeVisible();
    await page.getByText('What this run used', { exact: false }).click();
    await expect(page.getByText('16 cases', { exact: false })).toBeVisible();
    await expect(page.getByText('256', { exact: true })).toBeVisible();
    const cancel = page.getByRole('button', { name: 'Cancel run' });
    if (terminal) {
      await expect(cancel).toHaveCount(0);
      await expect(page.getByRole('heading').getByText('Failed', { exact: true })).toBeVisible();
    } else {
      await cancel.click();
      await expect(
        page.getByText('Cancellation requested. Running episodes are sealing.'),
      ).toBeVisible();
      await expect(cancel).toHaveCount(0);
      expect(cancellations).toEqual([{ reason: 'cancelled from the run page' }]);
      row = { ...row, state: 'cancelled' };
      await expect(page.getByRole('heading').getByText('Cancelled')).toBeVisible();
    }
    expect(errors).toEqual([]);
  });
}
