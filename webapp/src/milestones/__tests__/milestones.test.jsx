/**
 * Tests for milestones: picking them (MilestonesPanel), saving them (MilestoneDialog, the commit bars' star),
 * their links, and moving the ones older versions saved in browsers to the user's account.
 * Run with: cd webapp && npm test -- milestones
 */
import { screen, fireEvent, waitFor, within, renderHook, act } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';

import {
  index_milestones, milestones_of, milestone_name, milestone_path, milestone_id_from_path, milestone_location, runs_count_text,
} from '../api';
import { MilestonesPanel } from '../MilestonesPanel';
import { ManageMilestones } from '../ManageMilestones';
import MilestonePage from '../MilestonePage';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';
import { RouteMatch, history } from '../../routing/router';
import { comparison_path, milestone_search_text, runs_matches, summarize_loaded_runs, dataset_label, milestone_selection_changes, stack_milestone_changes } from '../api';
import { selection_from_url } from '../../routing/selection';
import { ComparisonContext } from '../../comparison/useComparison';

// What useComparison() says about a commit page: new results f..., the reference shown SHA, and SHA's sweep-3 batch stacked
const commit_page_comparison = () => {
  const route = { path: '/:project_id+/commit/:name+', params: { project_id: 'p', name: 'f'.repeat(40) } };
  const selected = selection_from_url(route, `?reference=${SHA}&compare[0][commit]=${SHA}&compare[0][batch]=sweep-3&compare[0][filter]=gain:4`);
  const color = css => ({ css });
  return {
    selected,
    compared: [{ project: 'p', commit: { id: 'f'.repeat(40) }, color: color('blue') }, { project: 'p', color: color('purple') }],
    references: selected.references.map((r, i) => ({ ...r, color: color(['purple', 'pink'][i]) })),
  };
};
import { MilestoneDialogHost, openMilestoneDialog } from '../MilestoneDialog';
import { CommitMilestoneButton } from '../CommitMilestone';
import { useImportLegacyMilestones } from '../hooks';
import { usePrefsStore } from '../../stores/prefs';
import { renderWithProviders, makeQueryClient } from '../../test-utils';
import { userQuery } from '../../api/queries';
import { toaster } from '../../toaster';


const SHA = 'abcdef1234567890abcdef1234567890abcdef12';
const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice A' };

const make = (fields = {}) => ({
  id: 1, project: 'p', label: 'v1.0', group: '', notes: '', shared: false, commit: SHA, commit_project: null,
  batch: 'default', filter: '', branch: 'main', committer_name: 'carol', message: 'Faster',
  owner: { user_name: 'alice', full_name: 'Alice A' }, is_mine: true, can_edit: true, is_favorite: false, slug: 'v1-0',
  created_at: '2026-10-01T10:00:00Z', updated_at: '2026-10-01T10:00:00Z',
  ...fields,
});

const milestones = [
  make({ id: 1, label: 'Release 1.0', shared: true, group: 'releases', updated_at: '2026-09-01T10:00:00Z', is_mine: false, can_edit: false, owner: { user_name: 'bob', full_name: 'Bob B' } }),
  make({
    id: 2, label: 'Best denoiser', group: 'tuning/denoiser', batch: 'sweep-3', filter: 'gain:4', is_favorite: true, notes: 'psnr +0.4',
    runs: { count: 12, failed: 1, inputs: 12, databases: [{ name: '/data/indoor/2024', runs: 8 }, { name: '/data/night', runs: 4 }], batches: [{ name: 'nightly-hdr', runs: 12 }], platforms: [{ name: 'linux', runs: 12 }] },
  }),
  make({ id: 3, label: 'Quick check', updated_at: '2026-10-02T10:00:00Z' }),
  make({ id: 4, label: 'Bob baseline', shared: true, is_mine: false, can_edit: false, owner: { user_name: 'dan', full_name: 'Dan D' }, commit: 'f'.repeat(40) }),
];

// Answers the API calls the components make, and records them
const stubApi = (answers = {}) => {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    calls.push({ url, method: init.method ?? 'GET', body: init.body ? JSON.parse(init.body) : undefined });
    const key = Object.keys(answers).find(k => `${init.method ?? 'GET'} ${url}`.startsWith(k));
    const answer = key ? answers[key] : {};
    const [status, body] = typeof answer === 'function' ? answer(url, init) : [200, answer];
    return new Response(JSON.stringify(body), { status });
  }));
  return calls;
};

afterEach(() => {
  vi.unstubAllGlobals();
  usePrefsStore.setState({ milestones: {}, milestoneGroupsCollapsed: {} });
});


