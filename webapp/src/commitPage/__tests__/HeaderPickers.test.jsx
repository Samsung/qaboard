// The commit page header's picker: a row's field opens it, with the commits, the recent batches and the milestones in
// tabs, and a box that finds in all of them. Picking puts it in that row; Shift+Enter in the other row, Alt+Enter keeps
// what new showed as the reference. "+ Reference" opens it too, to add one.
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { ComparisonProvider } from '../../comparison/useComparison';
import { history, matchRoutes, RouteMatch } from '../../routing/router';
import { routes } from '../../routing/routes';
import { makeQueryClient } from '../../test-utils';
import { milestonesQuery, index_milestones } from '../../milestones/api';
import { ComparisonHeader } from '../ComparisonHeader';
import { toaster } from '../../toaster';

const a = 'a'.repeat(40), b = 'b'.repeat(40), c = 'c'.repeat(40), d = 'd'.repeat(40);
const authors = { [b]: 'Lin Okafor', [c]: 'Lin Okafor' };
const branches = { [a]: 'feature/denoise', [b]: 'master', [c]: 'master', [d]: 'feature/denoise' };
// this year's dates: names say the others' year
const year = new Date().getFullYear();
const commit = id => ({
  id, branch: branches[id], message: `Commit ${id.slice(0, 3)}`, committer_name: authors[id] ?? 'Ada', authored_datetime: `${year}-09-0${'abcd'.indexOf(id[0]) + 1}T10:00:00Z`, data: {},
  batches: { default: { id: 1, label: 'default', valid_outputs: 3, failed_outputs: 0, outputs: {} }, nightly: { id: 2, label: 'nightly', valid_outputs: 9, failed_outputs: 1, outputs: {} } },
});
const batch = (id, label, origin, commit_id, project = 'p') => ({
  id, label, origin, project, valid_outputs: 4, failed_outputs: 0, pending_outputs: 0, latest_output_datetime: '2026-09-05T10:00:00',
  commit: { id: commit_id, branch: branches[commit_id], message: `Commit ${commit_id.slice(0, 3)}`, committer_name: authors[commit_id] ?? 'Ada' },
});
const my_batches = [
  batch(11, '@ada| sweep', 'local', d),
  batch(12, 'default', 'ci', a),
  batch(13, 'tune', 'webapp', c, 'other/project'),
];
const others_batches = [batch(14, 'denoise', 'webapp', c)];
const lin_batches = [batch(15, 'default', 'ci', b), others_batches[0]];

let requests;
// same_inputs: the batches that ran the inputs of the new results
// commit_projects: those with runs of the commit; projects: all those people can see
const show = (url, { same_inputs = [], commit_projects = [], projects = {}, logged = true, milestones = [], slow = {}, missing, project = { reference_branch: 'master' } } = {}) => {
  requests = [];
  vi.stubGlobal('fetch', vi.fn(async input => {
    const { pathname, searchParams } = new URL(input, 'http://localhost');
    requests.push(`${pathname}?${searchParams}`);
    await slow[pathname];
    if (pathname === '/api/v1/user/me/') return new Response(JSON.stringify(logged ? { is_authenticated: true, user_id: 1, user_name: 'ada', status: 'active' } : {}));
    if (pathname === '/api/v1/commit-projects') return new Response(JSON.stringify(commit_projects));
    if (pathname.startsWith('/api/v1/projects')) return new Response(JSON.stringify(projects));
    if (pathname.startsWith('/api/v1/project/branches')) return new Response(JSON.stringify(['master', 'feature/denoise', 'feature/other'].filter(name => name.includes(searchParams.get('q') ?? ''))));
    if (pathname.startsWith('/api/v1/project')) return new Response(JSON.stringify({ git: {}, qatools_config: { project } }));
    if (pathname === '/api/v1/batches' && searchParams.get('same_inputs_as')) return new Response(JSON.stringify(same_inputs));
    if (pathname === '/api/v1/batches') {
      // like the server: ?project= and ?scope=mine both filter
      const origin = searchParams.get('origin');
      const project = searchParams.get('project');
      const person = searchParams.get('person')?.toLowerCase();
      const listed = searchParams.get('scope') === 'mine' ? my_batches
        : person ? ('lin okafor'.includes(person) ? lin_batches : [])
        : [...my_batches, ...others_batches];
      return new Response(JSON.stringify(listed.filter(b => (!origin || origin.split(',').includes(b.origin)) && (!project || b.project === project))));
    }
    if (pathname === '/api/v1/commits') {
      const author = searchParams.get('q')?.match(/^author:"(.*)"$/)?.[1].toLowerCase();
      if (author) return new Response(JSON.stringify([d, c, b, a].map(commit).filter(({ committer_name }) => committer_name.toLowerCase().includes(author))));
      const prefix = (searchParams.get('q') ?? '').replace('id:', '');
      return new Response(JSON.stringify([a, b, c, d].filter(id => prefix && id.startsWith(prefix)).map(commit)));
    }
    const branch = pathname.match(/^\/api\/v1\/commits\/(.+)$/)?.[1];
    if (branch) return new Response(JSON.stringify([d, a, c, b].filter(id => branches[id] === branch).map(commit)));
    const id = pathname.match(/^\/api\/v1\/commit\/(\w+)$/)?.[1];
    if (id && id === missing) return new Response('{}', { status: 404 });
    if (id) return new Response(JSON.stringify(commit(id)));
    if (pathname === '/api/v1/commit/') return new Response(JSON.stringify(commit(searchParams.get('branch') === 'feature/denoise' ? d : b)));
    return new Response('{}');
  }));
  act(() => history.replace(url));
  const queryClient = makeQueryClient();
  queryClient.setQueryData(milestonesQuery('p').queryKey, index_milestones(milestones));
  const Page = () => {
    const { pathname } = useLocation();
    const { match } = matchRoutes(routes, pathname);
    return <RouteMatch match={match}><ComparisonProvider><ComparisonHeader/></ComparisonProvider></RouteMatch>;
  };
  render(<QueryClientProvider client={queryClient}><HistoryRouter history={history}><Page/></HistoryRouter></QueryClientProvider>);
};
const query = () => new URLSearchParams(window.location.search);
const header = () => within(screen.getByRole('region', { name: 'What we compare' }));
const listbox = () => screen.getByRole('listbox');
const foot = () => document.querySelector('.qa-picker-foot');
// opens the picker of the row whose field says `text`, maybe on a tab. Answers its search box
const openPicker = async (text, tab) => {
  fireEvent.click(await header().findByRole('button', { name: new RegExp(`${text}.*show other results`) }));
  const input = await screen.findByRole('combobox', { name: /Find a commit/ });
  if (tab) fireEvent.click(screen.getByRole('radio', { name: tab }));
  return input;
};
const release = { id: 1, project: 'p', commit: c, batch: 'nightly', filter: 'indoor', label: 'release 1.0', notes: 'Shipped', shared: true, updated_at: '2026-09-04T10:00:00Z' };
const best = { id: 2, project: 'p', commit: d, batch: 'default', label: 'best so far', group: 'tuning', is_mine: true, updated_at: '2026-09-05T10:00:00Z' };

