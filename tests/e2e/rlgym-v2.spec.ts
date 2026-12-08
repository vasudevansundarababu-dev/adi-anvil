import { test, expect, type Browser, type Page } from '@playwright/test';
import { createHash, randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';

// RL Gym v2 (RLGYM_V2=1) on the local Studio and ADI Forge stubs. Synthetic Golden KYC V8 only; no model is called.
test.skip(process.env.RLGYM_V2 !== '1', 'RL Gym v2 is behind RLGYM_V2=1');

const PROJECT = 'prj_7f3a91c2';

async function signIn(browser: Browser, username: string): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto('/gym');
  await page.getByRole('link', { name: 'Sign in with Keycloak' }).click();
  await page.locator('#username').fill(username);
  const password = readFileSync('.local/demo-accounts.md', 'utf8')
    .split('\n')
    .find((l) => l.startsWith('- ' + username + ':'))!
    .split('`')[1];
  await page.locator('#password').fill(password);
  await page.locator('#kc-login').click();
  await expect(
    page.getByRole('link', { name: 'ADI Labs Forge · RL Gym Evaluation home' }),
  ).toBeVisible();
  return page;
}

test.beforeAll(async ({ request }) => {
  // Studio releases Golden KYC V8 and ADI Forge exports KYC November (idempotent stub controls).
  const studio = await request.post('http://127.0.0.1:8211/stub/bootstrap', { timeout: 240000 });
  expect(studio.ok()).toBeTruthy();
  const fixture = await studio.json();
  expect(fixture.versions['golden-kyc-openenv@v3']).toBe('qualified');
  expect(fixture.activation.state).toBe('active');
  expect(fixture.evaluators).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ id: 'golden-kyc:screening', version: 1, state: 'qualified' }),
    ]),
  );
  const forge = await request.post(`http://127.0.0.1:8212/stub/projects/${PROJECT}/export`, {
    data: {},
  });
  expect([200, 201]).toContain((await forge.json()).status);
});

test.afterEach(async ({ browser }) => {
  await Promise.all(browser.contexts().map((context) => context.close()));
});

test('entry, projects, project page, tasks and exports', async ({ browser }) => {
  const page = await signIn(browser, 'researcher');
  await expect(page).toHaveURL(/\/gym$/);
  for (const menu of ['Home', 'Projects', 'Runs', 'Admin']) {
    await expect(page.getByRole('link', { name: menu, exact: true })).toBeVisible();
  }
  await expect(page.getByRole('heading', { name: 'Leaderboard' })).toBeVisible();
  await expect(page.getByText(/No leaderboard runs yet/)).toBeVisible();
  await page.getByRole('link', { name: 'Projects', exact: true }).click();
  const row = page.getByRole('row', { name: /KYC November/ });
  await expect(row).toContainText('Project ID prj_7f3a91c2');
  await expect(row).toContainText('Golden KYC V8');
  await expect(row).toContainText('Template ID tpl_kyc_01');
  await expect(row).toContainText('kyc · golden-kyc-openenv v3 · Qualified');
  await expect(row).toContainText('40 tasks');
  await expect(row).toContainText('Ready');
  await row.getByRole('link', { name: 'KYC November' }).click();
  await expect(page.getByRole('heading', { name: 'KYC November' })).toBeVisible();
  await expect(page.getByRole('row', { name: /task-kyc-0001 · r1/ })).toBeVisible();
  await page.getByPlaceholder('Search tasks').fill('task-kyc-0013');
  await page.getByRole('link', { name: /task-kyc-0013 · r1/ }).click();
  await expect(
    page.getByRole('heading', { name: 'As the agent sees it', exact: true }),
  ).toBeVisible();
  await expect(page.getByText('Reviewer only · view audited', { exact: true })).toBeVisible();
  await page.goto(`/gym/projects/${PROJECT}/exports`);
  await expect(page.getByRole('row', { name: /exp-0001/ })).toContainText(
    '40 new · 0 superseding · 0 unchanged · 0 blocked',
  );
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-exports.png', fullPage: true });
  // To do: export received and project ready to run, opened by events.
  // "Ready to run" closes when the project's first run is admitted (run.admitted), so it shows only before any run.
  const runs = await page.request.get(
    `/api/v1/workspaces/adi-labs-research/runs?project=${PROJECT}`,
  );
  const neverRun = ((await runs.json()).data.items as { state: string }[]).every(
    (r) => r.state === 'refused',
  );
  await page.getByRole('button', { name: /To do/ }).click();
  const novemberReady = page
    .getByRole('dialog', { name: 'To do' })
    .getByText(/^KYC November\d* ?\d+ ready tasks/);
  if (neverRun) {
    await expect(page.getByRole('dialog', { name: 'To do' })).toContainText('Ready to run');
  } else {
    await expect(novemberReady).toHaveCount(0);
  }
  await expect(page.getByRole('dialog', { name: 'To do' })).toContainText('Import / Export');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'To do' })).toHaveCount(0);
});