describe('milestones', () => {
  test('links', () => {
    expect(milestone_path(make({ id: 12, project: 'group/p', slug: 'best-denoiser' }))).toBe('/group/p/milestone/12-best-denoiser');
    expect(milestone_path(make({ id: 12, slug: '' }))).toBe('/p/milestone/12');
    expect(milestone_id_from_path('12-best-denoiser')).toBe(12);
    expect(milestone_id_from_path('12')).toBe(12);
    expect(milestone_id_from_path('best')).toBe(null);
    expect(milestone_location(make({ project: 'p', commit_project: 'p/sub', batch: 'sweep', filter: 'a b' }))).toEqual({
      pathname: `/p/commit/${SHA}`, search: 'new_project=p%2Fsub&batch=sweep&filter=a%20b',
    });
  });

  test('picking a milestone shows it if it is already a reference, else replaces the reference shown, and its name', () => {
    const route = { path: '/:project_id+/commit/:name+', params: { project_id: 'p', name: 'a'.repeat(40) } };
    const selected = selection_from_url(route, `?reference=${'b'.repeat(40)}&label_ref=night&compare=${SHA.slice(0, 8)}&compare=${'c'.repeat(40)}`);
    expect(milestone_selection_changes(make(), 'ref', selected)).toMatchObject({ ref_index: 1, ref_commit_id: SHA.slice(0, 8) });
    // the name users gave the results it replaces said what they were
    expect(milestone_selection_changes(make({ commit: 'd'.repeat(40) }), 'ref', selected)).toEqual({
      ref_project: 'p', ref_commit_id: 'd'.repeat(40), selected_batch_ref: 'default', filter_batch_ref: '', label_ref: '',
    });
    // the names we give stay
    const named = selection_from_url(route, `?reference=${'b'.repeat(40)}&label_ref=ref%203`);
    expect(milestone_selection_changes(make({ commit: 'd'.repeat(40) }), 'ref', named)).not.toHaveProperty('label_ref');
    expect(milestone_selection_changes(make({ commit: 'b'.repeat(40) }), 'ref', named)).toEqual({});
    expect(stack_milestone_changes(make({ commit: 'd'.repeat(40) }), selected)).toMatchObject({ ref_index: 3, ref_commit_id: 'd'.repeat(40) });
  });

  test('older milestones may have no name', () => {
    expect(milestone_name(make({ label: '', batch: 'sweep' }))).toBe('main · sweep');
    expect(milestone_name(make({ label: '', branch: null }))).toBe('abcdef12');
  });

  test('the milestones of a commit, batch and filter', () => {
    const index = index_milestones([
      ...milestones,
      make({ id: 5, commit: SHA.slice(0, 8), is_mine: false }),
      make({ id: 6, commit_project: 'other' }),
    ]);
    // the user's own first
    expect(milestones_of(index, { project: 'p', commit: SHA }).map(m => m.id)).toEqual([2, 3, 1, 5]);
    expect(milestones_of(index, { project: 'p', commit: SHA, batch: 'sweep-3', filter: 'gain:4' }).map(m => m.id)).toEqual([2]);
    expect(milestones_of(index, { project: 'p', commit: SHA, batch: 'sweep-3', filter: '' })).toEqual([]);
    expect(milestones_of(index, { project: 'other', commit: SHA }).map(m => m.id)).toEqual([6]);
    expect(milestones_of(index, { project: 'p', commit: null })).toEqual([]);
  });
});


