// Run tests / tuning with the values to try written as JavaScript, in the real code editor, against a mocked API.
// The unit tests replace Monaco: what it does with the text (pastes, examples, its own errors) is checked here.
import { test, expect } from './fixtures/test';

const project = 'group/repo';
const qatools_config = { inputs: { batches: ['qa/batches.yaml'] }, artifacts: { binaries: { glob: 'build/*' } } };
const commit = {
  id: 'abc123', hexsha: 'abc123', project_id: project, branch: 'master',
  committer_name: 'Alice', message: 'Hello world',
  authored_datetime: '2026-09-01T10:00:00Z', committed_datetime: '2026-09-01T10:00:00Z',
  latest_output_datetime: '2026-09-01T10:00:00Z',
  batches: {}, data: { qatools_config }, parents: [],
};

// Longest matching prefix wins
const api = {
  '/api/v1/config': {},
  '/api/v1/user/me/': { is_authenticated: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', login_type: 'local' },
  '/api/v1/projects': { [project]: { id: project, data: { qatools_config }, latest_commit_datetime: '2026-09-01T10:00:00Z', total_commits: 1 } },
  '/api/v1/project': { id: project, data: { qatools_config } },
  '/api/v1/project/branches': ['master'],
  '/api/v1/commits': [commit],
  '/api/v1/commit': commit,
  '/api/v1/tests/group': { tests: [{ input_path: 'images/A.jpg', configurations: ['base'] }] },
};

test.beforeEach(async ({ page, context, browserName }) => {
  // the "What's new" dialog would take the focus while we type
  await page.addInitScript(() => localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31'));
  // a permission only Chromium has
  if (browserName === 'chromium') await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.route('**/api/**', route => {
    const { pathname } = new URL(route.request().url());
    const key = Object.keys(api).sort((a, b) => b.length - a.length).find(k => pathname.startsWith(k));
    return route.fulfill({ json: key ? api[key] : {} });
  });
});

test('values to try written as JavaScript', async ({ page, mod, browserName }) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`/${project}/commit/abc123?selected_views=tuning`);
  await page.getByRole('radio', { name: 'Text' }).click();

  // the example is kept as written: once the editor is open, it used to be converted like pasted registers, and failed
  const editor = page.locator('.monaco-editor').first();
  await expect(editor.locator('.view-lines')).toBeVisible();
  await page.getByRole('button', { name: 'A function' }).click();
  await expect(editor.locator('.view-lines')).toContainText('linspace(0, 1, 5)');
  await expect(page.getByTestId('tuning-code-result')).toContainText('The code returns 30 combinations.');

  const replace = async text => {
    await editor.click();
    await page.keyboard.press(`${mod}+a`);
    await page.keyboard.press('Delete');
    // (typing would close the brackets. A line at a time: Firefox inserts the first of several twice, for Playwright only)
    for (const [i, line] of text.split('\n').entries()) {
      if (i) await page.keyboard.press('Enter');
      await page.keyboard.insertText(line);
    }
  };
  const paste = async text => {
    if (browserName !== 'webkit') await page.evaluate(value => navigator.clipboard.writeText(value), text);
    await editor.click();
    await page.keyboard.press(`${mod}+a`);
    if (browserName !== 'webkit') return page.keyboard.press('ControlOrMeta+v');
    // pages can't write the clipboard there, and the keys to paste are a Mac's for the editor, and Linux's for the browser
    return page.evaluate(value => {
      const clipboardData = new DataTransfer();
      clipboardData.setData('text/plain', value);
      document.activeElement.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true }));
    }, text);
  };

  // a syntax error is underlined by the editor: its checks run
  await replace('return {a: [1, 2}');
  await expect(editor.locator('.squiggly-error')).not.toHaveCount(0);
  // ...but not the return outside a function: the code is a function's body (JavaScript's semantic checks stay off)
  await replace('return {a: [1, 2]}');
  await expect(page.getByTestId('tuning-code-result')).toContainText('2 combinations');
  await expect(editor.locator('.squiggly-error')).toHaveCount(0);

  // where the code throws is underlined, and said below
  await replace('const a = 1\nreturn {x: [a, missing]}');
  await expect(page.getByTestId('tuning-code-error')).toContainText(/Line 2: ReferenceError: (missing is not defined|Can't find variable: missing)/);
  await expect(editor.locator('.squiggly-error')).not.toHaveCount(0);
  await expect(page.getByTestId('tuning-start')).toBeDisabled();

  // the code runs in an origin of its own: it can't use the person's session
  await replace('return self.origin === "null" ? {a: range(5)} : {a: [1]}');
  await expect(page.getByTestId('tuning-code-result')).toContainText('5 combinations');

  // code that never ends is stopped, and the page keeps working
  await replace('let i = 0\nwhile (i < 10) {}\nreturn {a: [i]}');
  await expect(page.getByTestId('tuning-code-error')).toContainText('ran for more than 2 s and was stopped');
  await expect(page.getByTestId('tuning-start')).toBeDisabled();
  await replace('return {a: range(3)}');
  await expect(page.getByTestId('tuning-code-result')).toContainText('3 combinations');

  // pasted code is kept as it is
  const code = 'samples = 4;\nconst values = range(samples).map(i => i * 10);\nreturn {"block.gain": values}';
  await paste(code);
  await expect(page.getByTestId('tuning-code-result')).toContainText('4 combinations');
  if (browserName !== 'webkit') expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(code);

  // pasted register lines are still converted
  await paste('block.hal|gain=5\nblock.def|mode=on');
  await expect(editor.locator('.view-lines')).toContainText('"block.gain": [5]');

  // the code's result, in the table
  await replace('return {threshold: linspace(0.1, 0.2, 3)}');
  await page.getByRole('button', { name: 'Edit the result in the table' }).click();
  await expect(page.getByTestId('parameters-table')).toBeVisible();
  await expect(page.getByTestId('parameters-summary')).toContainText('3 combinations');
  expect(errors).toEqual([]);
});

test('the previous form runs the code in the worker too', async ({ page }) => {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`/${project}/commit/abc123?selected_views=tuning`);
  await page.getByTestId('tuning-form-previous').click();
  await page.getByTestId('tuning-form-go-back').click();
  await expect(page.getByTestId('tuning-form-banner')).toBeVisible();
  await page.getByRole('button', { name: 'function', exact: true }).click();
  await expect(page.getByText('Explores 30 combinations')).toBeVisible();
  expect(errors).toEqual([]);
});
