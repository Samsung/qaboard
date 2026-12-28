// The Runs page: a project's runs across commits, by experiment, their curves on the same plots, driven by the
// table, and a run opened in place. Against a mocked API (fixtures/runs.js).
import { test, expect } from './fixtures/test';
import { make_runs, mockRunsApi, project } from './fixtures/runs.js';

const errors = [];
test.beforeEach(async ({ page }) => {
  errors.length = 0;
  page.on('console', msg => msg.type() === 'error' && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
});
test.afterEach(() => {
  expect(errors, 'errors in the browser console').toEqual([]);
});

const plot = (page, title) => page.getByTestId('runs-plots').locator('.js-plotly-plot').filter({ has: page.locator('.gtitle', { hasText: title }) });

test('experiments as a tree, their runs across commits, the table driving the plots', async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}/runs`);
  // the sidebar has the page, the tree every experiment
  await expect(page.getByRole('navigation', { name: 'Navigation' }).getByText('Runs', { exact: true })).toBeVisible();
  const tree = page.getByRole('navigation', { name: 'Experiments' });
  await expect(tree.getByRole('link', { name: 'detector' })).toBeVisible();
  await expect(page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run')).toHaveCount(17);

  // a level: its runs and those under it
  await tree.getByRole('button', { name: 'Unfold detector' }).click();
  await tree.getByRole('link', { name: 'lr-sweep' }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/runs/detector/lr-sweep$`));
  const rows = page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run');
  await expect(rows).toHaveCount(11);
  const loss = plot(page, 'val/loss');
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(11);

  // the eye hides a run from the plots
  await page.getByRole('button', { name: 'Hide lr=0.0001 · seed=0 · batch_size=64 in the plots' }).or(page.getByRole('button', { name: /^Hide lr=0.0001/ })).first().click();
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(10);
  await expect(page).toHaveURL(/hidden=/);

  // selecting rows plots only them
  // the address changes, then the page: check() would look too soon. Blueprint's indicator covers the input.
  for (const name of [/^Select lr=0.01 /, /^Select lr=0.003 /]) {
    await page.getByRole('checkbox', { name }).click({ force: true });
    await expect(page.getByRole('checkbox', { name })).toBeChecked();
  }
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(2);
  await expect(page.getByTestId('runs-plots').getByText('2 runs selected, 5 series')).toBeVisible();

  // two selected runs compare: the first with the second as its reference, in a panel
  await page.getByRole('button', { name: 'Compare the 2 selected' }).click();
  const panel = page.locator('.bp6-drawer');
  await expect(panel.getByText(/^Compared with/)).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Open on the commit page' })).toHaveAttribute('href', /reference=/);
  await expect(page).toHaveURL(/vs=/);
  // Esc closes it even with the focus behind, and Back doesn't open it again
  await page.getByRole('heading', { name: 'Runs', exact: true }).click({ force: true });
  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await expect(page).not.toHaveURL(/run=/);

  // the quick filters
  await page.getByRole('button', { name: 'Only failed' }).click();
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('lr=0.01');
  // those that worked and miss their targets, with why
  await page.getByRole('button', { name: 'Only missed' }).click();
  await expect(page).toHaveURL(/status=missed/);
  await expect(rows).toHaveCount(1);
  await expect(rows.first().getByTitle(/^Misses its targets: mAP under/)).toBeVisible();
});