describe('MilestonesPanel', () => {
  const renderPanel = ({ list = milestones, user = alice, props = {} } = {}) => {
    const onSelect = vi.fn();
    const project_data = { data: { qatools_config: { project: { milestones: ['release/v0.9'] } } } };
    const utils = renderWithProviders(<MilestonesPanel project="p" project_data={project_data} onSelect={onSelect} {...props}/>, { user, milestones: { p: list } });
    return { ...utils, onSelect };
  };
  const headers = () => [...document.querySelectorAll('.bp6-menu-header')].map(h => h.textContent);

  test('favorites first, then mine by group, then the shared ones, then qaboard.yaml', () => {
    renderPanel();
    // no counts next to 1 or 2 items
    expect(headers()).toEqual(['Favorites', 'My milestones', 'Shared with the project', 'From qaboard.yaml']);
    const panel = within(screen.getByRole('menu', { name: 'Milestones' }));
    expect(panel.getAllByText('Best denoiser')).toHaveLength(2);
    // groups nest
    expect(panel.getByText('tuning')).toBeInTheDocument();
    expect(panel.getByText('denoiser')).toBeInTheDocument();
    // others' milestones say who saved them
    expect(panel.getByText('Dan D')).toBeInTheDocument();
  });

  test('Manage milestones comes first, and each milestone says when it was updated', () => {
    vi.useFakeTimers({ now: new Date('2026-10-05T10:00:00Z'), toFake: ['Date'] });
    try {
      renderPanel();
      const items = screen.getAllByRole('menuitem');
      expect(items[0]).toHaveTextContent('Manage milestones…');
      const row = screen.getByText('Quick check').closest('a');
      expect(row.querySelector('.qa-milestone-date')).toHaveTextContent('3 days ago');
      // the full dates once hovered
      fireEvent.mouseEnter(row.querySelector('.qa-milestone-date'));
      expect(row.querySelector('.qa-milestone-date').title).toMatch(/^Updated .*2026.*, saved .*2026/);
    } finally {
      vi.useRealTimers();
    }
  });

  test('counts show for long lists, and for collapsed groups', () => {
    const many = [1, 2, 3].map(id => make({ id, label: `sweep ${id}`, group: 'tuning' }));
    renderPanel({ list: many });
    expect(headers()[0]).toBe('My milestones3');
    const group = screen.getByText('tuning').closest('a');
    expect(group.textContent).toContain('3');
  });

  test('favorite groups list their milestones first, even future ones', async () => {
    const calls = stubApi({
      'POST /api/v1/milestones/groups/favorite': { section: 'mine', group: 'tuning', is_favorite: true },
      'GET /api/v1/milestones?': { milestones, favorite_groups: [{ section: 'mine', group: 'tuning' }] },
    });
    renderPanel();
    fireEvent.click(screen.getByLabelText('Add the group tuning to favorites'));
    await waitFor(() => expect(screen.getAllByText('Best denoiser')).toHaveLength(3));
    expect(calls.find(c => c.url === '/api/v1/milestones/groups/favorite').body).toEqual({ project: 'p', section: 'mine', group: 'tuning', is_favorite: true });
    // the favorite group comes first, with its subgroups
    expect(document.querySelector('.qa-milestones-group').textContent).toContain('tuning');
  });

  test('groups collapse, and stay collapsed', () => {
    renderPanel();
    fireEvent.click(screen.getByText('releases'));
    expect(screen.queryByText('Release 1.0')).toBeNull();
    expect(usePrefsStore.getState().milestoneGroupsCollapsed).toEqual({ 'team/releases': true });
  });

  test('the search matches everything milestones say, and Enter picks the first', async () => {
    usePrefsStore.setState({ milestoneGroupsCollapsed: { 'mine/tuning': true } });
    const { onSelect } = renderPanel();
    const search = screen.getByLabelText('Search milestones');
    fireEvent.change(search, { target: { value: 'gain:4' } });
    // in collapsed groups too
    expect(screen.getAllByText('Best denoiser')).toHaveLength(2);
    expect(screen.queryByText('Quick check')).toBeNull();
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }));
    fireEvent.change(search, { target: { value: 'dan' } });
    expect(screen.getByText('Bob baseline')).toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'nothing like this' } });
    expect(screen.getByText(/No milestone matches/)).toBeInTheDocument();
  });

  test('picking a milestone or a reference from qaboard.yaml', () => {
    const { onSelect } = renderPanel();
    fireEvent.click(screen.getByText('Quick check'));
    expect(onSelect).toHaveBeenLastCalledWith(expect.objectContaining({ id: 3 }));
    fireEvent.click(screen.getByText('release/v0.9'));
    expect(onSelect).toHaveBeenLastCalledWith({ branch: 'release/v0.9' });
  });

  test('shows which milestone is selected', () => {
    renderPanel({ props: { selected: { project: 'p', commit: SHA, batch: 'default', filter: '' } } });
    expect(screen.getAllByText('selected')).toHaveLength(2);
  });

  test('long lists show the latest milestones of each section, and the others on demand', () => {
    const many = Array.from({ length: 50 }, (_, i) => make({ id: 100 + i, label: `Run ${i}`, updated_at: `2026-10-01T10:${String(i).padStart(2, '0')}:00Z` }));
    renderPanel({ list: many });
    expect(screen.queryByText('Run 0')).toBeNull();
    expect(screen.getByText('Run 49')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Show 10 older milestones'));
    expect(screen.getByText('Run 0')).toBeInTheDocument();
  });

  test('says how many runs milestones have', () => {
    renderPanel();
    // in favorites, and in its group
    expect(screen.getAllByText('12 runs, 1 failed')).toHaveLength(2);
  });

  test('with several references: says which milestones are on the page', () => {
    renderWithProviders(<ComparisonContext.Provider value={commit_page_comparison()}>
      <MilestonesPanel project="p" onSelect={() => {}} selected={{ project: 'p', commit: SHA, batch: 'default', filter: '' }}/>
    </ComparisonContext.Provider>, { user: alice, milestones: { p: milestones } });
    const item = name => screen.getAllByText(name)[0].closest('.bp6-menu-item');
    // first, in the order of the page
    expect(headers()[0]).toBe('On this page');
    const on_page = [...document.querySelectorAll('.bp6-menu-item .qa-milestone-name')].slice(0, 4).map(n => n.textContent);
    expect(on_page).toEqual(['Bob baseline', 'Release 1.0', 'Quick check', 'Best denoiser']);
    // where they are on the page, in their sides' colors
    expect(within(item('Bob baseline')).getByText('new').closest('.qa-side-tag')).toHaveAttribute('title', 'The new results, in the first row');
    expect(within(item('Quick check')).getByText('compared').closest('.qa-side-tag').getAttribute('title')).toMatch(/^The reference compared, /);
    expect(within(item('Quick check')).getByText('compared').closest('.qa-side-tag').style.getPropertyValue('--side-color')).toBe('purple');
    expect(within(item('Best denoiser')).getByText('reference')).toBeInTheDocument();
  });

  test('favorites', async () => {
    const calls = stubApi({
      'PUT /api/v1/milestones/3/favorite': { id: 3, is_favorite: true },
      'GET /api/v1/milestones?': () => [200, { milestones: milestones.map(m => m.id === 3 ? { ...m, is_favorite: true } : m) }],
    });
    renderPanel();
    fireEvent.click(within(screen.getByText('Quick check').closest('a')).getByLabelText('Add to favorites'));
    await waitFor(() => expect(screen.getAllByText('Quick check')).toHaveLength(2));
    expect(calls.some(c => c.method === 'PUT' && c.url === '/api/v1/milestones/3/favorite')).toBe(true);
  });

  test("favorites the server doesn't save go back, and only those", async () => {
    vi.mocked(toaster.show).mockClear();
    let refuse;
    const group = { section: 'mine', group: 'tuning' };
    const calls = stubApi({
      'PUT /api/v1/milestones/3/favorite': { },
      'POST /api/v1/milestones/groups/favorite': { ...group, is_favorite: true },
      'GET /api/v1/milestones?': { milestones, favorite_groups: [group] },
    });
    const answer = fetch.getMockImplementation();
    fetch.mockImplementation((url, init) => url.includes('/3/favorite')
      ? new Promise(resolve => { refuse = () => resolve(new Response('{"error": "No"}', { status: 500 })); })
      : answer(url, init));
    renderPanel();
    fireEvent.click(within(screen.getByText('Quick check').closest('a')).getByLabelText('Add to favorites'));
    fireEvent.click(screen.getByLabelText('Add the group tuning to favorites'));
    // both show before the first is answered
    await waitFor(() => expect(screen.getAllByText('Quick check')).toHaveLength(2));
    await waitFor(() => expect(screen.getAllByText('Best denoiser')).toHaveLength(3));
    expect(calls.some(c => c.method === 'GET')).toBe(false);
    await act(async () => refuse());
    await waitFor(() => expect(screen.getAllByText('Quick check')).toHaveLength(1));
    expect(screen.getAllByText('Best denoiser')).toHaveLength(3);
    expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Could not add the milestone to your favorites: No' }));
  });

  test('logged out users are told to log in to keep the milestones of their browser', () => {
    usePrefsStore.setState({ milestones: { p: { k1: { commit: 'a' }, k2: { commit: 'b' } } } });
    renderPanel({ user: { is_logged: false }, list: [] });
    expect(screen.getByText(/2 milestones are saved only in this browser/)).toBeInTheDocument();
    expect(screen.getByText('Sign in to save your own milestones.')).toBeInTheDocument();
  });

  test('explains milestones when there are none', () => {
    renderPanel({ list: [], props: { project_data: {} } });
    expect(screen.getByText(/None yet/)).toBeInTheDocument();
    expect(screen.getByText(/Milestones are results worth comparing with/)).toBeInTheDocument();
  });
});


