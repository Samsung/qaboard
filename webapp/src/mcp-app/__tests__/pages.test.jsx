/**
 * The pages of the app of `qa mcp`, from what `browse` and the tools answer (qaboard/evidence/browse.py, runs.py):
 * where a click goes, and what is asked for. In a real host: tests/mcp_app/. Run with: cd webapp && npm test -- mcp-app
 */
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { host, callTool, openLink, ask } = vi.hoisted(() => ({ host: { current: {} }, callTool: vi.fn(), openLink: vi.fn(), ask: vi.fn() }));
vi.mock('../host', async original => ({ ...await original(), callTool, openLink, ask, useHost: () => host.current, refresh: vi.fn(), setDisplayMode: vi.fn() }));

import { App } from '../App';
import { valuesOf } from '../Tuning';
import { reduce, routeOf } from '../nav';

const SHA = 'a1b2c3d400000000000000000000000000000000', REF = 'f9e8d7c600000000000000000000000000000000';
const can = ['browse', 'thumbnails', 'tuning_results'];
const psnr = { metric: 'psnr', label: 'PSNR', suffix: ' dB', scale: 1, smaller_is_better: false, target: 27 };
const runs = [
  { run_id: 1, input: 'night/01', configs: ['base'], status: 'finished', seconds: 3, new: [30.5], ref: [29.5], same: [], reference_run_id: 11 },
  { run_id: 2, input: 'night/02', configs: ['base'], status: 'failed', reason: 'crashed', new: [null], ref: [28], same: [], reference_run_id: 12 },
  { run_id: 3, input: 'day/01', configs: ['base'], status: 'missed', seconds: 5, new: [25.5], ref: [28.5], same: [], reference_run_id: 13 },
];
const batch = { view: 'batch', can, project: 'group/repo', status: 'complete', messages: [], commit: { id: SHA, batch: 'default', branch: 'feature', message: 'Faster', committer: 'alice', date: '2026-11-10T10:00:00Z' },
  batches: [{ label: 'default', runs: 3 }, { label: '@bob| tuning', runs: 12 }], reference: { id: REF, name: 'main' }, metrics: [psnr], params: [], runs, count: 3, links: { commit: 'https://qa/commit' } };
const compare = { view: 'compare', can, project: 'group/repo', status: 'complete', commit: { id: SHA, batch: 'default', message: 'Faster', runs: { total: 3 } }, reference: { id: REF, name: 'main' }, reference_asked: 'main',
  metrics: [{ ...psnr, new: 28, ref: 28.5, delta: -0.5, delta_relative: -0.0175, median: 'worse', tests: { better: 1, worse: 1, same: 0 } }],
  movers: [{ metric: 'psnr', regressions: [{ run_id: 3, reference_run_id: 13, test: 'day/01', new: 25.5, ref: 28.5, delta_relative: -0.105 }], improvements: [] }], failed: 1, new_failures: 1, missed: 1, new_misses: 1, links: { metrics_diff: 'https://qa/diff' } };
const run = id => ({ view: 'run', can, project: 'group/repo', commit: SHA, batch: 'default', run_id: id, input: runs[id - 1].input, test: runs[id - 1].input, configs: ['base'], status: runs[id - 1].status, reason: runs[id - 1].reason,
  reference_run_id: 10 + id, reference: { commit: REF, batch: 'default', status: 'finished', test: runs[id - 1].input }, metrics: [{ ...psnr, new: 25.5, ref: 28.5, delta: -3, delta_relative: -0.105, verdict: 'worse', on_target: false }], texts: {},
  params: [{ name: 'denoise', new: 2, ref: 1, changed: true }], configurations: ['base'], files: [{ path: 'notes.txt', type: 'text', change: 'changed', declared: 'Notes' }, { path: 'other.txt', type: 'text' }], links: { run: 'https://qa/run' } });
const project = { view: 'project', can, project: 'group/repo', description: 'Denoises photos', reference_branch: 'main', branches: ['main', 'feature'], commits: [
  { commit: SHA, branch: 'feature', date: '2026-11-10T10:00:00Z', committer: 'alice', message: 'Faster', batches: [{ label: 'default', runs: 3, failed: 1, missed: 1, unfinished: 0, metrics: { psnr: 28 } }] },
  { commit: REF, branch: 'main', date: '2026-11-09T10:00:00Z', committer: 'bob', message: 'Baseline', batches: [{ label: 'default', runs: 3, failed: 0, metrics: { psnr: 28.5 } }] }],
  more: false, milestones: [{ label: 'v1', name: 'v1', commit: REF, batch: 'default', shared: true }], metrics: [psnr], shown_metrics: ['psnr'], links: {} };