beforeEach(() => {
  vi.spyOn(toaster, 'show').mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("the commits tab lists the branch's commits with runs, latest first, and picks one for its row", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const part = await header().findByRole('button', { name: /Commit aaa.*show other results/ });
  fireEvent.click(part);
  const input = await screen.findByRole('combobox', { name: /Find a commit/ });
  expect(input).toHaveFocus();
  const options = await within(listbox()).findAllByRole('option');
  expect(options.map(o => o.textContent)).toEqual([
    expect.stringContaining('Latest on feature/denoise'),
    expect.stringContaining('Latest on master'),
    expect.stringContaining('Commit ddd'),
    expect.stringContaining('Commit aaa'),
  ]);
  // the whole history of the branch, not its last days
  expect(requests.some(r => r.startsWith('/api/v1/commits/feature/denoise?') && r.includes('limit=15') && r.includes('from=2000'))).toBe(true);
  // the row's commit is the one highlighted, and says it's on the page as new
  expect(options[3]).toHaveAttribute('aria-selected', 'true');
  expect(options[3]).toHaveTextContent('new');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Enter replaces new');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('⇧ Enter replaces master');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Alt Enter replaces new, the current one goes to master');
  // ↑ then Enter: the commit above
  fireEvent.keyDown(input, { key: 'ArrowUp' });
  expect(options[2]).toHaveAttribute('aria-selected', 'true');
  expect(input).toHaveAttribute('aria-activedescendant', options[2].id);
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${d}`));
  expect(query().get('reference')).toBe(b);
});

test("a reference's commits tab: Latest puts the branch's latest commit in the reference", async () => {
  show(`/p/commit/${a}?reference=${c}`);
  const part = await header().findByRole('button', { name: /Commit ccc.*show other results/ });
  fireEvent.click(part);
  const latest = await screen.findByRole('option', { name: /Latest on master/ });
  // the reference, called by its branch and date
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Enter replaces master · Sep 3');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('⇧ Enter replaces new');
  // only new keeps what it showed
  expect(document.querySelector('.qa-picker-foot')).not.toHaveTextContent('the current one');
  fireEvent.click(latest);
  await waitFor(() => expect(query().get('reference')).toBe(b));
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test("a reference's picker starts with the batches that ran the same inputs, whichever the tab. Not new's", async () => {
  show(`/p/commit/${a}?reference=${b}`, { same_inputs: [{ ...others_batches[0], same_inputs: { shared: 8, total: 8 } }, { ...my_batches[0], same_inputs: { shared: 5, total: 8 } }] });
  await openPicker('Commit bbb');
  const first = await screen.findByRole('group', { name: 'Same inputs' });
  expect(within(first).getAllByRole('option').map(o => o.textContent)).toEqual([
    expect.stringMatching(/denoise.*8\/8 inputs/),
    expect.stringMatching(/sweep.*5\/8 inputs/),
  ]);
  expect(within(listbox()).getAllByRole('group')[0]).toBe(first);
  fireEvent.click(screen.getByRole('radio', { name: 'Recent batches' }));
  fireEvent.click(within(await screen.findByRole('group', { name: 'Same inputs' })).getAllByRole('option')[0]);
  await waitFor(() => expect(query().get('reference')).toBe(c));
  expect(query().get('batch_ref')).toBe('denoise');
  await openPicker('Commit aaa');
  await within(listbox()).findAllByRole('option');
  expect(screen.queryByRole('group', { name: 'Same inputs' })).toBeNull();
});

test('takes a commit id, checked by the server, or a branch name', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*show other results/ }));
  const input = await screen.findByRole('combobox', { name: /Find a commit/ });
  fireEvent.change(input, { target: { value: '0123456' } });
  const empty = () => document.querySelector('.qa-empty');
  await waitFor(() => expect(empty()).toHaveTextContent('No commit of p starts with 0123456, and nothing else matches.'));
  fireEvent.change(input, { target: { value: 'fff' } });
  // too short to be an id: branches
  await waitFor(() => expect(empty()).toHaveTextContent('No commit, branch, person, batch or milestone of p matches fff.'));
  fireEvent.change(input, { target: { value: 'cccc' } });
  const found = await screen.findByRole('option', { name: /Commit ccc/ });
  expect(found).toHaveAttribute('aria-selected', 'true');
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${c}`));

  fireEvent.click(await header().findByRole('button', { name: /Commit ccc.*show other results/ }));
  fireEvent.change(await screen.findByRole('combobox', { name: /Find a commit/ }), { target: { value: 'other' } });
  fireEvent.click(await screen.findByRole('option', { name: /feature\/other/ }));
  // its latest commit, from the server
  await waitFor(() => expect(requests).toContain('/api/v1/commit/?project=p&branch=feature%2Fother'));
});