test("a run's checkpoints, configuration and links, without setting anything up", async ({ page }) => {
  const runs = await mockRunsApi(page);
  const run = runs.find(r => r.batch.experiment === 'detector/backbone' && r.configurations[1].backbone === 'convnext-t');
  await page.goto(`/${project}/runs/detector/backbone?run=${run.id}`);
  const panel = page.locator('.bp6-drawer');
  // the summary links the first checkpoints, the Files tab has them all, first
  await expect(panel.getByRole('link', { name: /checkpoints\/best\.pt/ })).toHaveAttribute('href', `${run.output_dir_url}/checkpoints/best.pt`);
  // the image it saved shows on its card, without a visualization in qaboard.yaml
  await expect(panel.getByRole('heading', { name: 'Pr curves' })).toBeVisible();
  await expect(panel.locator('.qiv').first()).toBeVisible();
  await panel.getByRole('tab', { name: /Files/ }).click();
  await expect(panel.getByTestId('checkpoint')).toHaveCount(8);
  await expect(panel.getByTestId('checkpoint').first()).toContainText('checkpoints/best.pt');
  await expect(panel.getByRole('button', { name: 'Download' }).first()).toHaveAttribute('download', 'best.pt');
  await expect(panel.getByRole('link', { name: 'eval/predictions.json' })).toBeVisible();
  await expect(panel.getByRole('link', { name: 'manifest.outputs.json' })).toBeVisible();

  // what it ran with: configs, then what it logged, nested with dots
  await panel.getByRole('tab', { name: 'Configuration' }).click();
  const params = panel.getByRole('table', { name: "The run's parameters" });
  await expect(params.getByRole('row', { name: /backbone convnext-t/ })).toBeVisible();
  await expect(params.getByRole('row', { name: /optimizer\.name adamw/ })).toBeVisible();
  await expect(params.getByText('badges')).toHaveCount(0);

  // its own links, then its commit's: the Integrations menu's links filled for its commit, not its webhooks
  await panel.getByRole('tab', { name: /Links/ }).click();
  await expect(panel.getByRole('button', { name: 'Model card' })).toHaveAttribute('href', `https://models.example.com/detector/runs/${run.id}`);
  await expect(panel.getByRole('button', { name: 'Model zoo' })).toHaveAttribute('href', `https://models.example.com/detector/${run.commit.id.slice(0, 8)}`);
  await expect(panel.getByRole('button', { name: "The commit's artifacts", exact: true })).toBeVisible();
  await expect(panel.getByText('Retrain')).toHaveCount(0);

  // why runs have no ids, how to group them
  await panel.getByRole('button', { name: 'How runs are named' }).click();
  await expect(page.getByText('Runs are named by what they ran')).toBeVisible();
});

test('runs grouped by a parameter: the mean and range of each group', async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}/runs/detector/lr-sweep?group_by=lr&lines=mean`);
  const loss = plot(page, 'val/loss');
  // five learning rates; the two with several seeds have a band (two traces each)
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(5 + 2 * 2);
  await expect(page.locator('tr.qa-group')).toHaveCount(5);
  await page.getByRole('radio', { name: 'Each run' }).click();
  await expect(loss.locator('.scatterlayer .trace')).toHaveCount(11);
});

test("groups' means are over every run, whatever the order", async ({ page }) => {
  await mockRunsApi(page);
  // pages of 3 runs
  let pages = 0;
  await page.route(url => url.pathname === '/api/v1/runs' && url.searchParams.has('limit'), route => {
    pages += 1;
    const url = new URL(route.request().url());
    url.searchParams.set('limit', '3');
    return route.fallback({ url: url.toString() });
  });
  const groups = page.locator('tr.qa-group');
  const means = () => groups.evaluateAll(rows => Object.fromEntries(rows.map(row =>
    [row.getAttribute('aria-label'), [...row.querySelectorAll('td.qa-number')].map(cell => cell.innerText)])));
  await page.goto(`/${project}/runs/detector/lr-sweep?group_by=lr`);
  await expect(groups).toHaveCount(5);
  await expect(page.getByRole('note')).toHaveCount(0);
  expect(pages).toBeGreaterThan(3);
  const by_date = await means();
  await page.goto(`/${project}/runs/detector/lr-sweep?group_by=lr&sort=metrics.val/loss`);
  await expect(groups).toHaveCount(5);
  await expect(page.getByRole('note')).toHaveCount(0);
  expect(await means()).toEqual(by_date);
});

test('a project opens on its runs when the CI never sent any, or as people left it', async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}`);
  await expect(page).toHaveURL(new RegExp(`/${project}/runs$`));
  // Runs comes first in the sidebar
  const items = page.getByRole('navigation', { name: 'Navigation' }).locator('.bp6-menu-item');
  await expect(items.first()).toContainText('Runs');

  // what people pick on the page is there when they come back
  await page.getByRole('combobox', { name: 'Time window' }).selectOption('7');
  await expect(page).toHaveURL(/days=7/);
  const views = page.getByRole('radiogroup', { name: 'List runs, batches or commits' });
  await views.getByRole('radio', { name: 'Commits' }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/commits\\?view=commits$`));
  await page.goto(`/${project}`);
  await expect(views.getByRole('radio', { name: 'Commits' })).toBeChecked();
  await expect(page).not.toHaveURL(/runs/);
  await views.getByRole('radio', { name: 'Runs' }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/runs\\?days=7$`));
});