const home = { view: 'home', can, user: { user_name: 'alice', full_name: 'Alice' }, projects: [{ project: 'group/repo', description: 'Denoises photos', commits: 3, activity: [0, 2], latest: '2026-11-10T10:00:00Z' }, { project: 'other/old' }], batches: [], milestones: [], links: {} };
const tuning = { view: 'tuning', can, project: 'group/repo', commit: { id: SHA, batch: 'tuning' }, params: ['denoise'], metrics: [psnr], ranked_by: 'psnr', count: 3, runs: 6, failed: 0, unfinished: 0, tests: 2,
  combinations: [2, 1, 0.5].map((denoise, i) => ({ params: { denoise }, rank: i + 1, runs: 2, tests: 2, failed: 0, metrics: { psnr: 30.5 - i } })),
  effects: [{ name: 'denoise', values: [{ value: 0.5, mean: 28.5, combinations: 1 }, { value: 1, mean: 29.5, combinations: 1 }, { value: 2, mean: 30.5, combinations: 1 }], share: 1, best: 2 }], edges: ['denoise'], reference: null, links: {} };

const answers = (name, args) => {
  if (name === 'compare') return compare;
  if (name === 'failures') return { view: 'failures', project: 'group/repo', commit: SHA, label: 'default', runs: 3, failed: 1, missed: 0, misses: [], groups: [{ signature: 'ValueError: bad', runs: [{ run_id: 2, test: 'night/02', reference_failed: false }], excerpt: 'Traceback' }], links: {} };
  if (name === 'read_output') return { view: 'content', kind: 'text', run_id: args.run_id, path: args.path, new: `content of ${args.path}`, reference: null, links: {} };
  if (name === 'prepare_tuning') return { view: 'link', url: 'https://qa/form', project: args.project, commit: args.commit, tests: 4 };
  if (name === 'browse') return { home, project, batch, run: run(Number(args.run_id) || 1), runs: { view: 'runs', project: 'group/repo', metrics: [psnr], runs: [], query: {}, labels: [], links: {} }, open: batch }[args.page];
  return null;
};
const open = data => {
  host.current = { context: { theme: 'light' }, capabilities: { serverTools: {} }, result: { content: [{ type: 'text', text: 'as text' }], structuredContent: data }, received: 1, refreshed: 0 };
  return render(<App/>);
};
const calls = () => callTool.mock.calls.map(([name, args]) => [name, args]);
const tab = name => screen.getByRole('tab', { name });
const heading = () => screen.getByRole('heading', { level: 2 });

beforeEach(() => {
  for (const mock of [callTool, openLink, ask]) mock.mockReset();
  callTool.mockImplementation(async (name, args) => {
    const structuredContent = answers(name, args);
    if (!structuredContent) throw new Error(`no ${name}`);
    return { content: [{ type: 'text', text: '' }], structuredContent };
  });
});