test("finds commits by their author's name, next to branches", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*show other results/ }));
  const input = await screen.findByRole('combobox', { name: /Find a commit/ });
  // with spaces too: no branch has some
  fireEvent.change(input, { target: { value: 'lin ok' } });
  const group = await screen.findByRole('group', { name: 'Commits by lin ok' });
  expect(within(group).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('Commit ccc'), expect.stringContaining('Commit bbb')]);
  fireEvent.change(input, { target: { value: 'author:nobody' } });
  await waitFor(() => expect(document.querySelector('.qa-empty')).toHaveTextContent('No commit, branch, person, batch or milestone of p matches author:nobody.'));
  expect(requests.some(r => r.startsWith('/api/v1/project/branches') && r.includes('author'))).toBe(false);
  fireEvent.change(input, { target: { value: 'okafor' } });
  fireEvent.click(await screen.findByRole('option', { name: /Commit ccc/ }));
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${c}`));
});

test("the batches tab lists the batches of the commit's author, the CI's included", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  await openPicker('Commit bbb', 'Recent batches');
  await screen.findByRole('option', { name: /sweep/ });
  fireEvent.click(screen.getByRole('radio', { name: 'Lin Okafor’s' }));
  await waitFor(() => expect(within(listbox()).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('Commit bbb'), expect.stringContaining('Commit ccc')]));
  expect(requests).toContain('/api/v1/batches?project=p&person=Lin+Okafor&limit=30');
  expect(screen.getByRole('checkbox', { name: 'CI batches' })).toBeChecked();
});

test("no batches listed: it says the CI's aren't, and can show them", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const { getMockImplementation } = fetch;
  const answer = getMockImplementation.call(fetch);
  fetch.mockImplementation(input => input.includes('/api/v1/batches') && input.includes('origin=') ? Promise.resolve(new Response('[]')) : answer(input));
  await openPicker('Commit aaa', 'Recent batches');
  fireEvent.click(screen.getByRole('radio', { name: 'Everyone’s' }));
  expect(await screen.findByText(/No recent batches in this project/)).toHaveTextContent('The CI’s aren’t listed');
  fireEvent.click(screen.getByRole('button', { name: 'Show CI batches' }));
  expect((await within(listbox()).findAllByRole('option')).length).toBeGreaterThan(0);
  expect(screen.getByRole('checkbox', { name: 'CI batches' })).toBeChecked();
});

test('after a pick, the focus is back on what opened the picker', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const input = await openPicker('Commit bbb');
  await screen.findByRole('option', { name: /Latest on master/ });
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
  await waitFor(() => expect(document.activeElement).toHaveClass('qa-pick'));
});

const whose = () => within(screen.getByRole('radiogroup', { name: 'Whose batches' })).getAllByRole('radio').map(radio => radio.textContent);
test("typing a name finds that person's batches", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  await openPicker('Commit aaa', 'Recent batches');
  // your own commit: no scope for its author
  await screen.findByRole('option', { name: /sweep/ });
  expect(whose()).toEqual(['Yours', 'Everyone’s']);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'lin' } });
  // the CI's of their commits too, that aren't listed otherwise. Each batch is there once
  const group = await screen.findByRole('group', { name: 'Batches of people named lin' });
  expect(within(group).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('Commit bbb')]);
  expect(within(screen.getByRole('group', { name: 'Recent batches' })).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('Commit ccc')]);
});

test('the batches tab lists your recent batches in the project, without the CI’s unless asked, and says where they are on the page', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const input = await openPicker('Commit bbb', 'Recent batches');
  expect(input).toHaveFocus();
  let options = await within(listbox()).findAllByRole('option');
  // not those of other projects
  expect(options.map(o => o.textContent)).toEqual([expect.stringContaining('sweep')]);
  expect(requests).toContain('/api/v1/batches?scope=mine&project=p&origin=webapp%2Clocal&limit=30');
  // the CI's: the new results' batch is one of them
  fireEvent.click(screen.getByRole('checkbox', { name: 'CI batches' }));
  await waitFor(() => expect(within(listbox()).getAllByRole('option')).toHaveLength(2));
  options = within(listbox()).getAllByRole('option');
  expect(options[1]).toHaveTextContent(/defaultCI/);
  expect(options[1]).toHaveTextContent('new');
  // words filter them
  fireEvent.change(input, { target: { value: 'sweep' } });
  await waitFor(() => expect(within(listbox()).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('sweep')]));
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent(/Enter replaces master/);
  // the reference row: its commit and batch
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(query().get('reference')).toBe(d));
  expect(query().get('batch_ref')).toBe('@ada| sweep');
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test('everyone’s batches in the project: who ran them', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  await openPicker('Commit aaa', 'Recent batches');
  await screen.findByRole('option', { name: /sweep/ });
  fireEvent.click(screen.getByRole('radio', { name: 'Everyone’s' }));
  // theirs too, still not those of other projects
  await waitFor(() => expect(within(listbox()).getAllByRole('option')).toHaveLength(2));
  expect(within(listbox()).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('sweep'), expect.stringContaining('Commit ccc')]);
  expect(requests).toContain('/api/v1/batches?project=p&origin=webapp%2Clocal&limit=30');
});

test('signed out, the batches tab lists the project’s batches', async () => {
  show(`/p/commit/${a}?reference=${b}`, { logged: false });
  await openPicker('Commit aaa', 'Recent batches');
  // no "Yours": the author's, or everyone's
  expect(whose()).toEqual(['Ada’s', 'Everyone’s']);
  await waitFor(() => expect(requests).toContain('/api/v1/batches?project=p&origin=webapp%2Clocal&limit=30'));
});

test("from new, Shift+Enter puts the commit in the reference compared, new stays", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*show other results/ }));
  const input = await screen.findByRole('combobox', { name: /Find a commit/ });
  await screen.findByRole('option', { name: /Commit ddd/ });
  fireEvent.keyDown(input, { key: 'ArrowUp' });
  fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
  await waitFor(() => expect(query().get('reference')).toBe(d));
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test("from new, Alt+Enter shows the commit as new and keeps what new showed as the reference", async () => {
  show(`/p/commit/${a}?reference=${b}&batch=nightly`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*show other results/ }));
  const input = await screen.findByRole('combobox', { name: /Find a commit/ });
  await screen.findByRole('option', { name: /Commit ddd/ });
  fireEvent.keyDown(input, { key: 'ArrowUp' });
  fireEvent.keyDown(input, { key: 'Enter', altKey: true });
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${d}`));
  // with its batch
  expect(query().get('reference')).toBe(a);
  expect(query().get('batch_ref')).toBe('nightly');
});

