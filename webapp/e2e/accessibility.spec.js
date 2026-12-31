// Accessibility: axe on a few key pages, against a mocked API, light and dark. Checks only the rules fixed since
// November 2026 (docs/todo/webapp.md, "Accessibility"), so that they don't regress; the ones left open there aren't checked.
// AXE_ALL=1 npm run e2e -- accessibility logs every rule's violations instead, to see what's left.
import { test, expect } from './fixtures/test';
import AxeBuilder from '@axe-core/playwright';

const RULES = [
  // landmarks
  'region', 'landmark-one-main', 'landmark-no-duplicate-main', 'landmark-no-duplicate-banner',
  'landmark-no-duplicate-contentinfo', 'landmark-unique', 'landmark-banner-is-top-level',
  'landmark-main-is-top-level', 'landmark-complementary-is-top-level', 'landmark-contentinfo-is-top-level',
  // names
  'label', 'button-name', 'link-name', 'image-alt', 'input-button-name', 'select-name', 'aria-input-field-name',
  'label-content-name-mismatch',
  // structure, colors
  'list', 'listitem', 'link-in-text-block', 'color-contrast',
  // tables: every column has a name, for screen readers when it isn't shown (.qa-sr-only)
  'empty-table-header', 'aria-hidden-focus',
  // headings: one h1 per page, levels without skips (components/headings.jsx)
  'page-has-heading-one', 'heading-order', 'empty-heading',
  // roles: the sidebar's links, lists and disclosure buttons (they were menu items outside menus)
  'aria-required-parent', 'aria-allowed-role', 'presentation-role-conflict',
  // tabs: each names its panel (components/TabPanels.jsx)
  'aria-valid-attr-value',
];