test('a project whose CI sends results opens on its commits', async ({ page }) => {
  await mockRunsApi(page, { has_ci: true });
  await page.goto(`/${project}`);
  await expect(page.getByRole('radio', { name: 'Runs' })).not.toBeChecked();
  await expect(page).toHaveURL(new RegExp(`/${project}$`));
});

test('runs grouped by commit: the mean and spread of each metric, folded or not', async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}/runs/detector/lr-sweep`);
  const rows = page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run');
  await expect(rows).toHaveCount(11);
  await page.getByRole('combobox', { name: 'Group the runs by' }).selectOption('@commit');
  const groups = page.locator('tr.qa-group');
  await expect(groups.first()).toContainText(/\d+ runs/);
  await expect(groups.first()).toContainText('±');
  await expect(groups.first().getByRole('link')).toHaveAttribute('href', new RegExp(`^/${project}/commit/`));
  // every group folded: only their rows
  for (let nb = await groups.count(); nb > 0; nb--) await groups.getByRole('button', { name: /^Fold / }).first().click();
  await expect(rows).toHaveCount(0);
  await expect(page).toHaveURL(/group_by=/);
});

test('the runs between two dates, the header in view, the plots folded', async ({ page }) => {
  const runs = await mockRunsApi(page);
  await page.goto(`/${project}/runs?days=3650`);
  const rows = page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run');
  await expect(rows).toHaveCount(17);
  await expect(plot(page, 'val/loss')).toBeVisible();
  await page.getByRole('button', { name: 'Logged series' }).click();
  await expect(page.locator('.js-plotly-plot')).toHaveCount(0);

  // the table scrolls under its header, next to the runs' names
  await page.getByTestId('runs-scroll').evaluate(element => element.scrollTo(400, 200));
  await expect(page.getByRole('columnheader', { name: /^Run/ })).toBeInViewport();
  await expect(rows.nth(8).locator('td.qa-pinned')).toBeInViewport();

  const local_day = run => { const date = new Date(run.started_at); return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`; };
  const day = local_day(runs.toSorted((a, b) => a.started_at.localeCompare(b.started_at))[0]);
  await page.goto(`/${project}/runs?from=${day}&to=${day}`);
  await expect(page.getByRole('combobox', { name: 'Time window' })).toHaveValue('dates');
  await expect(page.getByRole('textbox', { name: 'First day' })).not.toHaveValue('');
  await expect(rows).toHaveCount(runs.filter(run => local_day(run) === day).length);
  // folded for good
  await expect(page.locator('.js-plotly-plot')).toHaveCount(0);
  // the CI's runs are those of the last 90 days: dates before start there
  await page.goto(`/${project}/runs?from=2020-01-01&to=${day}`);
  await page.getByText('Hide the CI').click();
  await expect(page).toHaveURL(/ci=1/);
  await expect(page).not.toHaveURL(/2020/);
  // back to the last days
  await page.getByRole('combobox', { name: 'Time window' }).selectOption('30');
  await expect(page).not.toHaveURL(/from=/);
});