test("the highlighted option's button puts it in the other row: from a reference, in new", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit bbb.*show other results/ }));
  // the reference's branch, master
  const option = await screen.findByRole('option', { name: /Commit ccc/ });
  fireEvent.mouseMove(option);
  expect(option).toHaveAttribute('aria-selected', 'true');
  fireEvent.click(within(option).getByText('as new'));
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${c}`));
  expect(query().get('reference')).toBe(b);
});

test("a reference's commits tab also lists the commits of new's branch", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit bbb.*show other results/ }));
  await screen.findByRole('option', { name: /Commit ccc/ });
  expect(screen.queryByRole('option', { name: /Commit ddd/ })).toBeNull();
  fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Whose branch' })).getByRole('radio', { name: 'feature/denoise · new' }));
  fireEvent.click(await screen.findByRole('option', { name: /Commit ddd/ }));
  await waitFor(() => expect(query().get('reference')).toBe(d));
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test("on the same branch, only the project's reference branch is offered too", async () => {
  show(`/p/commit/${a}?reference=${d}`);
  await openPicker('Commit ddd');
  await screen.findByRole('option', { name: /Commit aaa/ });
  expect(within(screen.getByRole('radiogroup', { name: 'Whose branch' })).getAllByRole('radio').map(radio => radio.textContent)).toEqual(['feature/denoise', 'master']);
});

test('the milestones tab: yours, then the shared ones; picking one shows its batch and filter', async () => {
  show(`/p/commit/${a}?reference=${b}&label_ref=night`, { milestones: [release, best] });
  await openPicker('Commit bbb', 'Milestones');
  expect(within(listbox()).getAllByRole('group').map(group => group.getAttribute('aria-label'))).toEqual(['Yours', 'Shared with the project']);
  fireEvent.click(screen.getByRole('option', { name: /release 1.0/ }));
  await waitFor(() => expect(query().get('reference')).toBe(c));
  expect(query().get('batch_ref')).toBe('nightly');
  expect(query().get('filter_ref')).toBe('indoor');
  // it has its own name, not the one of the results it replaces
  expect(query().get('label_ref')).toBe(null);
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test("qaboard.yaml's milestones are the page's project's, also in the row of another project's results", async () => {
  show(`/p/commit/${a}?reference=${b}&ref_project=q`, { project: { reference_branch: 'master', milestones: ['release/1.0'] } });
  await openPicker('Commit bbb', 'Milestones');
  fireEvent.click(await screen.findByRole('option', { name: /release\/1.0/ }));
  await waitFor(() => expect(query().get('ref_project')).toBe(null));
  expect(requests.filter(url => url.includes('branch=release')).map(url => new URLSearchParams(url.split('?')[1]).get('project'))).toEqual(['p']);
});

test('a milestone in new: its batch and filter too', async () => {
  show(`/p/commit/${a}?reference=${b}`, { milestones: [release] });
  await openPicker('Commit aaa', 'Milestones');
  fireEvent.click(screen.getByRole('option', { name: /release 1.0/ }));
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${c}`));
  expect(query().get('batch')).toBe('nightly');
  expect(query().get('filter')).toBe('indoor');
  expect(query().get('reference')).toBe(b);
});