const project = 'group/repo';
const qatools_metrics = {
  available_metrics: {
    psnr: { label: 'PSNR', short_label: 'PSNR', target: 40, smaller_is_better: false, scale: 1, suffix: 'dB' },
    latency: { label: 'Latency', short_label: 'Latency', target: 10, smaller_is_better: true, scale: 1, suffix: 'ms' },
  },
  default_metric: 'psnr', main_metrics: ['psnr', 'latency'], summary_metrics: ['psnr', 'latency'],
};
const qatools_config = { outputs: { visualizations: [{ name: 'Log', path: 'log.txt', type: 'text/plain' }] } };
const output = (id, metrics) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false, created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${id}/output`, test_input_database: '/mnt/database', test_input_path: 'images/A.png', test_input_metadata: {},
});
const commit = (hexsha, message, batch_id, metrics) => ({
  id: hexsha, hexsha, project_id: project, branch: 'master', committer_name: 'Alice', message,
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z', parents: [], deleted: false,
  data: { qatools_config, qatools_metrics },
  batches: { default: {
    id: batch_id, label: 'default', data: {}, valid_outputs: 1, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { [batch_id]: output(batch_id, metrics) },
    aggregated_metrics: Object.fromEntries(Object.entries(metrics).flatMap(([key, value]) => [[`${key}_median`, value], [`${key}_average`, value]])),
  } },
});
// the new commit misses the PSNR target and gets slower: danger tags
const commits = {
  new: commit('new', 'Faster denoiser', 1, { psnr: 35.2, latency: 12 }),
  ref: commit('ref', 'Release 1.0', 2, { psnr: 41.0, latency: 8 }),
};

// Longest matching prefix wins
const api = {
  // no runner: Run tests says how to get one
  '/api/v1/config': { server_actions: { batches: false } },
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local', is_admin: true, status: 'active' },
  '/api/v1/projects': { [project]: { id: project, data: { qatools_config, qatools_metrics }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 2 } },
  '/api/v1/project': { qatools_config, qatools_metrics },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commits': Object.values(commits),
  '/api/v1/commit-counts': { all: 2, mine: 2, without_ci: 0 },
  '/api/v1/batches': [],
  // the text of the files of Test lists. A short comment first: on a longer one, axe can't tell the background
  '/api/v1/tests/groups': '# Docs:\n# https://example.com/docs/batches\nnight:\n  inputs:\n    - images/A.png\n',
  '/api/v1/commit/new': commits.new,
  '/api/v1/commit/ref': commits.ref,
  '/api/v1/commit': commits.new,
  '/api/v1/annotation-sets': { can_create: true, sets: [
    { id: 1, name: 'labels/road-users', description: 'Every car', visibility: 'everyone', project: null, editors: 'creator', mine: true, can_edit: true, can_share: true, archived: false, created_by: { id: 1, user_name: 'alice', full_name: 'Alice' }, count: 12, inputs: 3, elsewhere: 4, changed_at: '2026-09-01T10:00:00Z' },
    { id: 2, name: 'review/missed', description: '', visibility: 'project', project, editors: 'everyone', mine: false, can_edit: true, can_share: false, archived: false, created_by: { id: 2, user_name: 'bob', full_name: 'Bob' }, count: 0, inputs: 0, elsewhere: 0, changed_at: null },
  ] },
  '/api/v1/annotation-sets/1/labels': { labels: [{ label: 'car', count: 12 }] },
  '/api/v1/storage/overview': { updated_at: '2026-09-01T10:00:00Z', totals: { bytes: 2e9, runs: 2, batches: 2, commits: 2, projects: 1 }, projects: [{ project_id: project, bytes: 2e9, runs: 2 }] },
  '/api/v1/admin/projects': {
    updated_at: '2026-09-01T10:00:00Z', totals: { runs: 2, deleted_runs: 6, deleted_percent: 75, bytes: 2e9, deleted_bytes: 2e6, deleted_unmeasured: 1, batches: 2, commits: 2, inputs: 4 },
    projects: [{ project_id: project, runs: 2, deleted_runs: 6, deleted_percent: 75, bytes: 2e9, deleted_bytes: 2e6, deleted_unmeasured: 1, batches: 2, commits: 2, inputs: 4, people: 1, last_run_at: '2026-09-01T10:00:00Z', archived_at: '2026-09-02T10:00:00Z' }],
  },
  '/api/v1/admin/usage/projects': { projects: [{ project_id: project, people: 0, ci_runs: 2, people_runs: 0, status: 'ci_only' }] },
  '/api/v1/admin/database': {
    bytes: 1e10, areas: { scans: 6e9, jobs: 1e9, runs: 2e9, inputs: 1e8 }, schedule: null, last_job: null,
    tables: [{ name: 'storage_scan_entries', area: 'scans', bytes: 6e9, index_bytes: 4e9, rows: 9e6, dead_rows: 0 }],
  },
  '/api/v1/admin/jobs/estimate': { scans: 7, scan_rows: 8e6, scan_bytes: 5e9, jobs: 20, job_errors: 30, timeout: false },
  '/api/v1/admin/storage-locations': {
    storage_roots: ['/mnt/qaboard'],
    default: { path: '/mnt/qaboard/default', reachable: true },
    // two: the default's row, muted, is striped
    locations: [
      { id: 1, url: 's3://team-a-bucket/qaboard/', path: '/mnt/qaboard/team-a', projects: [project], runs: 12, reachable: true, outside_storage_roots: false },
      { id: 2, url: 's3://team-b-bucket/qaboard/', path: '/mnt/qaboard/team-b', projects: [], runs: 0, reachable: true, outside_storage_roots: false },
    ],
  },
};

test.beforeEach(async ({ page }, testInfo) => {
  testInfo.errors_seen = [];
  page.on('console', msg => msg.type() === 'error' && testInfo.errors_seen.push(msg.text()));
  page.on('pageerror', error => testInfo.errors_seen.push(error.message));
  // the release notes' popup would cover the page
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    const answer = key ? api[key] : {};
    return route.fulfill(typeof answer === 'string' ? { body: answer, contentType: 'text/plain' } : { json: answer });
  });
  // the runs' files
  await page.route('**/s/mnt/**', route => route.fulfill({ body: 'Denoising images/A.png\nDone.\n', contentType: 'text/plain' }));
});

// oxlint-disable-next-line no-empty-pattern
test.afterEach(async ({}, testInfo) => {
  expect(testInfo.errors_seen, 'errors in the browser console').toEqual([]);
});

const pages = [
  { name: 'home', path: '/', ready: page => page.getByRole('main') },
  { name: 'projects', path: '/projects', ready: page => page.getByPlaceholder('Filter projects...') },
  { name: 'commits list', path: `/${project}/commits`, ready: page => page.getByText('Faster denoiser').first() },
  { name: 'commit page', path: `/${project}/commit/new?reference=ref`, ready: page => page.getByText('Release 1.0').first() },
  // the runs' cards, with their metrics' tags
  { name: 'commit page, visualizations', path: `/${project}/commit/new?reference=ref&selected_views=output-list`, ready: page => page.getByText('images/A.png').first() },
  { name: 'annotations', path: `/${project}/annotations`, header: page => page.getByRole('region', { name: 'Your sets' }), open: page => page.getByRole('button', { name: 'labels/road-users', exact: true }).click(), ready: page => page.getByRole('link', { name: /^car/ }) },
  // tabs whose panel we render. Here next to pickers, which can't be in the tab list (a rule left open elsewhere: an
  // empty list in the header's pickers)
  { name: 'trends', rules: ['aria-required-children'], path: `/${project}/trends`, ready: page => page.getByRole('tabpanel', { name: 'Metrics table' }).getByRole('table').first() },
  { name: 'settings', path: '/settings/preferences', ready: page => page.getByRole('tabpanel', { name: 'Preferences' }) },
  { name: 'storage usage', path: '/storage/quotas', ready: page => page.getByRole('tabpanel', { name: 'Quotas' }) },
  // comments in the code editor, once colored: .mtk1 is the text's color
  { name: 'commit page, test lists', path: `/${project}/commit/new?reference=ref&selected_views=test-lists`, ready: page => page.locator('.view-line span[class^="mtk"]:not(.mtk1)').filter({ hasText: 'Docs:' }) },
  // a code snippet's comment, links in a list and muted text on a callout
  { name: 'commit page, tuning', path: `/${project}/commit/new?reference=ref&selected_views=tuning`, ready: page => page.getByText('How servers run batches') },
  { name: 'admin, storage', path: '/admin/storage/locations', ready: page => page.getByRole('table', { name: 'Storage locations' }) },
  { name: 'admin, projects', path: '/admin/projects', open: page => page.getByRole('checkbox', { name: `Select ${project}` }).click({ force: true }), header: page => page.getByRole('table', { name: 'Projects' }), ready: page => page.getByRole('button', { name: 'Purge deleted runs…' }) },
  { name: 'admin, database', path: '/admin/storage/database', ready: page => page.getByText('7 old scans') },
  // the header's picker: a tab per place results come from
  { name: 'commit page, commit picker', path: `/${project}/commit/new?reference=ref`, open: page => page.locator('.qa-pick').first().click(), ready: page => page.getByRole('option', { name: /Release 1.0/ }) },
  ...['Recent batches', 'Milestones'].map(tab => ({ name: `commit page, picker: ${tab}`, path: `/${project}/commit/new?reference=ref`, open: async page => {
    await page.locator('.qa-pick').first().click();
    await page.getByRole('radio', { name: tab }).click();
  }, ready: page => page.getByRole('radio', { name: tab, checked: true }) })),
];

for (const theme of ['light', 'dark']) {
  for (const { name, path, ready, open, header = page => page.locator('.qa-comparison-header'), rules = [] } of pages) {
    test(`${name} (${theme})`, async ({ page }) => {
      // the theme follows the system's by default
      await page.emulateMedia({ colorScheme: theme });
      await page.goto(path);
      if (open) {
        await expect(header(page)).toBeVisible();
        await open(page);
      }
      await expect(ready(page)).toBeVisible();
      await page.waitForLoadState('networkidle');
      const builder = new AxeBuilder({ page });
      const { violations } = await (process.env.AXE_ALL ? builder : builder.withRules([...RULES, ...rules])).analyze();
      const found = violations.map(v => ({ rule: v.id, nodes: v.nodes.map(n => `${n.target.join(' ')}: ${n.failureSummary.split('\n').slice(1).join(' ').trim()}`) }));
      if (process.env.AXE_ALL) console.log(name, theme, JSON.stringify(found, null, 1));
      else expect(found).toEqual([]);
    });
  }
}

test('the arrows move between tabs, Enter opens one', async ({ page }) => {
  await page.goto('/settings/preferences');
  const tab = page.getByRole('tab', { name: 'Preferences' });
  await expect(tab).toHaveAttribute('aria-selected', 'true');
  await tab.focus();
  await page.keyboard.press('ArrowLeft');
  const previous = page.getByRole('tab').and(page.locator(':focus'));
  await expect(previous).not.toHaveText('Preferences');
  await page.keyboard.press('Enter');
  await expect(previous).toHaveAttribute('aria-selected', 'true');
  await expect(tab).toHaveAttribute('aria-selected', 'false');
});