describe('the app', () => {
  it('shows a comparison without asking for more, and goes on from it', async () => {
    open(compare);
    expect(heading()).toHaveTextContent('Faster');
    expect(calls()).toEqual([]);
    fireEvent.click(tab(/Runs/));
    // the page of the runs, on what was compared
    expect(await screen.findByText('night/02')).toBeInTheDocument();
    expect(calls()).toEqual([['browse', { page: 'batch', project: 'group/repo', commit: SHA, label: 'default', reference: 'main' }]]);
    fireEvent.click(screen.getByRole('button', { name: 'Failed 1' }));
    expect(screen.queryByText('night/01')).not.toBeInTheDocument();
    // a run, then the next of the table it was opened from
    fireEvent.click(screen.getByRole('button', { name: 'All' }));
    fireEvent.click(screen.getByText('night/01'));
    expect(await screen.findByText('content of notes.txt')).toBeInTheDocument();
    expect(calls()).toContainEqual(['browse', { page: 'run', run_id: 1, reference_run_id: 11 }]);
    expect(screen.getByText('1 of 3')).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: 'j' });
    expect(await screen.findByText('crashed')).toBeInTheDocument();
    // a failed run opens on its log
    expect(tab('Log')).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText('content of log.txt')).toBeInTheDocument();
    // back: the runs, as they were
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(tab(/Runs/)).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Forward' }));
    expect(await screen.findByText('crashed')).toBeInTheDocument();
  });

  it('says where we are, and goes up', async () => {
    open(run(3));
    const crumbs = within(screen.getByRole('navigation', { name: 'Where you are' }));
    expect(crumbs.getAllByRole('button').map(b => b.textContent)).toEqual(['QA-Board', 'group/repo', 'a1b2c3d4', 'day/01']);
    fireEvent.click(crumbs.getByRole('button', { name: 'group/repo' }));
    expect(await screen.findByText('Denoises photos')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Faster' }));
    expect(await screen.findByText(/tests that moved most/)).toBeInTheDocument();
    expect(calls()).toContainEqual(['compare', { project: 'group/repo', commit: SHA, label: 'default' }]);
  });

  it('opens the history on the runs a project has', async () => {
    const nightly = { ...project, commits: project.commits.map(c => ({ ...c, batches: [{ label: 'nightly', runs: 3 }, { label: '@bob| x', runs: 1 }].slice(0, c.commit === SHA ? 2 : 1) })) };
    open(nightly);
    fireEvent.click(tab('History'));
    await vi.waitFor(() => expect(calls().at(-1)).toEqual(['metric_history', { project: 'group/repo', label: 'nightly', limit: 200, days: 90 }]));
    fireEvent.change(screen.getByRole('combobox', { name: 'Label' }), { target: { value: '@bob| x' } });
    await vi.waitFor(() => expect(calls().at(-1)[1]).toMatchObject({ label: '@bob| x' }));
  });

  it('goes to projects, commits and links', async () => {
    open(home);
    const box = screen.getByRole('combobox', { name: 'Go to' });
    fireEvent.keyDown(document.body, { key: '/' });
    expect(box).toHaveFocus();
    fireEvent.change(box, { target: { value: 'rep' } });
    expect(await screen.findByRole('option', { name: /group\/repo/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /old/ })).not.toBeInTheDocument();
    fireEvent.change(box, { target: { value: 'https://qa/group/repo/commit/a1b2' } });
    await act(async () => { fireEvent.keyDown(box, { key: 'Enter' }); });
    expect(calls()).toContainEqual(['browse', { page: 'open', url: 'https://qa/group/repo/commit/a1b2' }]);
    expect(heading()).toHaveTextContent('Faster');
  });

  it('compares with something else', async () => {
    open(batch);
    fireEvent.click(tab(/Runs/));
    fireEvent.click(screen.getByRole('button', { name: /vs main/ }));
    fireEvent.click(await screen.findByRole('button', { name: /^v1/ }));
    await vi.waitFor(() => expect(calls().at(-1)).toEqual(['browse', { page: 'batch', project: 'group/repo', commit: SHA, label: 'default', reference: 'v1' }]));
    expect(await screen.findByRole('option', { name: 'bob · tuning (12)' })).toBeInTheDocument();
  });

  it('opens runs without a commit on what they have: nothing compares them', async () => {
    const answer = callTool.getMockImplementation(), local = '<local:chloe>';
    callTool.mockImplementation(async (name, args) => args.commit === local && args.page === 'batch' ? { structuredContent: { ...batch, commit: { id: local, message: local }, reference: null, messages: ['These runs have no commit. To see their results, call `runs_table`.'] } } : answer(name, args));
    open({ ...project, commits: [{ ...project.commits[0], commit: local, message: local, batches: [{ label: '@chloe| default', runs: 3 }] }] });
    fireEvent.click(screen.getByRole('button', { name: 'local:chloe' }));
    expect(await screen.findByText('night/01')).toBeInTheDocument();
    expect(heading()).toHaveTextContent('Runs without a commit');
    // what is said to agents isn't for people
    expect(screen.getByText(/These runs have no commit/).parentElement).not.toHaveTextContent('runs_table');
    expect(screen.queryByRole('tab', { name: 'Overview' })).not.toBeInTheDocument();
    expect(calls()).toEqual([['browse', { page: 'batch', project: 'group/repo', commit: local, label: '@chloe| default' }]]);
  });

  it('shows what failed, and a run\'s settings and metrics', async () => {
    open(compare);
    fireEvent.click(tab(/Problems/));
    expect(await screen.findByText('ValueError: bad')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /night\/02/ }));
    expect(await screen.findByText('crashed')).toBeInTheDocument();
    fireEvent.click(tab('Details'));
    expect(screen.getByText('denoise').closest('tr')).toHaveTextContent('denoise21');
    fireEvent.click(tab(/Metrics/));
    expect(screen.getByText('27.00 dB')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ask why' }));
    expect(ask.mock.lastCall[0]).toMatch(/Why did run 2 \(the test "night\/02"\) of "group\/repo" fail/);
  });

  it('shows a tuning, and prepares the next one: people start it', async () => {
    open(tuning);
    expect(screen.getByText(/Best PSNR of 3 combinations/).parentElement).toHaveTextContent('denoise 2');
    expect(screen.getByText(/at the edge of what was tried/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Try other values/ }));
    const form = within(screen.getByRole('group', { name: 'Values to try' }));
    expect(form.getByRole('button', { name: /Prepare 3/ })).toBeDisabled();
    fireEvent.change(form.getByLabelText('Batches'), { target: { value: 'night, day' } });
    fireEvent.change(form.getByLabelText('Values of denoise'), { target: { value: '2, 4' } });
    fireEvent.click(form.getByRole('button', { name: /Prepare 2/ }));
    fireEvent.click(await form.findByRole('button', { name: /Open the form/ }));
    expect(calls().at(-1)).toEqual(['prepare_tuning', { project: 'group/repo', commit: SHA, batches: ['night', 'day'], parameters: { denoise: [2, 4] } }]);
    expect(openLink).toHaveBeenCalledExactlyOnceWith('https://qa/form');
    expect(valuesOf('1, 0.5,, true, fast')).toEqual([1, 0.5, true, 'fast']);
    // the runs of a combination
    fireEvent.click(screen.getAllByRole('row').find(row => row.cells?.[0].textContent.trim() === '2'));
    expect(await screen.findByRole('searchbox', { name: 'Filter runs' })).toHaveValue('denoise=1');
  });

  it('shows the image of every run, with what tells the runs of a tuning apart', async () => {
    const answer = callTool.getMockImplementation();
    callTool.mockImplementation(async (name, args) => name === 'look_at_output' ? { structuredContent: { view: 'files', files: [{ path: 'out.png', type: 'image' }, { path: 'a.txt', type: 'text' }] } }
      : name === 'thumbnails' ? { structuredContent: { view: 'thumbnails', path: args.path, images: args.run_ids.map(run_id => ({ run_id, image: run_id === 1 ? 'https://elsewhere/x.png' : 'data:image/jpeg;base64,AAAA' })) } } : answer(name, args));
    open({ ...batch, params: ['denoise'], runs: runs.map((r, i) => ({ ...r, params: { denoise: i } })) });
    fireEvent.click(tab('Images'));
    expect(await screen.findByText('denoise 1')).toBeInTheDocument();
    // asked for once the tiles are there
    await vi.waitFor(() => expect(calls()).toContainEqual(['thumbnails', { run_ids: [1, 11, 2, 12, 3, 13], path: 'out.png', size: 320 }]));
    // images that the server made, never addresses
    await vi.waitFor(() => expect(document.querySelectorAll('.qa-tile img')).toHaveLength(5));
    fireEvent.click(screen.getByRole('button', { name: 'New' }));
    await vi.waitFor(() => expect(calls().at(-1)).toEqual(['thumbnails', { run_ids: [1, 2, 3], path: 'out.png', size: 320 }]));
  });

  it('stays with what an older qa answers', () => {
    const { can: _, ...older } = compare;
    open(older);
    expect(screen.queryByRole('combobox', { name: 'Go to' })).not.toBeInTheDocument();
    expect(heading()).toHaveTextContent('group/repo a1b2c3d4 vs main');
  });

  it('says why a page can\'t show, and survives answers it doesn\'t expect', async () => {
    callTool.mockRejectedValue(new Error('No commit there'));
    open(home);
    fireEvent.click(screen.getByText('group/repo'));
    expect(await screen.findByRole('alert')).toHaveTextContent('No commit there');
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByText('Projects')).toBeInTheDocument();
    const odd = { view: 'batch', can, project: 'p', commit: { id: SHA, message: { a: 1 } }, runs: ['x', { run_id: '<b>', input: { b: 2 }, new: 'no', params: 3 }], metrics: [null, { metric: {} }], batches: 'none' };
    const { container } = open(odd);
    expect(container.querySelector('b')).toBeNull();
    expect(within(container).getByRole('navigation', { name: 'Where you are' })).toBeInTheDocument();
  });
});