test("the search finds in every tab, the open one's first", async () => {
  show(`/p/commit/${a}?reference=${b}`, { milestones: [{ ...best, label: 'denoise' }] });
  const input = await openPicker('Commit aaa');
  const groups = () => within(listbox()).getAllByRole('group').map(group => group.getAttribute('aria-label'));
  fireEvent.change(input, { target: { value: 'denoise' } });
  await waitFor(() => expect(groups()).toEqual(['Branches', 'Milestones', 'Recent batches']));
  fireEvent.click(screen.getByRole('radio', { name: 'Milestones' }));
  await waitFor(() => expect(groups()).toEqual(['Milestones', 'Branches', 'Recent batches']));
});

test('Enter right after pasting an id waits for its commit, rather than pick what was there', async () => {
  let answer;
  show(`/p/commit/${a}?reference=${b}`, { milestones: [{ ...best, label: 'cccc' }], slow: { '/api/v1/commits': new Promise(resolve => { answer = resolve; }) } });
  const input = await openPicker('Commit bbb');
  fireEvent.change(input, { target: { value: 'cccc' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(requests.some(request => request.includes('id%3Acccc'))).toBe(true));
  expect(query().get('reference')).toBe(b);
  answer();
  await waitFor(() => expect(query().get('reference')).toBe(c));
});

test('the tab is remembered, for new and for references', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const input = await openPicker('Commit bbb', 'Recent batches');
  fireEvent.keyDown(input, { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
  await openPicker('Commit aaa');
  expect(screen.getByRole('radio', { name: 'Commits' })).toBeChecked();
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
  await openPicker('Commit bbb');
  expect(screen.getByRole('radio', { name: 'Recent batches' })).toBeChecked();
});

test('"+ Reference" adds what is picked to the references', async () => {
  show(`/p/commit/${a}?reference=${b}`, { milestones: [release] });
  await header().findByRole('button', { name: /Commit bbb/ });
  fireEvent.click(header().getByRole('button', { name: 'Compare with another reference' }));
  // from the reference branch
  expect(await screen.findByRole('option', { name: /Latest on master/ })).toBeInTheDocument();
  expect(foot()).toHaveTextContent('Enter adds a reference');
  fireEvent.click(screen.getByRole('radio', { name: 'Milestones' }));
  fireEvent.click(screen.getByRole('option', { name: /release 1.0/ }));
  // the baseline stays: what changed on the page is vs the same results
  await waitFor(() => expect(document.querySelectorAll('.qa-comparison-header .qa-pick')).toHaveLength(3));
  expect(query().get('reference')).toBe(b);
  expect(window.location.search).toContain(c);
  expect(window.location.search).toContain('nightly');
});

test('Ctrl+Enter, or ⌘, adds it to the references from any row, and stays open to add others', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const input = await openPicker('Commit aaa', 'Recent batches');
  expect(foot()).toHaveTextContent('Ctrl Enter adds a reference');
  await screen.findByRole('option', { name: /sweep/ });
  fireEvent.change(input, { target: { value: 'cccc' } });
  await within(await screen.findByRole('group', { name: 'Commits' })).findByRole('option', { name: /Commit ccc/ });
  fireEvent.keyDown(input, { key: 'Enter', ctrlKey: true });
  await waitFor(() => expect(query().get('compare[0][commit]')).toBe(c));
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
  expect(query().get('reference')).toBe(b);
  // still there, with what they looked for. Again: it's there already
  expect(screen.getByRole('combobox')).toHaveValue('cccc');
  fireEvent.keyDown(input, { key: 'Enter', metaKey: true });
  expect(query().has('compare[1][commit]')).toBe(false);
  // another
  fireEvent.change(input, { target: { value: 'dddd' } });
  await waitFor(() => within(screen.getByRole('group', { name: 'Commits' })).getByRole('option', { name: /Commit ddd/ }));
  fireEvent.keyDown(input, { key: 'Enter', metaKey: true });
  await waitFor(() => expect(query().get('compare[1][commit]')).toBe(d));
  expect(query().get('reference')).toBe(b);
});

test('+ Reference: Ctrl+Enter adds several, though its button goes to the last row; Enter adds the last one', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: 'Compare with another reference' }));
  let input = await screen.findByRole('combobox', { name: /Find a commit/ });
  expect(foot()).toHaveTextContent('Ctrl Enter adds it and stays open');
  fireEvent.change(input, { target: { value: 'cccc' } });
  await within(await screen.findByRole('group', { name: 'Commits' })).findByRole('option', { name: /Commit ccc/ });
  fireEvent.keyDown(input, { key: 'Enter', ctrlKey: true });
  await waitFor(() => expect(query().get('compare[0][commit]')).toBe(c));
  input = await screen.findByRole('combobox', { name: /Find a commit/ });
  expect(input).toHaveValue('cccc');
  fireEvent.change(input, { target: { value: 'dddd' } });
  await waitFor(() => within(screen.getByRole('group', { name: 'Commits' })).getByRole('option', { name: /Commit ddd/ }));
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(query().get('compare[1][commit]')).toBe(d));
  await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
});

