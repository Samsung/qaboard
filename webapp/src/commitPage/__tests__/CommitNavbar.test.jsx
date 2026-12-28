/**
 * Tests for the navbars of the commits we compare.
 * Run with: cd webapp && npm test -- CommitNavbar
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import { CommitNavbar } from '../CommitNavbar';
import { MilestoneDialogHost } from '../../milestones/MilestoneDialog';
import { selection_from_url } from '../../routing/selection';
import { renderWithProviders } from '../../test-utils';
import { toaster } from '../../toaster';


const commit = {
  id: 'abcdef1234567890',
  message: 'Faster denoising',
  branch: 'feature/denoise',
  committer_name: 'alice',
  authored_datetime: '2026-10-01T10:00:00Z',
  batches: {},
  is_loaded: true,
};

const renderNavbar = (props = {}, search = '', user = { is_logged: true, user_name: 'alice' }) => {
  window.history.replaceState(null, '', `/p/commit/${commit.id}${search}`);
  const selected = selection_from_url({ path: '/:project_id+/commit/:name+', params: { project_id: 'p', name: commit.id } }, search);
  return renderWithProviders(<MemoryRouter>
    <CommitNavbar
      type="new"
      project="p"
      commit={commit}
      batch={{ label: 'default', filtered: {} }}
      filter=""
      selected={selected}
      update={() => () => {}}
      {...props}
    />
  </MemoryRouter>, { siteConfig: {}, milestones: { p: [] }, user });
};


describe('CommitNavbar', () => {
  afterEach(() => vi.unstubAllGlobals());

  // copying asks for a secure context, that jsdom doesn't have
  const mock_clipboard = () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal('isSecureContext', true);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    onTestFinished(() => { delete navigator.clipboard; });
    return writeText;
  };

  it("its ⋯ menu copies the branch name and the commit id, and links to its author's commits", async () => {
    const writeText = mock_clipboard();
    renderNavbar({ commit: { ...commit, branch: 'origin/feature/denoise' } });
    fireEvent.click(screen.getByLabelText('Commit and batch actions'));
    expect((await screen.findByText('Commits by alice')).closest('a')).toHaveAttribute('href', '/p/committer/alice');
    // as people check it out, without the remote's name
    fireEvent.click(screen.getByText('Copy the branch name'));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith('feature/denoise'));
    fireEvent.click(screen.getByLabelText('Commit and batch actions'));
    fireEvent.click(await screen.findByText('Copy the commit id'));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(commit.id));
  });

  it("the row copies the branch name and the commit id in a click", async () => {
    const writeText = mock_clipboard();
    renderNavbar();
    fireEvent.click(screen.getByRole('button', { name: 'Copy the branch name feature/denoise' }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith('feature/denoise'));
    fireEvent.click(screen.getByRole('button', { name: 'Copy the commit id abcdef1' }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(commit.id));
    // toasts are text
    await waitFor(() => expect(toaster.show).toHaveBeenLastCalledWith(expect.objectContaining({ message: 'Copied the commit id abcdef1' }), expect.anything()));
  });

  it("without a branch, there's none to copy", () => {
    renderNavbar({ commit: { ...commit, branch: null } });
    expect(screen.getByRole('button', { name: /Copy the commit id/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Copy the branch name/ })).toBeNull();
  });

  it("the reference can be removed, not the new results", async () => {
    renderNavbar();
    fireEvent.click(screen.getByLabelText('Commit and batch actions'));
    await screen.findByText('Copy the commit id');
    expect(screen.queryByText('Remove from comparison')).toBeNull();
  });

  it("what its ⋯ menu does to the row can be undone", async () => {
    renderNavbar({}, '?reference=1234567890abcdef');
    const before = `${window.location.pathname}${window.location.search}`;
    fireEvent.click(screen.getByLabelText('Commit and batch actions'));
    fireEvent.click(await screen.findByText('Swap new and the reference'));
    await waitFor(() => expect(window.location.pathname).toBe('/p/commit/1234567890abcdef'));
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Swapped new and the reference' }), 'selection-undo'));
    const { action } = toaster.show.mock.calls.at(-1)[0];
    expect(action.text).toBe('Undo');
    act(() => action.onClick());
    await waitFor(() => expect(`${window.location.pathname}${window.location.search}`).toBe(before));
  });

  it("shows the commit in another project", async () => {
    renderNavbar();
    fireEvent.click(screen.getByLabelText('Commit and batch actions'));
    fireEvent.click(await screen.findByText('Show the commit in another project…'));
    const input = await screen.findByRole('textbox', { name: 'The project' });
    fireEvent.change(input, { target: { value: 'group/fork' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(new URLSearchParams(window.location.search).get('new_project')).toBe('group/fork'));
    expect(window.location.pathname).toBe(`/p/commit/${commit.id}`);
  });

  // the header hides the star on phones: CSS shows the menu's item there only (.qa-phones-only)
  it('the ⋯ menu saves the results as a milestone, on phones', async () => {
    renderNavbar();
    renderWithProviders(<MilestoneDialogHost/>, { milestones: { p: [] }, user: { is_logged: true, user_name: 'alice' } });
    fireEvent.click(screen.getByLabelText('Commit and batch actions'));
    const item = await screen.findByRole('menuitem', { name: 'Save as a milestone…' });
    expect(item).toHaveClass('qa-phones-only');
    fireEvent.click(item);
    const dialog = await screen.findByRole('dialog', { name: 'Save as a milestone' });
    expect(within(dialog).getByText('abcdef12')).toBeInTheDocument();
  });

  // the ⋯ menu's submenus open on hover
  const openSubmenu = async (name, item) => {
    fireEvent.click(screen.getByLabelText('Commit and batch actions'));
    fireEvent.mouseEnter(await screen.findByText(name, { exact: true }));
    return screen.findByText(item);
  };

  it('asks before deleting a batch, and says the filter does not apply', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 200 })));
    const batch = { id: 3, label: 'nightly', outputs: { 1: {}, 2: {}, 3: {} }, valid_outputs: 3, failed_outputs: 0, filtered: { outputs: [1] } };
    renderNavbar({ commit: { ...commit, batches: { nightly: batch } }, batch, filter: 'indoor' }, '?batch=nightly&filter=indoor');
    fireEvent.click(await openSubmenu('Delete', 'Delete all runs…'));
    const alert = within(await screen.findByRole('alertdialog'));
    expect(alert.getByText('Delete all the 3 runs of nightly of abcdef1?')).toBeInTheDocument();
    expect(alert.getByText("The filter doesn't apply: the whole batch is deleted.")).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(alert.getByRole('button', { name: 'Delete runs' }));
    await waitFor(() => expect(fetch.mock.calls.some(([url, init]) => url.startsWith('/api/v1/batch/3/') && init.method === 'DELETE')).toBe(true));
    expect(fetch.mock.calls[0][0]).toContain('soft=false');
  });

  it('the delete dialog asks whether to keep the metadata', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 200 })));
    const batch = { id: 3, label: 'nightly', outputs: { 1: {}, 2: {} }, valid_outputs: 1, failed_outputs: 1, filtered: {} };
    renderNavbar({ commit: { ...commit, batches: { nightly: batch } }, batch }, '?batch=nightly');
    fireEvent.click(await openSubmenu('Delete', 'Delete failed runs…'));
    const alert = within(await screen.findByRole('alertdialog'));
    expect(alert.getByText('Delete the 1 failed run of nightly of abcdef1?')).toBeInTheDocument();
    fireEvent.click(alert.getByLabelText('Delete files, keep metadata'));
    expect(alert.getByText('Delete the files of the 1 failed run of nightly of abcdef1?')).toBeInTheDocument();
    fireEvent.change(alert.getByLabelText('Only delete files matching these patterns'), { target: { value: '*.png' } });
    fireEvent.click(alert.getByRole('button', { name: 'Delete files' }));
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    const [url, init] = fetch.mock.calls[0];
    expect(init.method).toBe('DELETE');
    expect(url).toContain('only_failed=true');
    expect(url).toContain('soft=true');
    expect(decodeURIComponent(url)).toContain('filter=*.png');
  });

  it("the batch's actions are in Manage the batch", async () => {
    const batch = { id: 3, label: 'nightly', outputs: { 1: {} }, valid_outputs: 1, failed_outputs: 0, filtered: {} };
    renderNavbar({ commit: { ...commit, batches: { nightly: batch } }, batch }, '?batch=nightly');
    fireEvent.click(await openSubmenu('Manage the batch', 'Rename the batch…'));
    expect(await screen.findByLabelText("The batch's new name")).toHaveValue('nightly');
  });

  it("doesn't show placeholders for a commit that failed to load", () => {
    const { container } = renderNavbar({ commit: { id: commit.id, batches: {}, is_loaded: true, error: '500 Internal Server Error' } });
    expect(screen.getByText('Could not load this commit')).toBeInTheDocument();
    expect(screen.getByText('Error')).toBeInTheDocument();
    expect(container.querySelector('.bp6-skeleton')).toBeNull();
  });

  it('asks signed-out users to sign in when the project is restricted', () => {
    const refused = { commit: { id: commit.id, batches: {}, is_loaded: true, error: "403 Forbidden: You don't have permission to access this project" } };
    renderNavbar(refused, '', { is_logged: false });
    expect(screen.getByText('Sign in to see this commit')).toBeInTheDocument();
  });

  it("doesn't ask signed-in users to sign in", () => {
    renderNavbar({ commit: { id: commit.id, batches: {}, is_loaded: true, error: "403 Forbidden" } });
    expect(screen.getByText('Could not load this commit')).toBeInTheDocument();
  });

  it('says when the reference is the same as the new commit', () => {
    renderNavbar({ type: 'ref', same_as_new: true });
    expect(screen.getByText('Same runs')).toBeInTheDocument();
  });
});