test('override needs a second binding approver', async ({ browser }) => {
  const researcher = await signIn(browser, 'researcher');
  await researcher.goto(`/gym/projects/${PROJECT}/selection-rules`);
  await expect(
    researcher.getByText('Would bind now: golden-kyc-openenv v3 · Qualified'),
  ).toBeVisible();
  await expect(researcher.getByText('20 criteria', { exact: false })).toBeVisible();
  const rule = researcher.getByLabel('New rule');
  const pinV2 = await rule
    .locator('option', { hasText: 'Pinned · golden-kyc-openenv v2' })
    .getAttribute('value');
  await rule.selectOption(pinV2!);
  await researcher.getByLabel('Reason').fill('Finish a comparison on v2 before moving (e2e)');
  await researcher.getByRole('button', { name: 'Request override' }).click();
  await expect(researcher.getByText(/Override ov-\d+ requested/)).toBeVisible();
  await researcher.getByRole('link', { name: 'Review' }).first().click();
  const panel = researcher.getByRole('dialog', { name: /Review override/ });
  await expect(panel).toContainText('the requester cannot decide');
  await expect(panel.getByRole('button', { name: 'Approve' })).toBeDisabled();
  await researcher.screenshot({
    path: 'artifacts/test-runs/rlgym-v2-review-requester.png',
    fullPage: true,
  });

  const approver = await signIn(browser, 'admin-1');
  await approver.getByRole('button', { name: /To do/ }).click();
  await expect(approver.getByRole('dialog', { name: 'To do' })).toContainText(
    'Override waiting for approval',
  );
  await approver.getByRole('link', { name: 'Approve or reject' }).first().click();
  const review = approver.getByRole('dialog', { name: /Review override/ });
  await expect(review).toContainText('Same seed family');
  await review.getByRole('button', { name: 'Approve' }).click();
  await expect(approver.getByText('Rule: Pinned · golden-kyc-openenv v2')).toBeVisible();
  await expect(approver.getByText('template rule: Same data · kyc_cases-20261119')).toBeVisible();
  await approver.getByRole('button', { name: 'Remove override' }).click();
  await expect(approver.getByText('Rule: Same data · kyc_cases-20261119')).toBeVisible();
  await expect(
    approver.getByText('Would bind now: golden-kyc-openenv v3 · Qualified'),
  ).toBeVisible();
});