test("the results new shows aren't added as a reference: the page says where the commit's other batches are", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const input = await openPicker('Commit aaa');
  fireEvent.change(input, { target: { value: 'aaaa' } });
  await within(await screen.findByRole('group', { name: 'Commits' })).findByRole('option', { name: /Commit aaa/ });
  fireEvent.keyDown(input, { key: 'Enter', ctrlKey: true });
  await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining('shows those runs already') }), 'add-reference'));
  expect(query().has('compare')).toBe(false);
});

test("adding a reference that's there already doesn't take the focus later, from the filter people type in", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: 'Compare with another reference' }));
  const input = await screen.findByRole('combobox', { name: /Find a commit/ });
  fireEvent.change(input, { target: { value: 'bbbb' } });
  await within(await screen.findByRole('group', { name: 'Commits' })).findByRole('option', { name: /Commit bbb/ });
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining('already') }), expect.anything()));
  await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
  const now = Date.now();
  vi.spyOn(Date, 'now').mockReturnValue(now + 5000);
  const filter = header().getAllByRole('textbox')[0];
  filter.focus();
  act(() => history.replace(`/p/commit/${a}?reference=${b}&filter=x`));
  await waitFor(() => expect(filter).toHaveValue('x'));
  expect(filter).toHaveFocus();
});