describe('saving milestones', () => {
  const commit = { id: SHA, branch: 'feature/denoise', message: 'Faster denoising\n\nDetails', committer_name: 'carol', authored_datetime: '2026-10-01T10:00:00Z' };
  const renderButton = ({ list = [], user = alice, batch = { label: 'sweep-3' }, filter = 'gain:4' } = {}) => renderWithProviders(<>
    <CommitMilestoneButton project="p" project_shown="p" commit={commit} batch={batch} filter={filter} runs={12}/>
    <MilestoneDialogHost/>
  </>, { user, milestones: { p: list } });

  test('the star saves the results shown: commit, batch and filter', async () => {
    let saved = [];
    const calls = stubApi({
      'POST /api/v1/milestones': (url, init) => [201, saved[0] = make({ ...JSON.parse(init.body), id: 9, commit: SHA })],
      'GET /api/v1/milestones?': () => [200, { milestones: saved }],
    });
    renderButton();
    fireEvent.click(screen.getByLabelText('Save as a milestone'));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText('sweep-3')).toBeInTheDocument();
    expect(dialog.getByText('gain:4')).toBeInTheDocument();
    expect(dialog.getByText(/12 runs/)).toBeInTheDocument();
    // a name is suggested
    const name = dialog.getByLabelText('Name');
    expect(name).toHaveValue('sweep-3 · gain:4');
    fireEvent.change(name, { target: { value: 'Best denoiser' } });
    fireEvent.change(dialog.getByLabelText(/Group/), { target: { value: 'tuning/denoiser' } });
    fireEvent.click(dialog.getByText('Everyone on the project'));
    fireEvent.click(dialog.getByText('Save milestone'));
    await waitFor(() => expect(calls.some(c => c.method === 'POST')).toBe(true));
    expect(calls.find(c => c.method === 'POST').body).toEqual({
      project: 'p', label: 'Best denoiser', group: 'tuning/denoiser', notes: '', shared: true,
      commit: SHA, batch: 'sweep-3', filter: 'gain:4', commit_project: null,
      branch: 'feature/denoise', committer_name: 'carol', message: 'Faster denoising',
    });
    await waitFor(() => expect(screen.getByLabelText('Milestone: Best denoiser')).toBeInTheDocument());
  });

  test('not before the commit loaded: its runs, branch and message are saved too', () => {
    const button = is_loaded => <CommitMilestoneButton project="p" commit={{ id: SHA, batches: {}, is_loaded }} filter=""/>;
    const { unmount } = renderWithProviders(button(false), { user: alice, milestones: { p: [] } });
    expect(screen.getByLabelText('Save as a milestone')).toBeDisabled();
    unmount();
    // milestones can be opened at once
    renderWithProviders(button(false), { user: alice, milestones: { p: [milestones[2]] } });
    expect(screen.getByLabelText('Milestone: Quick check')).toBeEnabled();
  });

  test('the group: one used already, or another', async () => {
    renderButton({ list: milestones, filter: '' });
    fireEvent.click(screen.getByLabelText('Save as a milestone'));
    const dialog = within(await screen.findByRole('dialog'));
    const group = dialog.getByLabelText(/^Group/);
    const options = () => screen.queryAllByRole('option').map(o => o.textContent);
    const press = key => { fireEvent.keyDown(group, { key }); fireEvent.keyUp(group, { key }); };
    act(() => group.focus());
    await waitFor(() => expect(options()).toEqual(['releases1', 'tuning/denoiser1']));
    fireEvent.change(group, { target: { value: 'tun' } });
    await waitFor(() => expect(options()).toEqual(['New group tun', 'tuning/denoiser1']));
    // Enter keeps what was typed, and doesn't save yet
    press('Enter');
    expect(group).toHaveValue('tun');
    // all the groups again, to pick another. Escape only closes the list
    act(() => group.focus());
    await waitFor(() => expect(options()).toEqual(['New group tun', 'releases1', 'tuning/denoiser1']));
    press('Escape');
    await waitFor(() => expect(options()).toEqual([]));
    expect(dialog.getByText('Save milestone')).toBeInTheDocument();
    act(() => group.focus());
    fireEvent.click(within(await screen.findByRole('option', { name: /releases/ })).getByText('releases'));
    expect(group).toHaveValue('releases');
  });

  test('Ctrl+Enter in the notes saves', async () => {
    const calls = stubApi({ 'POST /api/v1/milestones': (url, init) => [201, make({ ...JSON.parse(init.body), id: 9 })] });
    renderButton();
    fireEvent.click(screen.getByLabelText('Save as a milestone'));
    const notes = within(await screen.findByRole('dialog')).getByLabelText(/^Notes/);
    fireEvent.change(notes, { target: { value: 'psnr +0.5' } });
    fireEvent.keyDown(notes, { key: 'Enter' });
    expect(calls.some(c => c.method === 'POST')).toBe(false);
    fireEvent.keyDown(notes, { key: 'Enter', ctrlKey: true });
    await waitFor(() => expect(calls.find(c => c.method === 'POST')?.body.notes).toBe('psnr +0.5'));
  });

  test('saving needs a login', async () => {
    renderButton({ user: { is_logged: false } });
    fireEvent.click(screen.getByLabelText('Save as a milestone'));
    expect(await screen.findByText('Sign in to save milestones')).toBeInTheDocument();
  });

  test('a filled star with the name of the milestone, to edit it', async () => {
    const calls = stubApi({
      'POST /api/v1/milestones/2': (url, init) => [200, make({ ...milestones[1], ...JSON.parse(init.body) })],
      'GET /api/v1/milestones?': () => [200, { milestones }],
    });
    renderButton({ list: milestones });
    fireEvent.click(screen.getByLabelText('Milestone: Best denoiser'));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText('Edit the milestone')).toBeInTheDocument();
    fireEvent.change(dialog.getByLabelText(/Notes/), { target: { value: 'psnr +0.5' } });
    fireEvent.click(dialog.getByText('Save'));
    await waitFor(() => expect(calls.find(c => c.method === 'POST')?.body).toEqual({ label: 'Best denoiser', group: 'tuning/denoiser', notes: 'psnr +0.5', shared: false }));
  });

  test("the milestone's name isn't repeated next to the star, that says it", () => {
    renderButton({ list: milestones });
    expect(screen.getByLabelText('Milestone: Best denoiser')).toBeInTheDocument();
    expect(screen.queryByText('Best denoiser')).not.toBeInTheDocument();
  });

  test("others' milestones are read-only, users can save their own", async () => {
    renderWithProviders(<MilestoneDialogHost/>, { user: alice, milestones: { p: milestones } });
    act(() => openMilestoneDialog({ project: 'p', milestone: milestones[3] }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText(/Only Dan D can edit it/)).toBeInTheDocument();
    expect(dialog.queryByLabelText('Name')).toBeNull();
    fireEvent.click(dialog.getByText('Save my own'));
    // a copy of a shared milestone is personal, with another name, until users decide otherwise
    expect(dialog.getByLabelText('Name')).toHaveValue('Bob baseline (mine)');
    expect(dialog.getByText(/Listed only for you/)).toBeInTheDocument();
    expect(dialog.getByText('Save milestone')).toBeInTheDocument();
  });

  test('deleting asks first', async () => {
    const calls = stubApi({ 'DELETE /api/v1/milestones/3': { status: 'OK' } });
    renderWithProviders(<MilestoneDialogHost/>, { user: alice, milestones: { p: milestones } });
    act(() => openMilestoneDialog({ project: 'p', milestone: milestones[2] }));
    fireEvent.click(await screen.findByText('Delete'));
    const alert = within(await screen.findByRole('alertdialog'));
    expect(calls).toHaveLength(0);
    fireEvent.click(alert.getByText('Delete'));
    await waitFor(() => expect(calls.some(c => c.method === 'DELETE' && c.url === '/api/v1/milestones/3')).toBe(true));
  });
});


