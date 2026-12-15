import { expect, test } from '@playwright/test';

const project = 'prj_fixed_rule';
const reference = 'review';
const exportSha = 'a'.repeat(64);
const path = `/api/v1/workspaces/fixture/projects/${project}/rule-studio`;

for (const profile of ['admin', 'rl_engineer', 'viewer'] as const) {
  test(`REQ-I4 D-100 confirms fixed conversion and preserves reasoning for ${profile}`, async ({ page }) => {
    const requests: { action: string; body: unknown; key: string | undefined }[] = [];
    const me = { id: 'user', name: 'Fixture user', profile };
    const workspace = { id: 'workspace', slug: 'fixture', name: 'Fixture', profile };
    let status = profile === 'admin' ? 'Awaiting approval' : 'Blocked';
    await page.route('**/api/v1/**', async (route) => {
      const request = route.request();
      const url = new URL(request.url()).pathname;
      const wrap = (data: unknown) => route.fulfill({ json: { data } });
      if (url === '/api/v1/rlgym/me') return wrap({ ...me, workspaces: [workspace] });
      if (url.endsWith('/home')) return wrap({ me, workspace, todo_count: 0 });
      if (url.endsWith('/todo')) return wrap({ count: 0 });
      if (url.endsWith('/actions')) return wrap({ items: [] });
      if (url.endsWith('/help')) return wrap({ version: 'fixture', pages: {} });
      if (url.endsWith(`/projects/${project}`)) return wrap({
        project_id: project, name: 'Fixture rules', template_id: 'fixture', template_version: 1,
        state: 'ready', environments: [], config: { v4_arrival: {} },
      });
      if (url === path) return wrap({ export_sha256: exportSha, rules: [{
        reference, status, steps: ['Decide'],
        source: { text: 'Refer according to the threshold.', document: 'Policy', text_sha256: exportSha },
        fixed_outcome: status === 'Ready, reused', judged_reasoning: true,
        judge_points: [{ step: 'Decide', text: 'Explains the referral', quote: 'Refer', calibration: 'Calibrated' }],
        rule_inputs: status === 'Awaiting approval' ? { rule_threshold: 'threshold' } : undefined,
        revision: {
          id: 'draft', actor_name: 'Fixture user', receipt_sha256: exportSha,
          draft: status === 'Awaiting approval' ? { jdm: { nodes: [] } } : {},
          receipt: {
            suite: 'Waiting', passed: status === 'Awaiting approval',
            missing_facts: status === 'Blocked' ? [
              { fact: 'The review date', rule: null },
              { fact: 'The threshold result', rule: 'threshold' },
            ] : undefined,
          },
        },
      }] });
      if (url.startsWith(`${path}/`) && request.method() === 'POST') {
        const action = url.slice(path.length + 1);
        requests.push({ action, body: request.postDataJSON(), key: request.headers()['idempotency-key'] });
        status = action === 'approve' ? 'Ready, reused' : 'Blocked';
        return wrap({ id: 'receipt' });
      }
      return route.fulfill({ status: 404, json: { error: { code: 'NOT_FOUND', message: url } } });
    });
    await page.goto(`/gym/projects/${project}/rules/${reference}`);
    await expect(page.getByRole('heading', { name: 'Fixture rules' })).toBeVisible();
    const convert = page.getByRole('button', { name: 'Convert as fixed rule' });
    if (profile === 'viewer') {
      await expect(convert).toHaveCount(0);
      expect(requests).toHaveLength(0);
      return;
    }
    await expect(convert).toBeVisible();
    if (profile === 'admin') {
      await expect(page.getByText('Explains the referral')).toBeVisible();
      await expect(page.getByRole('link', { name: 'rule threshold' })).toBeVisible();
      await page.getByRole('button', { name: 'Approve rule' }).click();
      const review = page.getByRole('group', { name: 'Confirm rule review' });
      await expect(review.getByText('The LLM judge will keep grading the reasoning using the approved points.')).toBeVisible();
      expect(requests).toHaveLength(0);
      await review.getByRole('button', { name: 'Confirm', exact: true }).click();
      await expect.poll(() => requests.length).toBe(1);
      expect(requests[0]).toMatchObject({
        action: 'approve', key: expect.any(String),
        body: { kind: reference, revision: 'draft', export_sha256: exportSha },
      });
      await expect(page.getByText('Outcome: fixed rule')).toBeVisible();
      await expect(page.getByText('Reasoning: judged by the LLM judge')).toBeVisible();
    } else {
      await expect(page.getByRole('button', { name: 'Approve rule' })).toHaveCount(0);
      await expect(page.getByText('The review date · not in the bank')).toBeVisible();
      await expect(page.getByText('The threshold result · needs rule threshold to be fixed first')).toBeVisible();
    }
    const count = requests.length;
    await convert.click();
    const confirmation = page.getByRole('group', { name: 'Confirm fixed rule conversion' });
    await expect(confirmation.getByText('Draft a fixed rule under your name?')).toBeVisible();
    await confirmation.getByRole('button', { name: 'Cancel' }).click();
    expect(requests).toHaveLength(count);
    await convert.click();
    await confirmation.getByRole('button', { name: 'Confirm', exact: true }).click();
    await expect.poll(() => requests.length).toBe(count + 1);
    expect(requests.at(-1)).toMatchObject({
      action: 'convert-fixed', key: expect.any(String),
      body: { kind: reference, revision: 'draft', export_sha256: exportSha },
    });
  });
}