test("whose batches it lists is remembered", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const input = await openPicker('Commit aaa', 'Recent batches');
  await screen.findByRole('option', { name: /sweep/ });
  fireEvent.click(screen.getByRole('radio', { name: 'Everyone’s' }));
  await waitFor(() => expect(screen.getAllByRole('option', { name: /denoise/ })).not.toHaveLength(0));
  fireEvent.keyDown(input, { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
  await openPicker('Commit bbb', 'Recent batches');
  expect(screen.getByRole('radio', { name: 'Everyone’s' })).toBeChecked();
});

test("the picker's keys are not the row's or the page's: Delete and r on its buttons do nothing", async () => {
  show(`/p/commit/${a}?reference=${b}&compare=${c}`);
  await openPicker('Commit ccc');
  const before = window.location.href;
  const button = screen.getByRole('radio', { name: 'Milestones' });
  fireEvent.keyDown(button, { key: 'Delete' });
  fireEvent.keyDown(button, { key: 'r' });
  fireEvent.keyDown(button, { key: 'ArrowUp', altKey: true });
  await act(async () => {});
  expect(window.location.href).toBe(before);
  // out of it, they do
  fireEvent.keyDown(header().getByRole('button', { name: 'master · Sep 3: rename' }), { key: 'Delete' });
  await waitFor(() => expect(query().has('compare')).toBe(false));
});

test("a commit that can't load can still be replaced", async () => {
  show(`/p/commit/${a}?reference=${'e'.repeat(40)}`, { missing: 'e'.repeat(40) });
  await openPicker('Could not');
  fireEvent.click(await screen.findByRole('option', { name: /Latest on master/ }));
  await waitFor(() => expect(query().get('reference')).toBe(b));
});

test('phones: the ⋯ menus add a reference', async () => {
  show(`/p/commit/${a}?reference=${b}&compare=${c}`);
  fireEvent.click(await header().findByRole('button', { name: 'Actions on master · Sep 3' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Add other results as a reference…' }));
  await screen.findByRole('dialog', { name: 'Compare with another reference too' });
  expect(foot()).toHaveTextContent('Enter adds a reference');
});

// nightly and default are batches of each commit
test("a row's batch selector adds batches to the references too, and stays open to add others", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  await waitFor(() => expect(header().getAllByRole('button', { name: /^Batch: default/ })).toHaveLength(2));
  fireEvent.click(header().getAllByRole('button', { name: /^Batch: default/ })[0]);
  const nightly = await screen.findByRole('option', { name: /nightly/ });
  // not on the row's own batch
  expect(document.querySelectorAll('.qa-batch-add')).toHaveLength(1);
  fireEvent.click(nightly.querySelector('.qa-batch-add'));
  await waitFor(() => expect(query().get('compare[0][batch]')).toBe('nightly'));
  // new's: the row it opened from didn't change, nor the baseline
  expect(query().get('compare[0][commit]')).toBe(a);
  expect(query().has('batch')).toBe(false);
  expect(query().get('reference')).toBe(b);
  const option = screen.getByRole('option', { name: /nightly/ });
  // it says so
  await waitFor(() => expect(option).toHaveTextContent('added'));
  // a click on the batch itself still shows it in the row
  fireEvent.click(within(option).getByText('nightly'));
  await waitFor(() => expect(query().get('batch')).toBe('nightly'));
  await waitFor(() => expect(screen.queryByRole('option', { name: /nightly/ })).toBeNull());
});

test('in a batch selector, Ctrl+Enter adds the batch highlighted', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  await header().findByRole('button', { name: /Commit aaa.*show other results/ });
  await waitFor(() => expect(header().getAllByRole('button', { name: /^Batch: default/ })).toHaveLength(2));
  fireEvent.click(header().getAllByRole('button', { name: /^Batch: default/ })[1]);
  const input = await screen.findByPlaceholderText('Filter...');
  fireEvent.keyDown(input, { key: 'ArrowDown' });
  fireEvent.keyDown(input, { key: 'Enter', ctrlKey: true });
  fireEvent.keyUp(input, { key: 'Enter', ctrlKey: true });
  await waitFor(() => expect(query().get('compare[0][batch]')).toBe('nightly'));
  expect(query().get('compare[0][commit]')).toBe(b);
  expect(screen.getByRole('option', { name: /nightly/ })).toBeInTheDocument();
});

test('picking a milestone that is a reference already, in the row of one that is not the baseline: nothing changes, and it says so', async () => {
  // the milestone, added first
  show(`/p/commit/${a}?reference=${b}&compare=${d}`, { milestones: [release] });
  await openPicker('Commit ddd', 'Milestones');
  fireEvent.click(await screen.findByRole('option', { name: /release/ }), { ctrlKey: true });
  await waitFor(() => expect(query().get('compare[1][commit]')).toBe(c));
  const before = window.location.search;
  fireEvent.click(screen.getByRole('option', { name: /release/ }));
  await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'It’s a reference already' }), 'add-reference'));
  expect(window.location.search).toBe(before);
});