describe('milestones saved in browsers by older versions', () => {
  const renderImport = user => {
    const queryClient = makeQueryClient();
    queryClient.setQueryData(userQuery.queryKey, user);
    return renderHook(() => useImportLegacyMilestones(), { wrapper: ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider> });
  };

  test('move to the account of logged-in users', async () => {
    const legacy = { p: { 'p/abc/default': { commit: 'abc', label: 'old' } }, 'no-access': { k: { commit: 'x' } } };
    usePrefsStore.setState({ milestones: legacy });
    const calls = stubApi({ 'POST /api/v1/milestones/import': { imported: 1, done: ['p'], skipped: [] } });
    renderImport(alice);
    await waitFor(() => expect(usePrefsStore.getState().milestones).toEqual({ 'no-access': { k: { commit: 'x' } } }));
    expect(calls[0].body).toEqual({ milestones: legacy });
  });

  test("are sent once when the server can't take them", async () => {
    usePrefsStore.setState({ milestones: { secret: { k: { commit: 'abc' } } } });
    const calls = stubApi({ 'POST /api/v1/milestones/import': { imported: 0, done: [], skipped: [{ project: 'secret', reason: 'no access' }] } });
    renderImport(alice);
    await waitFor(() => expect(calls).toHaveLength(1));
    await new Promise(resolve => setTimeout(resolve, 50));
    expect(calls).toHaveLength(1);
    expect(usePrefsStore.getState().milestones).toEqual({ secret: { k: { commit: 'abc' } } });
  });

  test('stay in the browser until users log in', async () => {
    usePrefsStore.setState({ milestones: { p: { k: { commit: 'abc' } } } });
    const calls = stubApi();
    renderImport({ is_logged: false });
    await new Promise(resolve => setTimeout(resolve, 10));
    expect(calls).toHaveLength(0);
    expect(usePrefsStore.getState().milestones).toEqual({ p: { k: { commit: 'abc' } } });
  });
});


