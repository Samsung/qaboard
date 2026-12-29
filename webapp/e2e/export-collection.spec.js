// The commit page's Export, saved as a collection (docs/design/export-to-collection.md), against a mocked API: the
// dialog switches to copies, prefills where the files come from, previews the collection (its name checked apart,
// GET /collections/name-check) and links to it.
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const qatools_config = { outputs: { visualizations: [{ name: 'Flat map', path: 'flatmap.png' }] } };
const output = (id, hexsha, input) => ({
  id, platform: 'linux', configurations: ['base'], extra_parameters: {}, metrics: {}, data: {},
  is_failed: false, is_pending: false, is_running: false, deleted: false, created_date: '2026-09-01T10:00:00Z',
  output_dir_url: `/s/mnt/qaboard/${hexsha}-${id}/output`, test_input_database: '/mnt/database', test_input_path: `scenes/${input}.raw`, test_input_metadata: {},
});
const commit = hexsha => ({
  id: hexsha, hexsha, project_id: project, branch: 'master', committer_name: 'Alice', message: 'Simulator v2',
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z', latest_output_datetime: '2026-09-01T10:00:00Z',
  parents: [], deleted: false, data: { qatools_config },
  batches: { simulator: {
    id: 1, label: 'simulator', data: {}, valid_outputs: 2, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0,
    outputs: { 1: output(1, hexsha, 'street'), 2: output(2, hexsha, 'tunnel') },
  } },
});
const plan = body => ({
  folder: '/exports/alice/group/repo/2026-12-11-training-0123abcd', folder_exists: false, ours: true, existing_policy: 'replace', type: body.type,
  nb_files: 2, nb_runs: 2, runs_without_files: 0, folders_skipped: 0, nb_collisions: 0, collisions: [], nb_existing: 0, existing: [],
  errors: [], nb_errors: 0, file_in_names: false, max_files_per_run: 1, nb_crops: 0, nb_downloads: 0, download_bytes: 0, download_max: 2e9,
  files: [
    { to: 'scenes_street.png', run: 1, item: 0, side: 'new', file: 'flatmap.png', region: null, exists: false },
    { to: 'scenes_tunnel.png', run: 2, item: 1, side: 'new', file: 'flatmap.png', region: null, exists: false },
  ],
  ...(body.type === 'copy' ? { copy_check: { user: 'alice', groups_known: true, nb_checked: 2, unreadable: [], folder_error: null } } : {}),
  ...(body.collection ? { collection_check: { name: body.collection.name ?? null, ref: body.collection.name ?? null, shared: !!body.collection.shared, error: null, reason: null } } : {}),
});

test('exports runs\' files as a collection', async ({ page }) => {
  const errors = [];
  page.on('console', msg => msg.type() === 'error' && !/Failed to load resource/.test(msg.text()) && errors.push(msg.text()));
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  const exports = [];
  const previews = [];
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const answers = {
      '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
      '/api/v1/projects': { [project]: { data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 1 } },
      '/api/v1/project': { qatools_config },
      '/api/v1/project/branches': ['master'],
      '/api/v1/collections': { collections: [], can_create: true, can_share: true },
    };
    if (pathname.startsWith('/api/v1/commit/')) return route.fulfill({ json: commit('a'.repeat(40)) });
    if (pathname === '/api/v1/exports/preview') {
      previews.push(route.request().postDataJSON());
      return route.fulfill({ json: plan(route.request().postDataJSON()) });
    }
    if (pathname === '/api/v1/collections/name-check') {
      const name = new URL(route.request().url()).searchParams.get('name');
      return route.fulfill({ json: { name, ref: name, available: true, error: null, reason: null } });
    }
    if (pathname === '/api/v1/exports') {
      const body = route.request().postDataJSON();
      exports.push(body);
      return route.fulfill({ json: { ...plan(body), nb_files_exported: 2, export_id: 3, mapping: '0.export.csv', skipped: [], nb_skipped: 0, nb_failed: 0,
        collection: { id: 9, public_id: 'c0ffee12', name: body.collection.name, ref: body.collection.name, version: 1, size: 2, shared: body.collection.shared } } });
    }
    return route.fulfill({ json: answers[pathname] ?? {} });
  });

  await page.goto(`/${project}/commit/${'a'.repeat(40)}?batch=simulator&filter=scenes`);
  await page.getByRole('button', { name: 'Export files', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Export files' });
  await expect(dialog.getByRole('list', { name: 'Exported files' })).toContainText('scenes_street.png');

  const step = dialog.getByRole('region', { name: 'Save as a collection' });
  await step.getByText('Save the exported files as a collection').click();
  await expect(step.getByLabel('Notes for version 1')).toHaveValue(/^Exported from group\/repo, commit aaaaaaaa, batch simulator, filter "scenes": flatmap\.png\.$/);
  await expect(dialog.getByText(/Then saved as the collection/)).toHaveCount(0);
  await expect.poll(() => previews.at(-1)?.collection).toEqual({});
  await step.getByLabel('Collection name').fill('sim/training');
  await step.getByRole('radio', { name: 'Everyone on the project' }).click();
  await expect(dialog.getByText(/Then saved as the collection/)).toContainText('sim / training');
  // the name and who sees it aren't part of the preview: it's not planned again
  expect(previews.every(body => !body.collection || Object.keys(body.collection).length === 0)).toBe(true);
  await page.screenshot({ path: test.info().outputPath('export-collection-dialog.png'), fullPage: false });

  await dialog.getByRole('button', { name: 'Export 2 files as a collection' }).click();
  await expect(dialog.getByRole('link', { name: 'sim / training' })).toHaveAttribute('href', `/${project}/collections/c0ffee12`);
  expect(exports[0]).toMatchObject({ type: 'copy', collection: { name: 'sim/training', shared: true } });
  await page.screenshot({ path: test.info().outputPath('export-collection-result.png'), fullPage: false });
  expect(errors, 'errors in the browser console').toEqual([]);
});
