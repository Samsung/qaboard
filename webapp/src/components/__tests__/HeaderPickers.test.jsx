// The commit page header's pickers: a row's commit part lists its branch's commits and takes ids, links and branches;
// its person part lists recent batches. Picking puts it in that row; Shift+Enter in the other row, Alt+Enter keeps what
// new showed as the reference.
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { unstable_HistoryRouter as HistoryRouter, useLocation } from 'react-router';

import { ComparisonProvider } from '../../hooks';
import { history, matchRoutes, RouteMatch } from '../../router';
import { routes } from '../../routes';
import { makeQueryClient } from '../../test-utils';
import { milestonesQuery, index_milestones } from '../../milestones/api';
import { ComparisonHeader } from '../ComparisonHeader';
import { toaster } from '../../toaster';

const a = 'a'.repeat(40), b = 'b'.repeat(40), c = 'c'.repeat(40), d = 'd'.repeat(40);
const authors = { [b]: 'Lin Okafor', [c]: 'Lin Okafor' };
const branches = { [a]: 'feature/denoise', [b]: 'master', [c]: 'master', [d]: 'feature/denoise' };
const commit = id => ({
  id, branch: branches[id], message: `Commit ${id.slice(0, 3)}`, committer_name: authors[id] ?? 'Ada', authored_datetime: `2026-09-0${'abcd'.indexOf(id[0]) + 1}T10:00:00Z`, data: {},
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
const show = (url, { logged = true } = {}) => {
  requests = [];
  vi.stubGlobal('fetch', vi.fn(async input => {
    const { pathname, searchParams } = new URL(input, 'http://localhost');
    requests.push(`${pathname}?${searchParams}`);
    if (pathname === '/api/v1/user/me/') return new Response(JSON.stringify(logged ? { is_authenticated: true, user_id: 1, user_name: 'ada', status: 'active' } : {}));
    if (pathname.startsWith('/api/v1/project/branches')) return new Response(JSON.stringify(['master', 'feature/denoise', 'feature/other'].filter(name => name.includes(searchParams.get('q') ?? ''))));
    if (pathname.startsWith('/api/v1/project')) return new Response(JSON.stringify({ git: {}, qatools_config: { project: { reference_branch: 'master' } } }));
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
    if (id) return new Response(JSON.stringify(commit(id)));
    if (pathname === '/api/v1/commit/') return new Response(JSON.stringify(commit(searchParams.get('branch') === 'feature/denoise' ? d : b)));
    return new Response('{}');
  }));
  act(() => history.replace(url));
  const queryClient = makeQueryClient();
  queryClient.setQueryData(milestonesQuery('p').queryKey, index_milestones([]));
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

beforeEach(() => {
  vi.spyOn(toaster, 'show').mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("the commit part lists the branch's commits with runs, latest first, and picks one for its row", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  const part = await header().findByRole('button', { name: /Commit aaa.*other commits/ });
  fireEvent.click(part);
  const input = await screen.findByRole('combobox', { name: /A commit id/ });
  expect(input).toHaveFocus();
  const options = await within(listbox()).findAllByRole('option');
  expect(options.map(o => o.textContent)).toEqual([
    expect.stringContaining('Latest on feature/denoise'),
    expect.stringContaining('Commit ddd'),
    expect.stringContaining('Commit aaa'),
  ]);
  // the whole history of the branch, not its last days
  expect(requests.some(r => r.startsWith('/api/v1/commits/feature/denoise?') && r.includes('limit=15') && r.includes('from=2000'))).toBe(true);
  // the row's commit is the one highlighted, and says it's on the page as new
  expect(options[2]).toHaveAttribute('aria-selected', 'true');
  expect(options[2]).toHaveTextContent('new');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Enter into new');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('⇧ Enter into master');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Alt Enter into new and keep the current one as master');
  // ↑ then Enter: the commit above
  fireEvent.keyDown(input, { key: 'ArrowUp' });
  expect(options[1]).toHaveAttribute('aria-selected', 'true');
  expect(input).toHaveAttribute('aria-activedescendant', options[1].id);
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${d}`));
  expect(query().get('reference')).toBe(b);
});

test("a reference's commit part: Latest puts the branch's latest commit in the reference", async () => {
  show(`/p/commit/${a}?reference=${c}`);
  const part = await header().findByRole('button', { name: /Commit ccc.*other commits/ });
  fireEvent.click(part);
  const latest = await screen.findByRole('option', { name: /Latest on master/ });
  // the reference, called by its commit
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Enter into ccccccc');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('⇧ Enter into new');
  // only new keeps what it showed
  expect(document.querySelector('.qa-picker-foot')).not.toHaveTextContent('keep');
  fireEvent.click(latest);
  await waitFor(() => expect(query().get('reference')).toBe(b));
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test('takes a commit id, checked by the server, or a branch name', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*other commits/ }));
  const input = await screen.findByRole('combobox', { name: /A commit id/ });
  fireEvent.change(input, { target: { value: '0123456' } });
  const empty = () => document.querySelector('.qa-empty');
  await waitFor(() => expect(empty()).toHaveTextContent('No commit of p starts with 0123456 (nor a branch name).'));
  fireEvent.change(input, { target: { value: 'ccc' } });
  // too short to be an id: branches
  await waitFor(() => expect(empty()).toHaveTextContent('No branch or author of p matches ccc.'));
  fireEvent.change(input, { target: { value: 'cccc' } });
  const found = await screen.findByRole('option', { name: /Commit ccc/ });
  expect(found).toHaveAttribute('aria-selected', 'true');
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${c}`));

  fireEvent.click(await header().findByRole('button', { name: /Commit ccc.*other commits/ }));
  fireEvent.change(await screen.findByRole('combobox', { name: /A commit id/ }), { target: { value: 'other' } });
  fireEvent.click(await screen.findByRole('option', { name: /feature\/other/ }));
  // its latest commit, from the server
  await waitFor(() => expect(requests).toContain('/api/v1/commit/?project=p&branch=feature%2Fother'));
});

test("finds commits by their author's name, next to branches", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*other commits/ }));
  const input = await screen.findByRole('combobox', { name: /an author/ });
  // with spaces too: no branch has some
  fireEvent.change(input, { target: { value: 'lin ok' } });
  const group = await screen.findByRole('group', { name: 'Commits by lin ok' });
  expect(within(group).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('Commit ccc'), expect.stringContaining('Commit bbb')]);
  fireEvent.change(input, { target: { value: 'author:nobody' } });
  await waitFor(() => expect(document.querySelector('.qa-empty')).toHaveTextContent('No commit of p is by nobody.'));
  expect(requests.some(r => r.startsWith('/api/v1/project/branches') && r.includes('author'))).toBe(false);
  fireEvent.change(input, { target: { value: 'okafor' } });
  fireEvent.click(await screen.findByRole('option', { name: /Commit ccc/ }));
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${c}`));
});

test("the person part lists the batches of the commit's author, the CI's included", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Lin Okafor, .*recent batches/ }));
  await screen.findByRole('option', { name: /sweep/ });
  fireEvent.click(screen.getByRole('radio', { name: 'Lin Okafor’s' }));
  await waitFor(() => expect(within(listbox()).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('Commit bbb'), expect.stringContaining('Commit ccc')]));
  expect(requests).toContain('/api/v1/batches?project=p&person=Lin+Okafor&limit=30');
  expect(screen.getByRole('checkbox', { name: 'CI batches' })).toBeChecked();
});

test("typing a name in the person part finds that person's batches", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click((await header().findAllByRole('button', { name: /Ada, .*recent batches/ }))[0]);
  // your own commit: no scope for its author
  await screen.findByRole('option', { name: /sweep/ });
  expect(screen.getAllByRole('radio').map(radio => radio.textContent)).toEqual(['Yours', 'Everyone’s']);
  fireEvent.change(screen.getByRole('combobox', { name: 'Filter the batches' }), { target: { value: 'lin' } });
  const group = await screen.findByRole('group', { name: 'Batches of people named lin' });
  expect(within(group).getAllByRole('option')).toHaveLength(2);
  expect(within(group).getAllByText('Lin Okafor')).toHaveLength(2);
});

test('the person part lists your recent batches in the project, without the CI’s unless asked, and says where they are on the page', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  await waitFor(() => expect(header().getAllByRole('button', { name: /(Ada|Lin Okafor), .*recent batches/ })).toHaveLength(2));
  fireEvent.click(header().getAllByRole('button', { name: /(Ada|Lin Okafor), .*recent batches/ })[1]);
  const input = await screen.findByRole('combobox', { name: 'Filter the batches' });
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
  options = within(listbox()).getAllByRole('option');
  expect(options).toHaveLength(1);
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent(/Enter into master/);
  // the reference row: its commit and batch
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(query().get('reference')).toBe(d));
  expect(query().get('batch_ref')).toBe('@ada| sweep');
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test('everyone’s batches in the project: who ran them', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click((await header().findAllByRole('button', { name: /Ada, .*recent batches/ }))[0]);
  await screen.findByRole('option', { name: /sweep/ });
  fireEvent.click(screen.getByRole('radio', { name: 'Everyone’s' }));
  // theirs too, still not those of other projects
  await waitFor(() => expect(within(listbox()).getAllByRole('option')).toHaveLength(2));
  expect(within(listbox()).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('sweep'), expect.stringContaining('Commit ccc')]);
  expect(requests).toContain('/api/v1/batches?project=p&origin=webapp%2Clocal&limit=30');
});

test('signed out, the person part lists the project’s batches', async () => {
  show(`/p/commit/${a}?reference=${b}`, { logged: false });
  fireEvent.click((await header().findAllByRole('button', { name: /Ada, .*recent batches/ }))[0]);
  await screen.findByRole('combobox', { name: 'Filter the batches' });
  // no "Yours": the author's, or everyone's
  expect((await screen.findAllByRole('radio')).map(radio => radio.textContent)).toEqual(['Ada’s', 'Everyone’s']);
  await waitFor(() => expect(requests).toContain('/api/v1/batches?project=p&origin=webapp%2Clocal&limit=30'));
});

test("from new's commit part, Shift+Enter puts the commit in the reference compared, new stays", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*other commits/ }));
  const input = await screen.findByRole('combobox', { name: /A commit id/ });
  await screen.findByRole('option', { name: /Commit ddd/ });
  fireEvent.keyDown(input, { key: 'ArrowUp' });
  fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
  await waitFor(() => expect(query().get('reference')).toBe(d));
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test("from new's commit part, Alt+Enter shows the commit as new and keeps what new showed as the reference", async () => {
  show(`/p/commit/${a}?reference=${b}&batch=nightly`);
  fireEvent.click(await header().findByRole('button', { name: /Commit aaa.*other commits/ }));
  const input = await screen.findByRole('combobox', { name: /A commit id/ });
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
  fireEvent.click(await header().findByRole('button', { name: /Commit bbb.*other commits/ }));
  // the reference's branch, master
  const option = await screen.findByRole('option', { name: /Commit ccc/ });
  fireEvent.mouseMove(option);
  expect(option).toHaveAttribute('aria-selected', 'true');
  fireEvent.click(within(option).getByText('as new'));
  await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${c}`));
  expect(query().get('reference')).toBe(b);
});