// "Show runs of this commit from another project…", in each row's ⋯ menu
describe('another project', () => {
  const with_runs = (project, commit = a) => ({ project, commit, batches: 2, latest_output_datetime: '2026-09-05T10:00:00' });
  const commit_projects = [with_runs('p'), with_runs('group/fork'), with_runs('mono/night')];
  const projects = Object.fromEntries(['p', 'group/fork', 'mono/night', 'mono/nightly'].map(name => [name, { id: name, data: {} }]));
  const openProjects = async menu => {
    // the ⋯ of new and of the first reference have the same name
    fireEvent.click(typeof menu === 'number'
      ? (await header().findAllByRole('button', { name: 'Commit and batch actions' }))[menu]
      : await header().findByRole('button', { name: menu }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Show runs of this commit from another project…' }));
    return screen.findByRole('combobox', { name: 'Find a project' });
  };
  const names = () => within(listbox()).getAllByRole('option').map(option => option.querySelector('.qa-ellipsis').textContent);

  test('lists the projects with runs of the commit, not the one shown, and picks one for the row', async () => {
    show(`/p/commit/${a}?reference=${b}&batch=nightly`, { commit_projects, projects });
    const input = await openProjects(0);
    await screen.findByRole('option', { name: /fork/ });
    expect(names()).toEqual(['group/fork', 'mono/night']);
    expect(requests).toContain(`/api/v1/commit-projects?commit=${a}`);
    expect(screen.getByRole('dialog', { name: 'Show other results in new' })).toHaveTextContent(/new, look at aaaaaaaa from…/);
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(query().get('new_project')).toBe('group/fork'));
    // the same commit and batch
    expect(window.location.pathname).toBe(`/p/commit/${a}`);
    expect(query().get('batch')).toBe('nightly');
    expect(query().get('reference')).toBe(b);
  });

  test('Shift+Enter puts it in the reference, Ctrl+Enter adds a reference', async () => {
    show(`/p/commit/${a}?reference=${b}`, { commit_projects, projects });
    const input = await openProjects(0);
    await screen.findByRole('option', { name: /fork/ });
    fireEvent.keyDown(input, { key: 'Enter', ctrlKey: true });
    await waitFor(() => expect(query().get('compare[0][project]')).toBe('group/fork'));
    expect(query().get('compare[0][commit]')).toBe(a);
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
    await waitFor(() => expect(query().get('ref_project')).toBe('group/fork'));
    expect(query().get('reference')).toBe(a);
    expect(query().has('new_project')).toBe(false);
  });

  test('finds the other projects too: they say they have no runs, and cannot be picked', async () => {
    show(`/p/commit/${a}?reference=${b}`, { commit_projects, projects });
    const input = await openProjects(0);
    await screen.findByRole('option', { name: /fork/ });
    fireEvent.change(input, { target: { value: 'night' } });
    const nightly = await screen.findByRole('option', { name: /nightly/ });
    expect(names()).toEqual(['mono/night', 'mono/nightly']);
    expect(nightly).toHaveTextContent('no runs of this commit');
    expect(nightly).toHaveAttribute('aria-disabled', 'true');
    const before = window.location.href;
    fireEvent.click(nightly);
    expect(window.location.href).toBe(before);
    fireEvent.change(input, { target: { value: 'zzz' } });
    expect(await screen.findByText(/No project you can see matches/)).toBeInTheDocument();
  });

  test('says when no other project has runs of it', async () => {
    show(`/p/commit/${a}?reference=${b}`, { commit_projects: [with_runs('p')], projects });
    await openProjects(0);
    expect(await screen.findByText(/No other project you can see has runs of/)).toBeInTheDocument();
  });

  test('the other references have it too', async () => {
    show(`/p/commit/${a}?reference=${b}&compare=${c}`, { commit_projects: [with_runs('group/fork', c)], projects });
    const input = await openProjects('Actions on master · Sep 3');
    await screen.findByRole('option', { name: /fork/ });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(query().get('compare[0][project]')).toBe('group/fork'));
  });

  test('a commit the project does not have can be looked up in the others', async () => {
    const elsewhere = 'e'.repeat(40);
    show(`/p/commit/${a}?reference=${b}`, { commit_projects: [with_runs('group/fork', elsewhere)], projects });
    fireEvent.change(await openPicker('Commit aaa'), { target: { value: 'eeeeeeee' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Look in other projects' }));
    fireEvent.click(await screen.findByRole('option', { name: /fork/ }));
    await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${elsewhere}`));
    expect(query().get('new_project')).toBe('group/fork');
  });
});

test("a row's batch selector puts a batch in the other row too", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  await waitFor(() => expect(header().getAllByRole('button', { name: /^Batch: default/ })).toHaveLength(2));
  fireEvent.click(header().getAllByRole('button', { name: /^Batch: default/ })[0]);
  const nightly = await screen.findByRole('option', { name: /nightly/ });
  // not on the row's own batch
  expect(document.querySelectorAll('.qa-batch-other')).toHaveLength(1);
  expect(nightly.querySelector('.qa-batch-other')).toHaveTextContent('as ref');
  fireEvent.click(nightly.querySelector('.qa-batch-other'));
  await waitFor(() => expect(query().get('reference')).toBe(a));
  expect(query().get('batch_ref')).toBe('nightly');
  expect(query().has('batch')).toBe(false);
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test('F2 names the new results too', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.keyDown(await header().findByRole('button', { name: 'new: rename' }), { key: 'F2' });
  expect(await header().findByRole('textbox', { name: /^Name instead of/ })).toHaveFocus();
});
