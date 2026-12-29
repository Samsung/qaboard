/**
 * The Quality page's table: the project's metrics, their latest values, which come first, which way is better, and
 * the gate's rules about them.
 * Run with: cd webapp && npx vitest run src/projectAdmin/__tests__/quality.test.jsx
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history, RouteMatch, matchRoutes } from '../../routing/router';
import { routes } from '../../routing/routes';
import { renderWithProviders } from '../../test-utils';
import { toaster } from '../../toaster';
import { GatePage } from '../GatePage';
import { blocks_text, form_from_metrics, known_metrics, latest_text, matched_metrics, metrics_from_form, move_star, quality_rows, rule_problems, set_direction, set_tolerance, starred, suggested_metrics, toggle_star, usual_change_text } from '../quality';
import { form_from_gate, new_rule } from '../rules';

const project = 'group/repo';
const number = (metric, value, definition = null, rest) => ({ metric, kind: 'number', runs: 18, aggregation: 'median', value, definition, ...rest });
const recap = props => ({
  project, branch: 'main', total: 4,
  batch: { label: 'default', commit: 'a'.repeat(40), message: 'Faster denoiser', branch: 'main', authored_datetime: '2026-10-01T12:00:00', is_reference: true, runs: 18, more_runs: false },
  metrics: [
    number('psnr', 31.2, { label: 'PSNR', suffix: ' dB', smaller_is_better: false, target: 30 }),
    number('runtime', 1.4, { suffix: ' s', smaller_is_better: true }),
    { metric: 'verdict', kind: 'label', runs: 18, distinct: 2, values: [{ value: 'ship', runs: 16 }, { value: 'hold', runs: 2 }], definition: null },
    number('frames', 240),
  ],
  default_key: { source: 'automatic', metrics: ['psnr', 'runtime'] },
  ...props,
});
const settings = props => ({ project, can_manage: true, gate: null, metrics: null, reference: { exists: true, branch: 'main', has_config: true, has_gate: true, rules: [] }, ...props });

describe('the rows', () => {
  const rows = (props, form = form_from_metrics(null), answer = recap()) => quality_rows({ recap: answer, form, gate: null, reference: null, ...props });
  const row = (metric, ...args) => rows(...args).find(r => r.metric === metric);

  test('metrics with a star first, in their order', () => {
    expect(rows().map(r => [r.metric, r.rank])).toEqual([['psnr', null], ['runtime', null], ['verdict', null], ['frames', null]]);
    expect(rows({}, { key: ['frames', 'psnr'], directions: {}, tolerances: {} }).map(r => [r.metric, r.rank])).toEqual([['frames', 0], ['psnr', 1], ['runtime', null], ['verdict', null]]);
    expect(rows({}, undefined, recap({ default_key: { source: 'code', metrics: ['runtime'] } })).map(r => r.metric)[0]).toBe('runtime');
  });

  test('what is wrong', () => {
    const none = form_from_metrics(null);
    expect(rows().flatMap(r => r.problems)).toEqual([]);
    // a rule about a metric that no run has, unless it's about other batches
    const gone = rule => row('gone', { gate: { rules: [{ metric: 'gone', max: 3, ...rule }] } }).problems;
    expect(gone({})).toEqual(['No run returned it in these results.']);
    expect(gone({ batch: 'perf' })).toEqual([]);
    expect(row('gone', { gate: { rules: [{ metric: 'gone', max: 3 }] } }, none, recap({ batch: null, metrics: [], total: 0 })).problems).toEqual([]);
    // directions
    expect(row('frames', {}, { key: ['frames'], directions: {}, tolerances: {} }).problems[0]).toMatch(/^Say which way is better/);
    expect(row('frames', {}, { key: ['frames'], directions: { frames: null }, tolerances: {} }).problems).toEqual([]);
    expect(row('verdict', {}, { key: ['verdict'], directions: {}, tolerances: {} }).problems).toEqual([]);
    expect(row('frames', { gate: { rules: [{ metric: 'frames', max_regression: '1%' }] } }).problems[0]).toMatch(/the gate fails until then/);
    expect(row('psnr', {}, set_direction(none, 'psnr', true)).problems).toEqual(['The code says higher is better.']);
    // a floor under the target
    expect(row('psnr', { gate: { rules: [{ metric: 'psnr', min: 28 }] } }).problems).toEqual(['Its limit is looser than its target.']);
    expect(row('psnr', { gate: { rules: [{ metric: 'psnr', min: 30 }] } }).problems).toEqual([]);
    // the code disagrees with the owners
    const marked = recap({ metrics: [number('psnr', 1, { key: true, smaller_is_better: false }), number('runtime', 1, {})], total: 2 });
    expect(row('psnr', {}, { key: ['runtime'], directions: {}, tolerances: {} }, marked).problems).toEqual(["The code marks it as a key metric, the project doesn't."]);
    expect(row('psnr', {}, none, { ...marked, default_key: { source: 'code', metrics: ['psnr'] } }).problems).toEqual([]);
  });

  test('tolerances', () => {
    const none = form_from_metrics(null);
    const code = recap({ metrics: [number('psnr', 31.2, { suffix: ' dB', smaller_is_better: false, tolerance: 0.05 }, { usual_change: { relative: 0.004, absolute: 0.12, changes: 9 } })] });
    expect(row('psnr', {}, none, code)).toMatchObject({ tolerance: 0.05, code_tolerance: 0.05, info: { tolerance: 0.05 } });
    expect(row('psnr', {}, none, code).problems).toEqual(['It usually moves by 0.12 dB between commits, more than its tolerance.']);
    // the owners' wins
    expect(row('psnr', {}, set_tolerance(none, 'psnr', '1%'), code)).toMatchObject({ tolerance: '1%', problems: [] });
    expect(row('psnr', {}, set_tolerance(none, 'psnr', '0.1%'), code).problems).toEqual(['It usually moves by 0.4% between commits, more than its tolerance.']);
    // 0: every change counts, on purpose
    expect(row('psnr', {}, set_tolerance(none, 'psnr', '0'), code).problems).toEqual([]);
    expect(row('psnr', {}, set_tolerance(none, 'psnr', 'a lot'))).toMatchObject({ tolerance: null, problems: [expect.stringMatching(/^Its tolerance is a percentage/)] });
    // a rule that blocks what the project tolerates
    const rule = { gate: { rules: [{ metric: 'psnr', max_regression: '1%' }] } };
    expect(row('psnr', rule, set_tolerance(none, 'psnr', '2%')).problems).toEqual(['A rule blocks changes that are within its tolerance.']);
    expect(row('psnr', rule, set_tolerance(none, 'psnr', '1%')).problems).toEqual([]);
    // units: limits and tolerances compare when both are values, or both percentages
    const problems = (max_regression, tolerance) => row('psnr', { gate: { rules: [{ metric: 'psnr', max_regression }] } }, set_tolerance(none, 'psnr', tolerance)).problems;
    expect(problems('0.1 dB', '0.2 dB')).toEqual(['A rule blocks changes that are within its tolerance.']);
    expect(problems(0.1, '0.2 dB')).toEqual(['A rule blocks changes that are within its tolerance.']);
    expect(problems('0.3 dB', '0.2 dB')).toEqual([]);
    expect(problems('1%', '0.2 dB')).toEqual([]);
    expect(problems('0.3 dB', '2 ms')).toHaveLength(1);
    const saved = { key: [], definitions: { psnr: { tolerance: 0.05 }, runtime: { smaller_is_better: true, tolerance: '2%' } } };
    expect(form_from_metrics(saved)).toEqual({ key: null, directions: { runtime: true }, tolerances: { psnr: '0.05', runtime: '2%' }, count_failed_runs: false });
    const counting = { ...saved, count_failed_runs: true };
    expect(metrics_from_form(form_from_metrics(counting))).toEqual(counting);
    expect(metrics_from_form(form_from_metrics(saved))).toEqual(saved);
    expect(metrics_from_form(set_tolerance(form_from_metrics(saved), 'psnr', ' '))).toEqual({ key: [], definitions: { runtime: saved.definitions.runtime } });
    expect(usual_change_text({ relative: 0.00837, absolute: 0.1 }, {})).toBe('0.84%');
  });

  test('stars', () => {
    const code = { source: 'code', metrics: ['a', 'b'] };
    const none = form_from_metrics(null);
    expect(starred(none, code)).toEqual(['a', 'b']);
    // starting from what the code marks
    expect(toggle_star(none, code, 'c').key).toEqual(['a', 'b', 'c']);
    expect(toggle_star(none, { source: 'automatic', metrics: ['a'] }, 'c').key).toEqual(['c']);
    expect(toggle_star({ key: ['c'], directions: {}, tolerances: {} }, code, 'c').key).toBeNull();
    expect(move_star(none, code, 'b', 0).key).toEqual(['b', 'a']);
    expect(move_star({ key: ['a', 'b', 'c'], directions: {}, tolerances: {} }, code, 'a', 9).key).toEqual(['b', 'c', 'a']);
    const saved = { key: ['a'], definitions: { b: { smaller_is_better: null } } };
    expect(metrics_from_form(form_from_metrics(saved))).toEqual(saved);
  });

  test('texts', () => {
    const info = { scale: 100, suffix: '%' };
    expect(blocks_text({ kind: 'max_regression', limit: 0.01, unit: '%', aggregate: 'median' }, info)).toBe('if worse by over 1%');
    expect(blocks_text({ kind: 'max_regression', limit: 0.01, aggregate: 'median' }, info)).toBe('if worse by over 1 pts');
    expect(blocks_text({ kind: 'max_change', limit: 0.5, unit: 'K', aggregate: 'p99', input: 'hot/*' }, { suffix: ' K' })).toMatch(/^if p99 changed by over 0.5 K, only .*hot/);
    expect(blocks_text({ kind: 'per_test_max_change', limit: 0.001, unit: '%' }, {})).toBe('if a test changed by over 0.1%');
    expect(blocks_text({ kind: 'max', limit: 0.05, aggregate: 'max', batch: 'perf' }, info)).toBe('if max over 5%, only qa batch perf');
    expect(blocks_text({ kind: 'per_test_max', limit: 0.05, aggregate: null }, info)).toBe('if a test is over 5%');
    expect(blocks_text({ kind: 'per_test_min', limit: 1, allowed_tests: 1, on_fail: 'warn' }, {})).toBe('warns if over 1 test are under 1');
    expect(blocks_text({ kind: 'per_test_max_regression', limit: '10%', allowed_tests: '5%', reference: 'last-release', platform: ['jetson-*'] }, {}))
      .toBe('if over 5% of the tests are worse by over 10%, compared with last-release, only the platform jetson-*');
    // from a newer server
    expect(blocks_text({ kind: null, limit: '', unknown: { max_zscore: 3 } }, {})).toBe('max_zscore: 3');
    expect(latest_text({ kind: 'check', value: 0.944 }, {})).toBe('94.4% pass');
    expect(latest_text({ kind: 'label', distinct: 40, values: null }, {})).toBe('40 different texts');
  });
});


describe('the rules being edited', () => {
  const many = recap({
    metrics: [
      number('psnr', 31.2, { suffix: ' dB', smaller_is_better: false }, { usual_change: { relative: 0.008, absolute: 0.25, changes: 9 } }),
      number('latency_p50', 9, { suffix: ' ms', smaller_is_better: true }), number('latency_p99', 20, { suffix: ' ms', smaller_is_better: true }),
      number('frames', 240),
      { metric: 'found_target', kind: 'check', runs: 18, value: 0.9, definition: null },
      { metric: 'verdict', kind: 'label', runs: 18, distinct: 2, values: null, definition: null },
    ],
    total: 6,
  });
  const known = known_metrics({ recap: many, metrics: null });
  const problems = (rule, k = known) => rule_problems({ ...new_rule(), ...rule }, k);

  test('metrics no run returned', () => {
    expect(problems({ metric: 'psnr', limit: '1%' })).toEqual([]);
    expect(problems({ metric: 'pnsr', limit: '1%' })).toEqual(['No run returned pnsr in the latest results. Did you mean "psnr"?']);
    expect(problems({ metric: 'psnr, loss, sharpness', limit: '1%' })).toEqual(['No run returned loss or sharpness in the latest results.']);
    expect(problems({ metric: 'latency_*', limit: '1%' })).toEqual([]);
    expect(problems({ metric: 'gpu_*', limit: '1%' })).toEqual(['No metric is named like gpu_* in the latest results.']);
    // we only looked at one batch: other runs may return it
    expect(problems({ metric: 'coverage', kind: 'min', limit: '1', batch: 'unit' })).toEqual([]);
    // nor do we know without results, with more metrics than we have, or while they load
    expect(problems({ metric: 'loss', kind: 'min', limit: '1' }, known_metrics({ recap: recap({ batch: null, metrics: [], total: 0 }), metrics: null }))).toEqual([]);
    expect(problems({ metric: 'loss', kind: 'min', limit: '1' }, known_metrics({ recap: { ...many, total: 500 }, metrics: null }))).toEqual([]);
    expect(problems({ metric: 'loss', limit: '1%' }, null)).toEqual([]);
    // a name with a comma, as it was saved
    const [saved] = form_from_gate({ rules: [{ metric: 'acc@1,5', min: 1 }] }).rules;
    expect(rule_problems(saved, known)).toEqual(['No run returned acc@1,5 in the latest results.']);
  });

  test('metrics a rule could not check well', () => {
    expect(problems({ metric: 'frames', limit: '1%' })).toEqual([expect.stringMatching(/^Which way is better for frames\?/)]);
    expect(problems({ metric: 'frames', kind: 'per_test_max_regression', limit: '1%' })).toHaveLength(1);
    expect(problems({ metric: 'frames', kind: 'max_change', limit: '1%' })).toEqual([]);
    // the owners say it
    expect(problems({ metric: 'frames', limit: '1%' }, known_metrics({ recap: many, metrics: { key: [], definitions: { frames: { smaller_is_better: false } } } }))).toEqual([]);
    expect(problems({ metric: 'found_target', kind: 'min', limit: '1' })).toEqual([expect.stringMatching(/^found_target: runs pass or fail, and the median/)]);
    expect(problems({ metric: 'found_target', kind: 'min', limit: '0.9', aggregate: 'mean' })).toEqual([]);
    expect(problems({ metric: 'found_target', kind: 'per_test_min', limit: '1' })).toEqual([]);
    expect(problems({ metric: 'found_target', limit: '1%' })).toEqual([expect.stringMatching(/doesn't know which one is better/)]);
    expect(problems({ metric: 'verdict', kind: 'min', limit: '1' })).toEqual(['verdict: runs return a text, and the gate checks numbers.']);
  });

  test('limits', () => {
    expect(problems({ metric: 'psnr', limit: 'a lot' })).toEqual([expect.stringMatching(/^Write the limit as a percentage/)]);
    expect(problems({ metric: 'psnr', kind: 'min', limit: '30 dB' })).toEqual([expect.stringMatching(/^Write the limit as a number alone/)]);
    expect(problems({ metric: 'psnr', limit: '2 ms' })).toEqual(['psnr is in dB: the limit is in another unit.']);
    expect(problems({ metric: 'psnr', limit: '1 dB' })).toEqual([]);
    expect(problems({ metric: 'psnr', limit: '' })).toEqual([]);
    // it would fail for no reason
    expect(problems({ metric: 'psnr', limit: '0.1%' })).toEqual(['psnr usually moves by 0.8% between commits: this would often fail.']);
    expect(problems({ metric: 'psnr', limit: '0.1%', reference: 'last-release' })).toEqual([]);
    expect(problems({ metric: 'psnr', limit: '0.1%', aggregate: 'p99' })).toEqual([]);
    const allowed = allowed_tests => problems({ metric: 'psnr', kind: 'per_test_min', limit: '20', allowed_tests });
    expect([allowed('2'), allowed('5%'), allowed('2.5 %'), allowed('')]).toEqual([[], [], [], []]);
    expect([allowed('2.5'), allowed('-1'), allowed('a few')].map(found => found.length)).toEqual([1, 1, 1]);
  });

  test('suggestions', () => {
    const names = (typed, listed = []) => suggested_metrics(known, typed, listed).map(({ metric }) => metric);
    // no texts
    expect(names('')).toEqual(['psnr', 'latency_p50', 'latency_p99', 'frames', 'found_target']);
    expect(names('F')).toEqual(['frames', 'found_target']);
    expect(names('p9')).toEqual(['latency_p99']);
    // those that start with it first
    expect(names('p')).toEqual(['psnr', 'latency_p50', 'latency_p99']);
    expect(names('la', ['latency_p50'])).toEqual(['latency_p99']);
    expect(matched_metrics({ ...new_rule(), metric: 'psnr, latency_*' }, known)).toEqual([{ pattern: 'latency_*', metrics: ['latency_p50', 'latency_p99'] }]);
  });

  test('rules on several metrics, or patterns, show on each', () => {
    const rows = quality_rows({ recap: many, form: form_from_metrics(null), reference: null, gate: { rules: [{ metric: ['psnr', 'latency_*', 'gone'], per_test_max_regression: '9%' }] } });
    expect(rows.filter(row => row.rules.length > 0).map(row => row.metric)).toEqual(['psnr', 'latency_p50', 'latency_p99', 'gone']);
    expect(rows.map(row => row.metric)).not.toContain('latency_*');
  });
});


describe('the table', () => {
  const json = data => Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  const renderPage = (page_settings, page_recap = recap()) => {
    let current = page_settings;
    const sent = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
      const { pathname } = new URL(url, 'http://localhost');
      if (init.method === 'POST') {
        sent.push([pathname, JSON.parse(init.body)]);
        current = { ...current, metrics: JSON.parse(init.body).metrics };
        return json(current);
      }
      return json(pathname === '/api/v1/project/metrics' ? page_recap : pathname === '/api/v1/project/settings' ? current : {});
    });
    const pathname = `/${project}/admin/gate`;
    act(() => history.replace(pathname));
    const { match } = matchRoutes(routes, pathname);
    renderWithProviders(<HistoryRouter history={history}><RouteMatch match={match}><GatePage/></RouteMatch></HistoryRouter>, { user: { is_logged: true, user_id: 2, user_name: 'alice' } });
    return sent;
  };
  const table = () => screen.findByRole('table', { name: 'Metrics' });
  const names = async () => within(await table()).getAllByRole('rowheader').map(cell => cell.textContent);
  const cells = async name => within(within(await table()).getByRole('rowheader', { name }).closest('tr')).getAllByRole('cell').map(cell => cell.textContent);

  beforeEach(() => toaster.show.mockClear());
  afterEach(() => vi.restoreAllMocks());

  it('shows what the project measures, read-only for those who are not owners', async () => {
    renderPage(settings({ can_manage: false, metrics: { key: ['psnr'], definitions: {} }, gate: { rules: [{ metric: 'psnr', max_regression: '1%' }] } }));
    expect(await names()).toEqual(['PSNR psnr', 'runtime', 'verdict', 'frames']);
    expect(await cells('PSNR psnr')).toEqual(['★ 1', 'higher', '–', '31.2 dB median, 18 runs', '≥ 30 dB', 'if worse by over 1%']);
    expect(await cells('verdict')).toEqual(['', '–', '–', 'ship 16 · hold 2 18 runs', '–', '–']);
    expect((await cells('frames'))[1]).toBe('not declared');
    expect(screen.getByRole('link', { name: 'Faster denoiser' })).toHaveAttribute('href', `/${project}/commit/${'a'.repeat(40)}?batch=default`);
    expect(within(await table()).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save the metrics' })).not.toBeInTheDocument();
  });

  it('owners choose the key metrics, their order and directions', async () => {
    const sent = renderPage(settings());
    expect(await screen.findByText(/Nobody chose key metrics/)).toBeInTheDocument();
    const save = screen.getByRole('button', { name: 'Save the metrics' });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Key metric: psnr' }));
    fireEvent.click(screen.getByRole('button', { name: 'Key metric: frames' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Which way is better for frames' }), { target: { value: 'higher' } });
    // with the keyboard, then dragged
    fireEvent.keyDown(screen.getByRole('button', { name: 'Move frames' }), { key: 'ArrowUp' });
    expect((await names()).slice(0, 2)).toEqual(['frames', 'PSNR psnr']);
    const row = name => within(screen.getByRole('table', { name: 'Metrics' })).getByRole('rowheader', { name }).closest('tr');
    fireEvent.dragStart(row('PSNR psnr'));
    fireEvent.dragOver(row('frames'));
    fireEvent.drop(row('frames'));
    expect((await names()).slice(0, 2)).toEqual(['PSNR psnr', 'frames']);
    fireEvent.click(save);
    await waitFor(() => expect(sent).toEqual([['/api/v1/project/settings/metrics', { project, metrics: { key: ['psnr', 'frames'], definitions: { frames: { smaller_is_better: false } } } }]]));
    await waitFor(() => expect(toaster.show).toHaveBeenCalled());
    expect(save).toBeDisabled();
  });

  it('owners choose whether failed runs count', async () => {
    const sent = renderPage(settings());
    fireEvent.click(await screen.findByLabelText(/Count failed runs/));
    fireEvent.click(screen.getByRole('button', { name: 'Save the metrics' }));
    await waitFor(() => expect(sent).toEqual([['/api/v1/project/settings/metrics', { project, metrics: { key: [], definitions: {}, count_failed_runs: true } }]]));
  });

  it('owners choose how much change is tolerated', async () => {
    const sent = renderPage(settings());
    const input = await screen.findByRole('textbox', { name: 'Tolerance of psnr' });
    const save = screen.getByRole('button', { name: 'Save the metrics' });
    fireEvent.change(input, { target: { value: '2 percent' } });
    expect(input).toBeInvalid();
    expect(save).toBeDisabled();
    // in another unit, it would do nothing
    fireEvent.change(input, { target: { value: '2 ms' } });
    expect(input).toBeInvalid();
    expect(save).toBeDisabled();
    fireEvent.change(input, { target: { value: ' 2 %' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Tolerance of runtime' }), { target: { value: '0.1' } });
    expect(screen.getByText('± 0.1 s')).toBeInTheDocument();
    // labels have no size
    expect(screen.queryByRole('textbox', { name: 'Tolerance of verdict' })).not.toBeInTheDocument();
    fireEvent.click(save);
    await waitFor(() => expect(sent).toEqual([['/api/v1/project/settings/metrics', { project, metrics: { key: [], definitions: { psnr: { tolerance: '2%' }, runtime: { tolerance: 0.1 } } } }]]));
  });

  it('starts a gate rule from a metric', async () => {
    renderPage(settings());
    fireEvent.click(await screen.findByRole('button', { name: 'Add a gate rule on runtime' }));
    const rule = within(screen.getByRole('group', { name: 'Rule 1' }));
    expect(rule.getByRole('combobox', { name: 'Metric' })).toHaveValue('runtime');
    expect(rule.getByRole('textbox', { name: 'Limit' })).toHaveFocus();
  });

  it('suggests the metrics in the rules, with the keyboard or a click', async () => {
    const sent = renderPage(settings({ gate: { rules: [{ metric: 'psnr', max_regression: '1%' }] } }));
    const field = within(await screen.findByRole('group', { name: 'Rule 1' })).getByRole('combobox', { name: 'Metric' });
    await screen.findByRole('table', { name: 'Metrics' });
    const options = () => screen.queryAllByRole('option').filter(option => option.closest('[role="listbox"]')).map(option => option.querySelector('code').textContent);
    const type = text => { fireEvent.change(field, { target: { value: text } }); };
    expect(field).toHaveAttribute('aria-expanded', 'false');
    // a click shows the others
    fireEvent.click(field);
    expect(options()).toEqual(['runtime', 'frames']);
    fireEvent.keyDown(field, { key: 'Escape' });
    expect(options()).toEqual([]);
    type('psnr, fr');
    // not one that no run returned: they're typing
    expect(screen.queryByText(/No run returned/)).not.toBeInTheDocument();
    expect(options()).toEqual(['frames']);
    fireEvent.keyDown(field, { key: 'ArrowDown' });
    expect(field).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: /^frames/ }).id);
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(field).toHaveValue('psnr, frames');
    expect(options()).toEqual([]);
    expect(screen.getByText(/^Which way is better for frames/)).toBeInTheDocument();
    type('psnr, run');
    fireEvent.click(screen.getByRole('option', { name: /^runtime/ }));
    expect(field).toHaveValue('psnr, runtime');
    type('psnr, typo');
    fireEvent.blur(field);
    expect(screen.getByText('No run returned typo in the latest results.')).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it('shows the first of many metrics, and those that matter', async () => {
    const metrics = Array.from({ length: 40 }, (_, i) => number(`bench/${i}`, i));
    renderPage(settings({ gate: { rules: [{ metric: 'bench/39', max: 100 }] } }), recap({ metrics, total: 40 }));
    const shown = await names();
    expect(shown).toHaveLength(20);
    expect(shown.at(-1)).toBe('bench/39');
    fireEvent.click(screen.getByRole('button', { name: 'Show all 40 metrics' }));
    expect(await names()).toHaveLength(40);
    fireEvent.change(screen.getByRole('searchbox', { name: 'Filter the metrics' }), { target: { value: 'h/3' } });
    expect(await names()).toHaveLength(11);
  });

  it('says so without results', async () => {
    renderPage(settings(), recap({ batch: null, metrics: [], total: 0, default_key: { source: 'automatic', metrics: [] } }));
    expect(await screen.findByText('This project has no results yet: its metrics will show here.')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Metrics' })).not.toBeInTheDocument();
  });
});