describe('managing milestones', () => {
  const renderManage = (list = milestones) => history.replace('/p/commits') || renderWithProviders(
    <HistoryRouter history={history}><RouteMatch match={{ path: '/:project_id+/commits', params: { project_id: 'p' } }}>
      <ManageMilestones isOpen project="p" onClose={() => {}}/>
    </RouteMatch></HistoryRouter>,
    { user: alice, milestones: { p: list } },
  );
  const names = () => [...document.querySelectorAll('tbody .qa-name')].map(n => n.textContent);

  test('sorted by last update, or creation, or name', () => {
    renderManage();
    expect(names()[0]).toContain('Quick check');
    fireEvent.change(screen.getByLabelText('Sort by'), { target: { value: 'name' } });
    const labels = ['Best denoiser', 'Bob baseline', 'Quick check', 'Release 1.0'];
    expect(names().map(n => labels.find(label => n.includes(label)))).toEqual(labels);
  });

  test('moves several milestones to a group, only those of the user', async () => {
    const calls = stubApi({ 'POST /api/v1/milestones/': (url, init) => [200, make({ id: Number(url.split('/').pop()), ...JSON.parse(init.body) })] });
    renderManage();
    fireEvent.click(screen.getByLabelText('Select Quick check'));
    fireEvent.click(screen.getByLabelText('Select Bob baseline'));
    expect(screen.getByText(/1 not yours/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Move to the group'), { target: { value: ' checks / quick ' } });
    fireEvent.click(screen.getByText('Move'));
    await waitFor(() => expect(calls.filter(c => c.method === 'POST')).toHaveLength(1));
    expect(calls[0]).toMatchObject({ url: '/api/v1/milestones/3', body: { group: 'checks/quick' } });
  });

  test('the table shows the new group before the server answers, and the old one for those it refused', async () => {
    vi.mocked(toaster.show).mockClear();
    const list = [make({ id: 3, label: 'Quick check' }), make({ id: 5, label: 'Slow check', group: 'old' })];
    const answers = {};
    vi.stubGlobal('fetch', vi.fn((url, init) => new Promise(resolve => {
      answers[init?.method === 'POST' ? url.split('/').pop() : 'list'] = (status, body) => resolve(new Response(JSON.stringify(body), { status }));
    })));
    renderManage(list);
    fireEvent.click(screen.getByLabelText('Select all'));
    fireEvent.change(screen.getByLabelText('Move to the group'), { target: { value: 'checks' } });
    fireEvent.click(screen.getByText('Move'));
    const row = name => screen.getByText(name).closest('tr');
    await waitFor(() => expect(row('Quick check')).toHaveTextContent('checks'));
    expect(row('Slow check')).toHaveTextContent('checks');
    expect(screen.queryByText('2 selected')).toBeNull();
    await act(async () => {
      answers[3](200, { ...list[0], group: 'checks', notes: 'saved by the server' });
      answers[5](403, { error: 'Not yours' });
    });
    await waitFor(() => expect(row('Slow check')).toHaveTextContent('old'));
    expect(row('Quick check')).toHaveTextContent('checks');
    expect(row('Quick check')).toHaveTextContent('saved by the server');
    expect(toaster.show).toHaveBeenCalledTimes(1);
    expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Moved to checks: 1 done, 1 failed: Not yours' }));
  });

  test('compares two milestones', () => {
    renderManage();
    fireEvent.click(screen.getByLabelText('Select Quick check'));
    fireEvent.click(screen.getByLabelText('Select Release 1.0'));
    // the most recent is the new results
    fireEvent.click(screen.getByText(/^Compare with/));
    expect(window.location.pathname + window.location.search).toBe(`/p/commit/${SHA}?reference=${SHA}`);
  });

  test('compares several milestones: the references are stacked in the order they were selected', () => {
    renderManage();
    fireEvent.click(screen.getByLabelText('Select Release 1.0'));
    fireEvent.click(screen.getByLabelText('Select Bob baseline'));
    fireEvent.click(screen.getByLabelText('Select Best denoiser'));
    // the one updated last is the new results, users can pick another
    expect(screen.getByLabelText('The new results').value).toBe('4');
    fireEvent.change(screen.getByLabelText('The new results'), { target: { value: '2' } });
    fireEvent.click(screen.getByText(/^Compare with 2 references/));
    const selected = selection_from_url({ path: '/:project_id+/commit/:name+', params: { project_id: 'p', name: SHA } }, window.location.search);
    expect(window.location.pathname).toBe(`/p/commit/${SHA}`);
    expect([selected.selected_batch_new, selected.filter_batch_new]).toEqual(['sweep-3', 'gain:4']);
    expect(selected.references.map(r => [r.commit_id, r.batch])).toEqual([[SHA, 'default'], ['f'.repeat(40), 'default']]);
    expect(selected.ref_index).toBe(0);
  });

  test('on a commit page, stacks a milestone as a reference, and says which are shown', () => {
    history.replace(`/p/commit/${'f'.repeat(40)}?reference=${SHA}`);
    const comparison = commit_page_comparison();
    comparison.references = comparison.references.slice(0, 1);
    renderWithProviders(
      <HistoryRouter history={history}><RouteMatch match={{ path: '/:project_id+/commit/:name+', params: { project_id: 'p', name: 'f'.repeat(40) } }}>
        <ComparisonContext.Provider value={comparison}><ManageMilestones isOpen project="p" onClose={() => {}}/></ComparisonContext.Provider>
      </RouteMatch></HistoryRouter>,
      { user: alice, milestones: { p: milestones } },
    );
    const row = name => screen.getByLabelText(`Select ${name}`).closest('tr');
    expect(within(row('Bob baseline')).getByText('new')).toBeInTheDocument();
    expect(within(row('Quick check')).getByText('reference')).toBeInTheDocument();
    fireEvent.click(within(row('Best denoiser')).getByText('Stack'));
    // shown next to the other reference, that stays the anchor
    const selected = selection_from_url({ path: '/:project_id+/commit/:name+', params: { project_id: 'p', name: 'f'.repeat(40) } }, window.location.search);
    expect(selected.references.map(r => [r.commit_id, r.batch, r.filter, r.together])).toEqual([[SHA, 'default', '', true], [SHA, 'sweep-3', 'gain:4', true]]);
    expect(selected.ref_index).toBe(0);
  });
});


describe('milestone links', () => {
  const renderPage = (name, vs) => {
    history.replace(`/p/milestone/${name}${vs ? `?vs=${vs}` : ''}`);
    return renderWithProviders(
      <HistoryRouter history={history}><RouteMatch match={{ path: '/:project_id+/milestone/:name+', params: { project_id: 'p', name } }}><MilestonePage/></RouteMatch></HistoryRouter>,
      { user: alice },
    );
  };

  test('compare two milestones', async () => {
    stubApi({ 'GET /api/v1/milestones/2': milestones[1], 'GET /api/v1/milestones/4': milestones[3] });
    renderPage('2-best-denoiser', '4-bob');
    await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${SHA}`));
    expect(window.location.search).toBe(`?batch=sweep-3&filter=gain%3A4&reference=${'f'.repeat(40)}`);
  });

  test('compare with several milestones, stacked', async () => {
    expect(comparison_path(milestones[1], [milestones[3], milestones[0]])).toBe('/p/milestone/2-v1-0?vs=4-v1-0&vs=1-v1-0');
    stubApi({ 'GET /api/v1/milestones/2': milestones[1], 'GET /api/v1/milestones/4': milestones[3], 'GET /api/v1/milestones/1': milestones[0] });
    renderPage('2-best-denoiser', '4-bob&vs=1-release');
    await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${SHA}`));
    expect(window.location.search).toBe(`?batch=sweep-3&filter=gain%3A4&reference=${'f'.repeat(40)}&compare=${SHA}`);
  });

  test('a deleted reference: the milestone opens, and we say so', async () => {
    stubApi({ 'GET /api/v1/milestones/2': milestones[1], 'GET /api/v1/milestones/9': () => [404, { error: 'deleted' }] });
    const toast = vi.spyOn(toaster, 'show');
    renderPage('2-best-denoiser', '9-old-release');
    await waitFor(() => expect(window.location.pathname).toBe(`/p/commit/${SHA}`));
    expect(window.location.search).not.toContain('reference');
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringMatching(/Could not find the milestone “old release” \(#9\): the results are compared with the default reference/) }));
    toast.mockRestore();
  });

  test('a deleted milestone says what it was, and offers the other one', async () => {
    stubApi({ 'GET /api/v1/milestones/9': () => [404, { error: 'deleted' }], 'GET /api/v1/milestones/4': milestones[3] });
    renderPage('9-old-release', '4-bob');
    expect(await screen.findByText('Could not find the milestone “old release” (#9)')).toBeInTheDocument();
    expect(await screen.findByText(/Open the other milestone/)).toBeInTheDocument();
    // where to find the others: the project's milestones, in their dialog
    expect(screen.getByRole('button', { name: 'All milestones' })).toBeInTheDocument();
  });

  test("a milestone users can't see says who to ask", async () => {
    stubApi({ 'GET /api/v1/milestones/9': () => [403, {}] });
    renderPage('9-old-release');
    expect(await screen.findByText('You don\'t have access to the milestone “old release” (#9)')).toBeInTheDocument();
    expect(screen.getByText("Ask the project's owners for access.")).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  });

  test('not a milestone link', () => {
    renderPage('best');
    expect(screen.getByText('Could not find the milestone “best”')).toBeInTheDocument();
    expect(screen.getByText(/Milestone links look like/)).toBeInTheDocument();
  });
});


describe('datasets', () => {
  const best = milestones[1];

  test('the search matches what the runs used, and says so', () => {
    expect(dataset_label('/data/indoor/2024')).toBe('indoor/2024');
    expect(milestone_search_text(best)).toContain('dataset:/data/indoor/2024');
    expect(runs_matches(best, 'nightly')).toEqual([{ kind: 'qa batch', name: 'nightly-hdr' }]);
    expect(runs_matches(best, 'dataset:night').map(v => v.name)).toEqual(['/data/night']);
    // it matched by its own name: nothing to explain
    expect(runs_matches(best, 'denoiser')).toEqual([]);
  });

  test('in the milestones menu, with why it matched', () => {
    renderWithProviders(<MilestonesPanel project="p" onSelect={() => {}}/>, { user: alice, milestones: { p: milestones } });
    fireEvent.change(screen.getByLabelText('Search milestones'), { target: { value: 'dataset:indoor' } });
    expect(screen.getAllByText('Best denoiser')).toHaveLength(2);
    expect(screen.queryByText('Quick check')).toBeNull();
    expect(screen.getAllByText('dataset: indoor/2024')).toHaveLength(2);
  });

  test('the Manage dialog shows the notes and runs, and filters by dataset', () => {
    history.replace('/p/commits');
    renderWithProviders(<HistoryRouter history={history}><RouteMatch match={{ path: '/:project_id+/commits', params: { project_id: 'p' } }}>
      <ManageMilestones isOpen project="p" onClose={() => {}}/>
    </RouteMatch></HistoryRouter>, { user: alice, milestones: { p: milestones } });
    expect(screen.getByText('psnr +0.4')).toBeInTheDocument();
    expect(document.querySelector('.qa-runs-count').textContent).toBe('12 runs, 1 failed');
    fireEvent.change(screen.getByLabelText('Dataset'), { target: { value: 'qa-batch:nightly-hdr' } });
    expect(document.querySelectorAll('tbody tr')).toHaveLength(1);
    expect(screen.getByText('nightly-hdr')).toBeInTheDocument();
  });

  test('saving shows the datasets of the runs that match the filter', async () => {
    const outputs = {
      1: { test_input_database: '/data/indoor', data: { batch: 'nightly' }, platform: 'linux' },
      2: { test_input_database: '/data/night', data: { batch: 'nightly' }, platform: 'linux', is_failed: true },
      3: { output_type: 'optim_iteration' },
    };
    expect(summarize_loaded_runs(outputs, ['2'])).toEqual({ count: 1, failed: 1, missed: 0, databases: [{ name: '/data/night', runs: 1 }], batches: [{ name: 'nightly', runs: 1 }], platforms: [{ name: 'linux', runs: 1 }] });
    const missing = { ...outputs, 4: { missed: [{ reason: 'too dark' }] } };
    expect(runs_count_text(summarize_loaded_runs(missing, ['1', '2', '4']))).toBe('3 runs, 1 failed, 1 misses its targets');
    // milestones saved before it was counted
    expect(runs_count_text({ count: 3, failed: 0 })).toBe('3 runs');
    renderWithProviders(<>
      <CommitMilestoneButton project="p" commit={{ id: SHA, branch: 'main' }} batch={{ label: 'default', outputs, filtered: { outputs: ['1', '2'] } }} filter="indoor|night" runs={2}/>
      <MilestoneDialogHost/>
    </>, { user: alice, milestones: { p: [] } });
    fireEvent.click(screen.getByLabelText('Save as a milestone'));
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText('Datasets')).toBeInTheDocument();
    expect(dialog.getByText('data/night')).toBeInTheDocument();
    expect(dialog.getByText('qa batches')).toBeInTheDocument();
  });
});
