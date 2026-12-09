import { expect, test } from '@playwright/test';

const project = 'prj_a224fixture';

for (const state of ['revoked', 'blocked', 'ready'] as const) {
  test(`Gym project renders its ${state} state`, async ({ page }) => {
    const errors: string[] = [];
    const taskRequests: string[] = [];
    const failedResponses: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    page.on('response', (response) => {
      if (response.status() >= 400)
        failedResponses.push(`${response.status()} ${new URL(response.url()).pathname}`);
    });

    const workspace = { id: 'test-workspace', slug: 'fixture', name: 'Fixture', profile: 'admin' };
    const person = {
      id: 'test-user',
      name: 'Fixture user',
      profile: 'admin',
      binding_approver: false,
    };
    await page.route('**/api/v1/**', async (route) => {
      const path = new URL(route.request().url()).pathname;
      const base = '/api/v1/workspaces/fixture';
      if (path === '/api/v1/rlgym/me') {
        return route.fulfill({ json: { data: { ...person, workspaces: [workspace] } } });
      }
      if (path === `${base}/home`) {
        return route.fulfill({ json: { data: { me: person, workspace, todo_count: 0 } } });
      }
      if (path === `${base}/todo`) return route.fulfill({ json: { data: { count: 0 } } });
      if (path === `${base}/actions`) return route.fulfill({ json: { data: { items: [] } } });
      if (path === `${base}/help`) {
        return route.fulfill({ json: { data: { version: 'fixture', pages: {} } } });
      }
      if (path === `${base}/projects/${project}`) {
        return route.fulfill({
          json: {
            data: {
              project_id: project,
              name: 'Governed project fixture',
              state,
              state_reason: {
                revoked: 'Template version revoked: no new runs',
                blocked:
                  'No saved suite has the exact project binding and a qualified environment.',
                ready: null,
              }[state],
              mode: 'single_agent',
              template_id: 'tpl_fixture',
              template_version: 3,
              environments: [],
              config: { bundle_sha256: 'a'.repeat(64) },
            },
          },
        });
      }
      if (path === `${base}/projects/${project}/tasks`) {
        taskRequests.push(path);
        return route.fulfill({
          ...(state === 'ready'
            ? { json: { data: { items: [] } } }
            : { status: 409, json: { error: { code: 'CONFLICT', message: 'Inactive project' } } }),
        });
      }
      return route.fulfill({ status: 404, json: { error: { code: 'NOT_FOUND', message: path } } });
    });

    await page.goto(`/gym/projects/${project}`);
    await expect(page.getByRole('heading', { name: 'Governed project fixture' })).toBeVisible();
    if (state === 'ready') {
      await expect(page.getByText('No tasks in this project.')).toBeVisible();
      await expect(page.getByRole('link', { name: 'Run benchmark' })).toHaveAttribute(
        'href',
        `/gym/runs/new?project=${project}`,
      );
      expect(taskRequests.length).toBeGreaterThan(0);
    } else {
      await expect(page.getByRole('status')).toHaveText(
        state === 'revoked'
          ? 'Template version revoked: no new runs'
          : 'No saved suite has the exact project binding and a qualified environment.',
      );
      await expect(page.getByRole('link', { name: 'Run benchmark' })).toHaveCount(0);
      expect(taskRequests).toHaveLength(0);
    }
    await expect(page.locator('main').getByRole('alert')).toHaveCount(0);
    expect(failedResponses).toEqual([]);
    expect(errors).toEqual([]);
  });
}
