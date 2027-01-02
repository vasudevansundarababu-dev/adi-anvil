import { expect, test } from '@playwright/test';

const project = 'project-fixture';
const task = 'task-fixture';
const dataset = 'dataset-fixture';
const suite = { id: 'suite-fixture', version: 2 };
const workspace = { id: 'workspace-fixture', slug: 'fixture', name: 'Fixture', profile: 'admin' };
const person = { id: 'user-fixture', name: 'Fixture user', profile: 'admin' };
const workspacePath = '/api/v1/workspaces/fixture';
const projectPath = `${workspacePath}/projects/${project}`;

test('Task and Rules are read-only, and Run creates a named suite and starts a named run', async ({
  page,
}) => {
  const projectView = {
    project_id: project,
    name: 'Project fixture',
    state: 'blocked',
    mode: 'single_agent',
    template_id: 'template-fixture',
    template_version: 4,
    environments: [],
    config: { v4_arrival: true },
  };
  const taskView = { id: 'task-import-fixture', task_id: task, revision: 3, state: 'ready' };
  const pins = {
    project: { id: project },
    tasks: [{ task_id: task, revision: 3 }],
    environment: { id: 'environment-fixture', version: 1 },
    dataset: { id: dataset, version: 4 },
    'scoring profile': { id: 'default', version: 1 },
  };
  let saved = false;
  let runSuite: string | undefined;
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const respond = (data: unknown, status = 200) => route.fulfill({ json: { data }, status });
    switch (url.pathname) {
      case '/api/v1/rlgym/me':
        return respond({ ...person, workspaces: [workspace] });
      case `${workspacePath}/home`:
        return respond({ me: person, workspace, todo_count: 0 });
      case `${workspacePath}/todo`:
        return respond({ count: 0 });
      case `${workspacePath}/systems`:
        return respond({ items: [] });
      case projectPath:
        return respond(projectView);
      case `${projectPath}/tasks`:
        return respond({ items: [taskView] });
      case `${projectPath}/tasks/${task}`:
        expect(url.searchParams.get('revision')).toBe('3');
        return respond({
          task: taskView,
          project: projectView,
          private: { submission: { title: 'Approved task title' } },
          procedure: {
            steps: [{ name: 'Read submission', result_kind: 'finding' }],
            layers: [['Read submission']],
            reviews: [],
            safety_gates: [],
            unplaced: [],
            decisions: [],
            case_kinds: [],
          },
        });
      case `${projectPath}/zen-grading`:
        return respond({
          rule_status: {
            received: 2,
            executed: 1,
            failures: [{ rule: 'FAILED-RULE', reason: 'Fixture reason' }],
          },
        });
      case `${projectPath}/dataset-versions`:
        return respond([{ id: dataset, version: 4, document: { case_set_name: 'Fixture data', cases: [{}, {}, {}] } }]);
      case `${projectPath}/dataset-suite`:
        return respond({
          library_graded: true,
          parts: {
            ...Object.fromEntries(
              Object.entries(pins).map(([name, pin]) => [
                name,
                {
                  pin,
                  ready: name !== 'dataset' || url.searchParams.get('dataset_id') === dataset,
                },
              ]),
            ),
            'Trust & Safety': { ready: true, pin: null },
          },
          versions: saved ? [{ ...suite, document: pins }] : [],
          safety: { enabled: false, revision: 0 },
        });
      case `${projectPath}/dataset-suite/${dataset}`:
        expect(request.method()).toBe('POST');
        expect(request.postDataJSON()).toEqual({ expected_revision: 0, name: 'Fixture suite' });
        saved = true;
        return respond(suite, 201);
      case `${projectPath}/suite-runs`:
        return respond({ runs: [], suites: saved ? [suite] : [] });
      case `${projectPath}/suite-runs/choices`:
        return respond({
          suites: saved ? [{ id: suite.id, version: 2, name: 'Fixture suite', dataset_name: 'Fixture data',
            dataset_version: 4, environment_name: 'environment-fixture v1', cases: 3, case_kinds: ['adult'],
            trust_and_safety: 'Not included in this suite', trust_and_safety_included: false }] : [],
          max_attempts: 9,
          max_parallel: 4,
          parallel_step: 5,
          mock_models: [{ key: 'mock:scripted', label: 'Mock model · scripted (synthetic)',
            mock: { mode: 'scripted' } }],
          live_models: [],
        });
      case `${projectPath}/suite-runs/set-preview`:
        expect(request.postDataJSON()).toEqual({ suite_version_id: suite.id, attempts: 2, parallel: 1,
          models: [{ mock: { mode: 'scripted' } }] });
        return respond({ suite_version_id: suite.id, attempts: 2, price_limit_usd: null, total_max_usd: '0.00',
          paid: false, trust_and_safety: 'Not included in this suite', blockers: [], confirm: 'c'.repeat(64),
          models: [{ key: 'mock:scripted', label: 'Mock model · scripted (synthetic)', paid: false,
            episodes: { cases: 3, safety: 0, total: 3 }, judge: { used: false, label: 'Mock judge (no spend)' },
            estimate: { agent_max_usd: '0.00', judge_max_usd: '0.00', total_max_usd: '0.00', basis: '' } }] });
      case `${projectPath}/suite-runs/set`:
        runSuite = request.postDataJSON().suite_version_id;
        expect(request.postDataJSON().confirm).toBe('c'.repeat(64));
        expect(request.postDataJSON().name).toBe('Fixture run');
        return respond({ run_set: { id: 'set' }, runs: [{ id: 'run-fixture', number: 1 }] }, 201);
      default:
        return route.fulfill({ status: 404, json: { error: { message: url.pathname } } });
    }
  });

  await page.goto(`/gym/projects/${project}`);
  const sections = page.getByRole('navigation', { name: 'Sections' });
  await expect(page.getByText('2 rules received, 1 compiled and executed, 1 failed')).toBeVisible();
  const ruleNotebook = page.getByRole('link', { name: 'Open Rule notebook' });
  const configured = process.env.NEXT_PUBLIC_RULE_NOTEBOOK_URL;
  if (configured) {
    const destination = new URL(configured.replaceAll('{rule}', ''));
    await expect(ruleNotebook).toHaveAttribute(
      'href',
      configured.includes('{rule}') ? destination.origin : destination.href,
    );
  } else {
    await expect(page.getByText('Rule notebook link is unavailable.')).toBeVisible();
  }
  await expect(page.getByText('FAILED-RULE')).toHaveCount(0);
  await expect(page.getByRole('combobox')).toHaveCount(0);

  await sections.getByRole('link', { name: 'Task', exact: true }).click();
  await expect(sections.getByRole('link', { name: 'Task', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await page.getByRole('link', { name: `${task} · r3` }).click();
  await expect(page.getByRole('button', { name: 'Step: Read submission' })).toBeVisible();
  await sections.getByRole('link', { name: 'JSON' }).click();
  await expect(page.getByText('Approved task title', { exact: false })).toBeVisible();

  await page.getByRole('link', { name: 'Back to Project fixture' }).click();
  await sections.getByRole('link', { name: 'Run', exact: true }).click();
  const views = page.getByRole('navigation', { name: 'Run views' });
  for (const view of ['Suite', 'Run', 'Result', 'SME review']) {
    await expect(views.getByRole('link', { name: view, exact: true })).toBeVisible();
  }
  await page.getByRole('button', { name: 'Create new suite' }).click();
  const create = page.getByRole('button', { name: 'Create suite', exact: true });
  await expect(create).toBeDisabled();
  await page.getByLabel('Suite name', { exact: true }).fill('Fixture suite');
  await page.getByLabel('Data set', { exact: true }).selectOption(dataset);
  await expect(create).toBeEnabled();
  await create.click();
  const suites = page.getByRole('region', { name: 'Suites' });
  await expect(suites.getByText('Fixture suite', { exact: true }).first()).toBeVisible();
  await expect(suites.getByText('environment-fixture v1', { exact: true }).first()).toBeVisible();

  await views.getByRole('link', { name: 'Run', exact: true }).click();
  await page.getByLabel('Suite', { exact: true }).selectOption(suite.id);
  await page.getByLabel('Run name', { exact: true }).fill('Fixture run');
  await page.getByLabel('Number of attempts', { exact: true }).fill('2');
  await page.getByLabel('Choose Mock model · scripted (synthetic)').first().check();
  await expect(page.getByText('Estimated cost of the run:')).toBeVisible();
  await page.getByRole('button', { name: 'Start run', exact: true }).click();
  await expect.poll(() => runSuite).toBe(suite.id);
});