describe('routes', () => {
  it('come from the answers of the tools', () => {
    expect(routeOf(compare)).toMatchObject({ page: 'batch', tab: 'overview', project: 'group/repo', commit: SHA, label: 'default', reference: 'main' });
    expect(routeOf(run(1))).toMatchObject({ page: 'run', run_id: 1, reference_run_id: 11 });
    expect(routeOf({ view: 'history', project: 'p' })).toMatchObject({ page: 'project', tab: 'history' });
    for (const data of [undefined, { view: 'table' }, { view: 'compare', project: 3 }, { view: 'run', run_id: { a: 1 } }]) expect(routeOf(data)).toBeNull();
  });
  it('go back and forward', () => {
    let state = { stack: [{ page: 'home' }], at: 0 };
    for (const action of [{ type: 'go', route: { page: 'project' } }, { type: 'patch', patch: { tab: 'runs' } }, { type: 'go', route: { page: 'run' } }, { type: 'back' }]) state = reduce(state, action);
    expect(state.stack[state.at]).toEqual({ page: 'project', tab: 'runs' });
    expect(reduce(state, { type: 'forward' }).at).toBe(2);
    // elsewhere: what was ahead is forgotten
    expect(reduce(state, { type: 'go', route: { page: 'batch' } }).stack.map(r => r.page)).toEqual(['home', 'project', 'batch']);
  });
});