test('the best run first, never one that diverged, and why a run failed', async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}/runs/detector/lr-sweep`);
  const rows = page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run');
  await expect(rows).toHaveCount(11);
  await page.getByRole('columnheader', { name: /^val\/loss/ }).getByRole('button').click();
  await expect(page).toHaveURL(/sort=metrics/);
  await expect(rows.first().locator('.qa-best').first()).toBeVisible();
  await expect(rows.last()).toContainText('diverged');
  await expect(rows.last()).toContainText('FloatingPointError: the loss is NaN');

  // it opens on its logs, and its card's button goes there too
  await rows.last().click();
  const panel = page.locator('.bp6-drawer');
  await expect(panel.getByRole('tab', { name: 'Logs' })).toHaveAttribute('aria-selected', 'true');
  await expect(panel.getByText('step 0 loss 2.4')).toBeVisible();
  await panel.getByRole('tab', { name: 'Metrics and visualizations' }).click();
  await panel.getByRole('button', { name: /^Failed: FloatingPointError/ }).click();
  await expect(panel.getByRole('tab', { name: 'Logs' })).toHaveAttribute('aria-selected', 'true');
  // the logs look for those of the runners (LSF, Kubernetes...): most runs don't have them
  const others = errors.filter(text => !/status of 404/.test(text));
  errors.splice(0, errors.length, ...others);
});

test('deleting runs: those ticked, one from its menu, an experiment', async ({ page }) => {
  const runs = await mockRunsApi(page);
  await page.goto(`/${project}/runs/detector`);
  const rows = page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run');
  await expect(rows).toHaveCount(14);
  const dialog = page.getByRole('dialog').filter({ hasText: /^Delete/ });

  // shift-click ticks the rows between: one runs (kept), two are Bob's
  // the plots above push the table down when they load
  await expect(plot(page, 'val/loss')).toBeVisible();
  const ticks = rows.getByRole('checkbox');
  const boxes = rows.locator('.bp6-checkbox .bp6-control-indicator');
  await boxes.nth(0).click();
  await expect(ticks.nth(0)).toBeChecked();
  await boxes.nth(4).click({ modifiers: ['Shift'] });
  await expect(page.getByText('5 selected', { exact: true })).toBeVisible();
  const picked = await rows.evaluateAll(rows => rows.slice(0, 5).map(row => row.getAttribute('aria-label')));
  await page.getByRole('button', { name: 'Delete 5…' }).click();
  await expect(dialog.getByText('1 run still running or waiting is kept.')).toBeVisible();
  await expect(dialog.getByText(/of them (isn't|aren't) yours/)).toBeVisible();
  await dialog.getByRole('button', { name: 'Delete 4 runs' }).click();
  await expect(rows).toHaveCount(10);
  expect(picked).toHaveLength(5);
  // only the one kept is still selected
  await expect(page.getByText('1 selected', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Clear', exact: true }).click();

  // only its files
  await rows.last().getByRole('button', { name: 'Run actions' }).click();
  await page.getByRole('menuitem', { name: 'Delete output files…' }).click();
  await dialog.getByRole('button', { name: 'Delete the files of 1 run' }).click();
  await expect(rows.last()).toContainText('files deleted');
  await expect(rows).toHaveCount(10);

  // a whole experiment: the page goes to the level above
  const tree = page.getByRole('navigation', { name: 'Experiments' });
  await tree.getByRole('button', { name: 'Unfold detector' }).click();
  await tree.getByRole('link', { name: 'backbone' }).click();
  await expect(rows).toHaveCount(3);
  await tree.getByRole('button', { name: 'Actions on detector/backbone' }).click();
  await page.getByRole('menuitem', { name: 'Delete its runs…' }).click();
  await dialog.getByRole('button', { name: 'Delete 3 runs' }).click();
  await expect(page).toHaveURL(new RegExp(`/${project}/runs/detector$`));
  await expect(rows).toHaveCount(7);
  expect(runs.some(run => run.batch.experiment === 'detector/backbone')).toBe(false);
});

test('an experiment opens on all its runs, a project on its latest', async ({ page }) => {
  const runs = await mockRunsApi(page);
  // this experiment is older than the project's window
  const old = runs.filter(run => run.batch.experiment === 'detector/lr-sweep' && !run.is_running);
  for (const run of old.slice(2)) run.started_at = run.created_date = new Date(Date.now() - 60 * 24 * 3600 * 1000).toISOString();
  await page.goto(`/${project}/runs`);
  const rows = page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run');
  await expect(rows).toHaveCount(runs.length - old.slice(2).length);
  await page.waitForLoadState('networkidle');
  await page.goto(`/${project}/runs/detector/lr-sweep`);
  await expect(rows).toHaveCount(11);
  await expect(page.getByRole('combobox', { name: 'Time window' })).toHaveValue('3650');
  // the tree counts them too
  await expect(page.getByText(/^Runs of detector\/lr-sweep and of the experiments under it, whatever their commit: 11 runs/)).toBeVisible();
  await page.screenshot({ path: test.info().outputPath('experiment.png') });
  await page.getByRole('combobox', { name: 'Time window' }).selectOption('30');
  await expect(page).toHaveURL(/days=30/);
  await expect(rows).toHaveCount(11 - old.slice(2).length);
  await page.waitForLoadState('networkidle');
});

test('runs older than the time window: how many, and a link to one', async ({ page }) => {
  const runs = await mockRunsApi(page);
  const old = runs.find(run => run.batch.experiment === 'detector/backbone');
  await page.goto(`/${project}/runs?days=1&run=${old.id}`);
  await expect(page.locator('.bp6-drawer').getByText('detector/backbone').first()).toBeVisible();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: "5 older aren't shown" }).click();
  await expect(page).toHaveURL(/days=3650/);
  await expect(page.getByRole('table', { name: 'Runs' }).locator('tbody tr.qa-run')).toHaveCount(17);
});

test("what each run's code changed: in the table, by group, and between two runs", async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}/runs/detector/lr-sweep/warmup`);
  const table = page.getByRole('table', { name: 'Runs' });
  const rows = table.locator('tbody tr.qa-run');
  await expect(rows).toHaveCount(2);
  // the same number of lines, not the same edit: the patch's id says it
  await expect(rows.filter({ hasText: 'warmup=500' })).toContainText('train.py +1 −1, 1 more file · aaaa500');
  await expect(rows.filter({ hasText: 'warmup=0' })).toContainText('train.py +1 −1, 1 more file · aaaaaa0');

  await page.getByRole('combobox', { name: 'Group the runs by' }).selectOption({ label: 'Group by code' });
  await expect(page).toHaveURL(/group_by=(%40|@)code/);
  await expect(table.locator('tbody tr.qa-group')).toHaveCount(2);

  // the run: the lines that matter, the notes only named
  await rows.filter({ hasText: 'warmup=500' }).click();
  const panel = page.locator('.bp6-drawer');
  const code = panel.getByRole('region', { name: 'train.py' });
  await expect(code).toContainText('WARMUP_STEPS = 100');
  await expect(code).toContainText('WARMUP_STEPS = 500');
  await expect(panel.getByText(/Also changed:/)).toContainText('notes.md (documentation) +2');

  // compared: only what differs between the two
  await panel.getByRole('button', { name: 'Compare with…' }).click();
  await page.getByRole('option', { name: /warmup=0/ }).click();
  await expect(code).toContainText('WARMUP_STEPS = 0');
  await expect(code).not.toContainText('WARMUP_STEPS = 100');
  await expect(panel.getByText('Changed in the same way in both: notes.md')).toBeVisible();
  await panel.getByRole('radio', { name: 'Against its commit' }).click({ force: true });
  await expect(code).toContainText('WARMUP_STEPS = 100');
  await panel.getByRole('button', { name: 'All the changes' }).click();
  await expect(page.getByRole('dialog', { name: /Local changes of/ }).getByText(/qa restore/).first()).toBeVisible();
});