test("a reference's commit part also lists the commits of new's branch", async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit bbb.*other commits/ }));
  await screen.findByRole('option', { name: /Commit ccc/ });
  expect(screen.queryByRole('option', { name: /Commit ddd/ })).toBeNull();
  fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Whose branch' })).getByRole('radio', { name: 'feature/denoise · new' }));
  fireEvent.click(await screen.findByRole('option', { name: /Commit ddd/ }));
  await waitFor(() => expect(query().get('reference')).toBe(d));
  expect(window.location.pathname).toBe(`/p/commit/${a}`);
});

test('on the same branch, no branch to choose', async () => {
  show(`/p/commit/${a}?reference=${d}`);
  fireEvent.click(await header().findByRole('button', { name: /Commit ddd.*other commits/ }));
  await screen.findByRole('option', { name: /Commit aaa/ });
  expect(screen.queryByRole('radiogroup', { name: 'Whose branch' })).toBeNull();
});

test('the Change menu opens the pickers too', async () => {
  show(`/p/commit/${a}?reference=${b}`);
  fireEvent.click(await header().findByRole('button', { name: 'Change what the new row shows' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: /Other commits on feature\/denoise/ }));
  expect(await screen.findByRole('combobox', { name: /A commit id/ })).toBeInTheDocument();
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Enter into new');
});

test("the menu of a reference that isn't compared opens its pickers", async () => {
  show(`/p/commit/${a}?reference=${b}&compare=${c}`);
  fireEvent.click(await header().findByRole('button', { name: 'Actions on ccccccc' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: /Recent batches/ }));
  expect(await screen.findByRole('combobox', { name: 'Filter the batches' })).toBeInTheDocument();
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('Enter into ccccccc');
  expect(document.querySelector('.qa-picker-foot')).toHaveTextContent('⇧ Enter into new');
});