test('admin environments, evaluators and templates', async ({ browser }) => {
  const page = await signIn(browser, 'admin-2');
  await page.goto('/gym/admin/environments');
  await expect(
    page.getByRole('row', { name: /golden-kyc-openenv Studio release rel-0431/ }),
  ).toContainText('400 cases');
  await expect(page.getByRole('row', { name: /golden-kyc-openenv.*v2/ })).toContainText('20 cases');
  await page.goto('/gym/admin/environments/golden-kyc-openenv@v3');
  await expect(page.getByText('state_cleared')).toBeVisible();
  await expect(page.getByText('Dataset kyc_cases', { exact: false })).toBeVisible();
  await page.goto('/gym/admin/evaluators');
  await page.getByPlaceholder('Search configurations').fill('golden-kyc:screening');
  await expect(page.getByRole('row', { name: /golden-kyc:screening · v1/ })).toContainText(
    'Qualified',
  );
  await expect(page.getByRole('row', { name: /golden-kyc:screening · v1/ })).toContainText(
    'allowed ✓',
  );
  // D-197: three tabs, Eval configurations first and selected by default; the tab is kept in the URL.
  const sections = page.getByRole('navigation', { name: 'Evaluator sections' });
  await expect(sections.getByRole('link')).toHaveText([
    'Eval configurations',
    'Framework versions',
    'Plugins',
  ]);
  await expect(sections.getByRole('link', { name: 'Eval configurations' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await sections.getByRole('link', { name: 'Framework versions' }).click();
  await expect(page).toHaveURL(/tab=frameworks/);
  await expect(page.getByRole('row', { name: /Sandboxed Python/ }).first()).toBeVisible();
  await expect(page.getByText(/Showing \d+–\d+ of \d+/).first()).toBeVisible();
  await page.reload();
  await expect(sections.getByRole('link', { name: 'Framework versions' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await sections.getByRole('link', { name: 'Plugins' }).click();
  await expect(page.getByRole('button', { name: 'Install plug-in version…' })).toBeVisible();
  await sections.getByRole('link', { name: 'Eval configurations' }).click();
  await page.getByPlaceholder('Search configurations').fill('golden-kyc:screening');
  await page.getByRole('link', { name: 'golden-kyc:screening · v1' }).click();
  await expect(page.getByText('Studio S7 binding', { exact: false })).toBeVisible();
  await page.goto('/gym/admin/templates');
  await expect(page.getByRole('row', { name: /Golden KYC V8/ })).toContainText('Active');
  await page.getByRole('link', { name: 'Golden KYC V8' }).click();
  await expect(page.getByText('Known-case tests passed (20 of 20)')).toBeVisible();
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-template.png', fullPage: true });
});

test('outsider is not in the workspace', async ({ browser }) => {
  const page = await signIn(browser, 'outsider');
  await expect(page.getByText('Workspace isolation-control', { exact: false })).toBeVisible();
  const res = await page.request.get('/api/v1/workspaces/adi-labs-research/projects');
  expect(res.status()).toBe(403);
  expect((await res.json()).error.code).toBe('TENANT_SCOPE_VIOLATION');
});

test('models, model sets and keys use the controlled mock locally', async ({ browser }) => {
  const page = await signIn(browser, 'admin-1');
  await page.getByRole('link', { name: 'Admin', exact: true }).click();
  const row = page.getByRole('row', { name: /Mock agent · diligent/ });
  await expect(row).toContainText('Controlled mock (local)');
  await row.getByRole('button', { name: 'Test now' }).click();
  await expect(page.getByText(/Mock agent · diligent \(synthetic\) v1: ok/)).toBeVisible();
  await expect(page.getByRole('row', { name: /Mock agent · diligent/ })).toContainText('Ready');
  await page.getByRole('link', { name: 'Model sets' }).click();
  await expect(page.getByRole('row', { name: /KYC line-up \(mock\)/ })).toContainText(
    'Mock agent · erratic (synthetic) v1',
  );
  await page.getByRole('link', { name: 'Keys', exact: true }).click();
  await expect(page.getByRole('row', { name: /Controlled mock/ })).toContainText('••••mock');
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-keys.png', fullPage: true });
});

test('short data plan: request more data, lower one cell, save the suite', async ({ browser }) => {
  const page = await signIn(browser, 'researcher');
  await page.goto(`/gym/projects/${PROJECT}/suites`);
  const suite = page.getByRole('row', { name: /KYC November default/ });
  await expect(suite.getByRole('link', { name: /^v\d+$/ })).toBeVisible();
  await suite
    .getByRole('link', { name: /^Draft v\d+$/ })
    .or(suite.getByRole('button', { name: 'New suite version', exact: true }))
    .click();
  await expect(page.locator('summary').filter({ hasText: 'Can this suite run?' })).toBeVisible();
  await page.getByRole('link', { name: '2 Data plan' }).click();
  await page.getByLabel('Sample size (cases per run, per model and attempt)').fill('400');
  await page.getByPlaceholder('Search families').fill('minor_without_tin');
  await page.getByLabel('At least N cases of minor_without_tin', { exact: true }).fill('40');
  // A fresh sampling seed makes this suite version new on every run, so the test can repeat on the same database.
  await page.getByRole('button', { name: 'New set', exact: true }).click();
  await page.getByRole('button', { name: 'Apply data plan' }).click();
  await expect(page.getByText('the plan asks for 40; the data has 33')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save suite version' })).toBeDisabled();
  await page.getByRole('button', { name: 'Send to Studio inbox (more data)' }).click();
  const form = page.getByRole('dialog', { name: 'Send to Studio inbox (more data)' });
  for (const box of await form.locator('textarea').all()) {
    await box.fill('More synthetic applications of this kind, same rules, varied states (e2e)');
  }
  await form.getByRole('button', { name: 'Send to Studio inbox' }).click();
  await expect(page.getByText(/More-data item .* queued/)).toBeVisible();
  const save = page.getByRole('button', { name: 'Save suite version' });
  await expect(save, 'Studio request should resolve the draft shortage').toBeEnabled();

  // Return the sample to its normal size so only the explicit edge quota needs lowering.
  await page.getByLabel('Sample size (cases per run, per model and attempt)').fill('40');
  await page.getByRole('button', { name: 'New set', exact: true }).click();
  await page.getByRole('button', { name: 'Apply data plan' }).click();
  await expect(save, 'The new plan should have an unresolved shortage').toBeDisabled();
  const shortCell = page
    .locator('.check')
    .filter({ hasText: 'edge:minor_without_tin: the plan asks for 40; the data has 33' });
  const lower = shortCell.getByRole('button', { name: 'Lower to what exists', exact: true });
  await expect(lower, 'Expected the exact unresolved 40/33 edge quota').toBeVisible();
  await lower.click();
  const edge = page.getByRole('row').filter({
    has: page.getByLabel('At least N cases of minor_without_tin', { exact: true }),
  });
  await expect(edge.getByText('33 / 33', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save suite version' })).toBeEnabled();
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-suite-short.png', fullPage: true });
  await page.getByRole('button', { name: 'Save suite version' }).click();
  await expect(page.getByText(/Saved as kyc-november-default-v\d+/)).toBeVisible();
  await page.getByRole('button', { name: /To do/ }).click();
  await expect(page.getByRole('dialog', { name: 'To do' })).toContainText('Studio inbox');
});

test('new run: admission checklist, start, episodes run in the local container, scores', async ({
  browser,
}) => {
  test.setTimeout(420000);
  const page = await signIn(browser, 'researcher');
  await page.goto(`/gym/runs/new?project=${PROJECT}`);
  await expect(page.getByRole('heading', { name: 'Admission checklist' })).toBeVisible();
  await page.getByLabel('Suite').selectOption({ label: 'KYC November default · v1' });
  await page.getByRole('combobox', { name: 'Model set', exact: true }).selectOption('custom');
  for (const model of ['diligent', 'erratic', 'skips screening']) {
    await page.getByRole('checkbox', { name: new RegExp(`^Mock agent · ${model} `) }).check();
  }
  await page.getByLabel('Budget cap (USD)').fill('0.5');
  await expect(page.getByText(/BUDGET_EXCEEDED: projected \$1\.2/)).toBeVisible();
  const raisedBudget = page.waitForResponse(
    (response) =>
      response.url().endsWith('/runs/admission-check') &&
      response.request().method() === 'POST' &&
      Number(response.request().postDataJSON()?.budget_usd) === 5,
    { timeout: 30000 },
  );
  await page.getByLabel('Budget cap (USD)').fill('5');
  const checked = await raisedBudget;
  expect(checked.ok(), `$5 admission check returned HTTP ${checked.status()}`).toBeTruthy();
  const { data: checklist } = await checked.json();
  const blockers = checklist.items
    .filter((item: { ok: boolean }) => !item.ok)
    .map((item: { key: string; label: string; detail?: string }) =>
      [item.key, item.label, item.detail].filter(Boolean).join(' · '),
    );
  expect(blockers, 'The exact $5 fixture plan must pass every admission gate').toEqual([]);
  expect(checklist.passed).toBe(true);
  await expect(page.getByText('Passed', { exact: true })).toBeVisible({ timeout: 30000 });
  await expect(page.getByText(/120 episodes · projected/)).toBeVisible();
  await expect(page.getByText(/not model performance/).first()).toBeVisible();
  await expect(page.getByText(/agent model\(s\) are mocks, not live/)).toBeVisible();
  await expect(
    page.getByRole('checkbox', { name: /Count this run on the leaderboard/ }),
  ).toBeDisabled();
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-new-run.png', fullPage: true });
  const admission = page.waitForResponse(
    (response) => response.url().endsWith('/runs') && response.request().method() === 'POST',
    { timeout: 120000 },
  );
  await page.getByRole('button', { name: 'Start run' }).click();
  const admitted = await admission;
  expect(admitted.ok(), 'Start should admit the exact controlled-mock plan').toBeTruthy();
  await expect(page).toHaveURL(/\/gym\/runs\/run-\d{4}$/, { timeout: 15000 });
  await expect(page.getByRole('heading', { name: /Completed/ })).toBeVisible({ timeout: 360000 });
  const manifestSummary = page.locator('summary').filter({
    hasText: /^What this run used \(suite, environment, evaluators, data, models\)$/,
  });
  const manifest = page.locator('details').filter({ has: manifestSummary });
  await manifestSummary.click();
  await expect(manifest.getByText(/golden-kyc-openenv v3 · Follow project rules/)).toBeVisible();
  await expect(manifest.getByText(/rlgym-local\/golden-kyc-openenv:v3-/)).toBeVisible();
  await expect(page.getByText('Finished 120', { exact: true })).toBeVisible();
  await expect(page.getByText(/40 scored/)).toHaveCount(3);
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-run-overview.png', fullPage: true });
  await page.getByRole('link', { name: 'Episodes', exact: true }).click();
  await expect(page.getByText('Showing 1–10 of 120 episodes')).toBeVisible();
  await page.getByLabel('Verdict').selectOption('failed');
  await expect(page.getByText(/Showing 1–\d+ of \d+ episodes/)).toBeVisible();
  await page.getByRole('link', { name: 'Report', exact: true }).click();
  await expect(page.getByRole('navigation', { name: 'Report views' })).toBeVisible();
  await page.goto('/gym/runs?state=completed');
  await expect(page.getByRole('row', { name: /KYC November/ }).first()).toContainText('Completed');
});

test('a viewer sees runs but cannot start one', async ({ browser }) => {
  const page = await signIn(browser, 'sales');
  await page.goto(`/gym/runs/new?project=${PROJECT}`);
  await expect(page.getByText('Viewers cannot start runs.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start run' })).toBeDisabled();
});

test('REQ-RP2 report: five views, drill-downs, diagnosis and PDF export', async ({ browser }) => {
  test.setTimeout(240000);
  const page = await signIn(browser, 'researcher');
  const runs = await page.request.get('/api/v1/workspaces/adi-labs-research/runs?state=completed');
  const run = ((await runs.json()).data.items as { id: string }[])[0];
  test.skip(!run, 'needs a completed run (the new-run test makes one)');
  await page.goto('/gym/runs?state=completed');
  await page
    .getByRole('row', { name: new RegExp(run.id) })
    .getByRole('link', { name: 'Report' })
    .click();
  await expect(page).toHaveURL(new RegExp(`/gym/runs/${run.id}/report$`));
  await expect(page.getByText(/Matched cohort: \d+ cases/)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Capability profile' })).toBeVisible();
  await expect(page.getByText('PASSED').first()).toBeVisible();
  await page.screenshot({
    path: 'artifacts/test-runs/rlgym-v2-report-overview.png',
    fullPage: true,
  });
  for (const view of [
    'Task results',
    'Agent performance',
    'Failures & evidence',
    'Trust & Safety',
  ]) {
    await page
      .getByRole('navigation', { name: 'Report views' })
      .getByRole('link', { name: view })
      .click();
    await expect(page.getByRole('link', { name: view, exact: true })).toHaveAttribute(
      'aria-current',
      'page',
    );
  }
  await expect(
    page.getByText(/Trust & Safety was off for this run|approved attack prompts/),
  ).toBeVisible();
  await page.getByRole('link', { name: 'Failures & evidence' }).click();
  await expect(page.getByRole('heading', { name: 'Failures by likely cause' })).toBeVisible();
  await page.screenshot({
    path: 'artifacts/test-runs/rlgym-v2-report-failures.png',
    fullPage: true,
  });
  await page.getByRole('link', { name: 'Diagnose' }).first().click();
  await expect(
    page.getByRole('heading', { name: 'Stage 1 · Sealed automated score' }),
  ).toBeVisible();
  await page.getByLabel('Attributed to').selectOption('agent');
  await page.getByLabel('Strength of evidence').selectOption('strong');
  await page.getByLabel('K3 Agent output and state').check();
  await page
    .getByLabel('Why this evidence supports the finding')
    .fill('The agent skipped a required check (e2e).');
  await page.getByRole('button', { name: 'Save diagnosis' }).click();
  await expect(page.getByRole('button', { name: 'Saved' })).toBeVisible();
  await page.getByRole('link', { name: 'Report', exact: true }).first().click();
  await page.getByRole('link', { name: 'Risk & escalation summary' }).click();
  await expect(page.getByRole('cell', { name: /Possible screening match/ })).toBeVisible();
  await page.goto(`/gym/runs/${run.id}/report`);
  await page.getByRole('link', { name: 'Export PDF' }).click();
  await expect(page.getByRole('heading', { name: 'Report exports', exact: true })).toBeVisible();
  await expect(
    page.getByRole('listitem').filter({ hasText: 'Standard report · done' }).first(),
  ).toBeVisible({
    timeout: 60000,
  });
  await expect(page.getByTitle('Report PDF', { exact: true })).toBeVisible();
  const downloadLink = page.getByRole('link', { name: 'Download PDF', exact: true });
  const reportUrl = new URL(await downloadLink.evaluate((link: HTMLAnchorElement) => link.href));
  expect(reportUrl.origin).toBe(new URL(page.url()).origin);
  expect(reportUrl.pathname).toMatch(new RegExp(`/runs/${run.id}/report/pdf/\\d+$`));
  const revision = reportUrl.pathname.split('/').at(-1);
  const filename = `report-${run.id}-r${revision}.pdf`;
  const response = await page.request.get(reportUrl.href);
  expect(response.ok(), `Report PDF returned HTTP ${response.status()}`).toBeTruthy();
  expect(response.headers()['content-type']).toBe('application/pdf');
  expect(response.headers()['content-disposition']).toBe(`attachment; filename="${filename}"`);
  const responseBytes = await response.body();
  expect(responseBytes.subarray(0, 5).toString('ascii')).toBe('%PDF-');

  // Headless Chromium can emit an unrelated download from the preview iframe's blob URL.
  const download = page.waitForEvent('download', {
    predicate: (candidate) => candidate.url() === reportUrl.href,
    timeout: 15000,
  });
  await downloadLink.click();
  const pdf = await download;
  expect(pdf.suggestedFilename()).toBe(filename);
  const path = await pdf.path();
  expect(path).not.toBeNull();
  expect(readFileSync(path!).equals(responseBytes), 'Download must match the pinned HTTP PDF').toBe(
    true,
  );
  const reportBase = `/api/v1/workspaces/adi-labs-research/runs/${run.id}/report`;
  const [currentView, index] = await Promise.all([
    page.request.get(`${reportBase}/benchmark?render_scope=summary`),
    page.request.get(reportBase),
  ]);
  expect(currentView.ok()).toBeTruthy();
  expect(index.ok()).toBeTruthy();
  const viewSha = (await currentView.json()).data.view_sha256;
  expect(viewSha).toMatch(/^[a-f0-9]{64}$/);
  const receipt = (await index.json()).data.renders.find(
    (render: { revision: number }) => render.revision === Number(revision),
  );
  expect(receipt?.view_sha256).toMatch(/^[a-f0-9]{64}$/);
  // The initial download may precede the diagnosis above. Its immutable receipt remains valid.
  // A new render must pin the current API view for the same scope.
  const csrf = (await page.context().cookies()).find(
    (cookie) => cookie.name === 'anvil_csrf',
  )?.value;
  expect(csrf).toBeTruthy();
  const fresh = await page.request.post(`${reportBase}/pdf`, {
    data: { scope: 'summary' },
    headers: {
      Origin: new URL(page.url()).origin,
      'X-CSRF-Token': csrf!,
      'Idempotency-Key': randomUUID(),
    },
  });
  expect(fresh.ok(), `Fresh PDF returned HTTP ${fresh.status()}`).toBeTruthy();
  expect((await fresh.json()).data.view_sha256).toBe(viewSha);
  expect(receipt?.pdf_sha256).toBe(createHash('sha256').update(responseBytes).digest('hex'));
  const document = JSON.parse(
    execFileSync(
      'services/backend/.venv/bin/python',
      [
        '-c',
        'import json, sys; from pypdf import PdfReader; pages = PdfReader(sys.argv[1]).pages; print(json.dumps({"sizes": [[round(float(p.mediabox.width)), round(float(p.mediabox.height))] for p in pages], "text": " ".join(p.extract_text() for p in pages)}))',
        path!,
      ],
      { encoding: 'utf8' },
    ),
  );
  expect(document.sizes.length).toBeGreaterThan(0);
  expect(document.text.replace(/\s/g, '')).toContain(receipt.view_sha256);
  const headings = [
    'Executive summary',
    'Unified scorecard',
    ...['1', '2', '3', '4', '5', '6A', '6B', '7'].map((id) => `Figure ${id}.`),
    'Use-case comparison',
  ];
  let previous = -1;
  for (const heading of headings) {
    const position = document.text.indexOf(heading);
    expect(position, `PDF must include ${heading} in order`).toBeGreaterThan(previous);
    previous = position;
  }
  for (const [width, height] of document.sizes) {
    expect(Math.abs(width - 595)).toBeLessThanOrEqual(2);
    expect(Math.abs(height - 842)).toBeLessThanOrEqual(2);
  }
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-report-pdf.png', fullPage: true });
});

test('episode viewer and SME review through the ADI Forge stub', async ({ browser }) => {
  test.setTimeout(240000);
  const page = await signIn(browser, 'researcher');
  const runs = await page.request.get('/api/v1/workspaces/adi-labs-research/runs?state=completed');
  const run = ((await runs.json()).data.items as { id: string; project_id: string }[]).find(
    (r) => r.project_id === PROJECT,
  );
  test.skip(!run, 'needs a completed KYC November run (the new-run test makes one)');
  await page.goto(`/gym/runs/${run!.id}/episodes`);
  await page.getByRole('link', { name: new RegExp(`${run!.id}-e0001`) }).click();
  await expect(page.getByRole('heading', { name: 'Path taken' })).toBeVisible();
  await page.getByText(/^Timeline \(\d+ steps\)/).click(); // collapsed since the UI pass (standard 3a.4)
  await page.getByRole('button', { name: /^screening/ }).click();
  await expect(page.getByText('golden-kyc:screening v')).toBeVisible();
  await page.screenshot({
    path: 'artifacts/test-runs/rlgym-v2-episode-viewer.png',
    fullPage: true,
  });
  await page.goto(`/gym/runs/${run!.id}/sme`);
  await page.getByLabel('Failed only').uncheck();
  const boxes = page.getByRole('checkbox', { name: /^Include / });
  await boxes.nth(0).check();
  await boxes.nth(1).check();
  await page.getByRole('button', { name: 'Send 2 to SME review' }).click();
  await expect(page.getByText(/Batch smr-\d+ · 2 items/).first()).toBeVisible();
  await expect(page.getByText(/Authoring rr-\d+/).first()).toBeVisible({ timeout: 30000 });
  const view = await page.request.get(
    `/api/v1/workspaces/adi-labs-research/runs/${run!.id}/sme-review`,
  );
  const batch = (await view.json()).data.batches[0];
  const decide = await page.request.post(
    `http://127.0.0.1:8212/stub/projects/${PROJECT}/sme-decisions/${batch.id}`,
    {
      data: {
        decisions: batch.items.map((i: { id: string }, n: number) => ({
          item_id: i.id,
          decision: n === 0 ? 'agent_failure' : 'environment_wrong',
          rationale: 'Decided in the ADI Forge stub (e2e)',
          decided_by: 'SME (ADI Forge stub)',
        })),
      },
    },
  );
  expect((await decide.json()).status).toBe(200);
  await page.reload();
  await expect(page.getByText('Agent failure confirmed').first()).toBeVisible();
  await expect(page.getByText(/automated → reviewed/).first()).toBeVisible();
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-sme-review.png', fullPage: true });
  await page.goto(`/gym/runs/${run!.id}/report`);
  await expect(page.getByText(/2 of 2 decided by SMEs in Authoring/)).toBeVisible();
});

test('synthetic runs stay off the leaderboard and an admin invites and removes a viewer', async ({
  browser,
}) => {
  const page = await signIn(browser, 'admin-1');
  await page.goto(`/gym?project=${PROJECT}`);
  await expect(page.getByRole('heading', { name: 'Leaderboard' })).toBeVisible();
  await expect(page.getByText(/No leaderboard runs yet/)).toBeVisible();
  await expect(page.getByRole('row', { name: /Mock agent · diligent/ })).toHaveCount(0);
  await page.screenshot({ path: 'artifacts/test-runs/rlgym-v2-leaderboard.png', fullPage: true });
  await page.goto('/gym/admin/users');
  await page.getByRole('button', { name: 'Invite user' }).click();
  const dialog = page.getByRole('dialog', { name: 'Invite user' });
  const username = `e2e-${Date.now().toString(36)}`;
  await dialog.getByLabel('Username').fill(username);
  await dialog.getByLabel('Email').fill(`${username}@anvil.invalid`);
  await dialog.getByLabel('Full name').fill('E2E Invitee');
  await dialog.getByRole('button', { name: 'Invite', exact: true }).click();
  await expect(dialog.getByText('Temporary password:')).toBeVisible();
  await dialog.getByRole('button', { name: 'Done' }).click();
  const row = page.getByRole('row', { name: new RegExp(`${username}@anvil.invalid`) });
  await expect(row).toContainText('Viewer');
  page.once('dialog', (d) => d.accept());
  await row.getByRole('button', { name: 'Remove access' }).click();
  await expect(row).toContainText('removed');
});

test('leaderboard renders an eligible ranked cohort response', async ({ browser }) => {
  const page = await signIn(browser, 'researcher');
  const cohort = { key: 'browser-fixture', label: 'Synthetic browser cohort', runs: 1 };
  // Exercise the ranked presentation without persisting a mock as a leaderboard-eligible run.
  await page.route(`**/projects/${PROJECT}/leaderboard`, (route) =>
    route.fulfill({
      json: {
        data: {
          run: { id: 'fixture-run', name: 'Synthetic leaderboard response' },
          cohort,
          cohorts: [cohort],
          rows: [
            {
              system_id: 'fixture-model-a',
              rank: 1,
              model: 'Ranked model fixture',
              score: 85,
              gate: 'PASSED',
              gate_notes: [],
              executed_cells: 40,
              unresolved: 0,
            },
          ],
        },
      },
    }),
  );
  await page.goto(`/gym?project=${PROJECT}`);
  await expect(page.getByLabel('Cohort')).toHaveValue(cohort.key);
  const ranked = page.getByRole('row', { name: /Ranked model fixture/ });
  await expect(ranked.getByRole('cell', { name: '1', exact: true })).toBeVisible();
  await expect(ranked).toContainText('PASSED');
});