test('runs that ran their commit: nothing about their code', async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}/runs/detector/backbone`);
  const table = page.getByRole('table', { name: 'Runs' });
  await expect(table.locator('tbody tr.qa-run')).toHaveCount(3);
  await expect(table.getByRole('columnheader', { name: 'Changes' })).toHaveCount(0);
});

test("many runs ticked stay after a reload, and the page says that its link doesn't have them", async ({ page }) => {
  const run = make_runs().find(run => !run.is_running && !run.is_failed);
  // their ids are as long as public ids: 345 fit in a link, once
  const runs = Array.from({ length: 345 }, (_, i) => ({ ...run, id: 1e15 + i }));
  await mockRunsApi(page, { runs });
  await page.goto(`/${project}/runs?selected=${runs.map(run => run.id).join(',')}`);
  const selection = page.getByRole('group', { name: 'Selected runs' });
  await expect(selection).toContainText('345 selected');
  await page.getByRole('checkbox', { name: /^Select / }).nth(1).click({ force: true });
  await expect(page).toHaveURL(/runs\?nb_selected=344$/);
  await expect(page.getByRole('note').filter({ hasText: "A link to this page won't have the 344 runs ticked" })).toBeVisible();
  await page.reload();
  await expect(selection).toContainText('344 selected');

  // the same link in another tab
  const other = await page.context().newPage();
  await mockRunsApi(other, { runs });
  await other.goto(page.url());
  await expect(other.getByText("This link doesn't say which runs were chosen")).toBeVisible();
  await expect(other.getByText('The page had 344 runs ticked')).toBeVisible();
  await other.getByRole('button', { name: 'OK', exact: true }).click();
  await expect(other).toHaveURL(new RegExp(`/${project}/runs$`));
});

test('a filter on a metric says that filters only read parameters', async ({ page }) => {
  await mockRunsApi(page);
  await page.goto(`/${project}/runs?q=${encodeURIComponent('val/mAP>0.5')}`);
  await expect(page.getByText('No run matches the filters')).toBeVisible();
  await expect(page.getByText('val/mAP was looked for among the parameters')).toBeVisible();
});
