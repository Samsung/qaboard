/**
 * The command palette: Ctrl+K or "/" opens it, users type, pick with the arrows and Enter, and go there.
 * Run with: cd webapp && npm test -- CommandPalette
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { flushSync } from 'react-dom';
import { MemoryRouter, useLocation } from 'react-router';

import { CommandPaletteProvider, PaletteButton, current_project } from '../CommandPalette';
import { ReleaseNotesProvider } from '../../releaseNotes/ReleaseNotes';
import { HelpSheetProvider } from '../../components/HelpSheet';
import { LAST_SEEN_KEY } from '../../releaseNotes/logic';
import { renderWithProviders } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';
import { page_commands, usePageCommands } from '../pageCommands';


const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', is_admin: false };
const recent = new Date(Date.now() - 3600 * 1000).toISOString();
const projects = {
  'kitefin/k3': { data: {}, my_latest_activity: recent },
  'kitefin/k5': { data: {} },
  'hdr/tonemap': { data: {} },
};
const sha = 'abc123'.padEnd(40, 'f');
const my_batches = [{ id: 7, label: 'sweep', project: 'hdr/tonemap', origin: 'webapp', valid_outputs: 3, pending_outputs: 0, failed_outputs: 1, latest_output_datetime: recent, commit: { id: sha, branch: 'feature' } }];

const json = data => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } });
const fetchMock = vi.fn(async url => {
  const { pathname, searchParams } = new URL(url, 'http://localhost');
  if (pathname === '/api/v1/projects') return json(projects);
  if (pathname === '/api/v1/batches') return json(my_batches);
  if (pathname === '/api/v1/project/branches') return json(['master', 'feature/denoise', 'denoise-v2'].filter(b => b.includes(searchParams.get('q'))));
  if (pathname === '/api/v1/collections') return json({ collections: [
    { id: 3, public_id: 'aaaaaaaaaaaaaaaa', name: 'night/hard-cases', project: 'group/repo', size: 12, pinned: true, description: 'iso >= 800' },
    { id: 4, name: 'day', project: 'group/repo', size: 1 },
  ] });
  if (pathname === '/api/v1/inputs') return json({ inputs: searchParams.get('q') === 'night' ? [{ id: 9, path: '/data/night/street-0042.raw', database: '/data' }] : [] });
  if (pathname === '/api/v1/commits') return json(searchParams.get('q') === 'id:abc1' ? [{ id: sha, message: 'Faster denoising\n\nDetails', branch: 'feature' }] : []);
  return json({});
});
const requests = path => fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname === path);

const Location = () => {
  const { pathname, search } = useLocation();
  return <output data-testid="location">{pathname}{search}</output>;
};

const renderApp = (url = '/', { user = alice, commands = null } = {}) => renderWithProviders(
  <MemoryRouter initialEntries={[url]}>
    <ReleaseNotesProvider load={() => Promise.resolve([])} popupDelay={0}>
      <HelpSheetProvider>
        <CommandPaletteProvider>
          <input aria-label="Some text box"/>
          {/* Monaco, where browsers have the EditContext API: not a textarea */}
          <div className="monaco-editor"><div className="native-edit-context" role="textbox" aria-multiline="true" tabIndex={0} aria-label="Some editor"/></div>
          <PaletteButton/>
          <Location/>
          {commands && <Page commands={commands}/>}
        </CommandPaletteProvider>
      </HelpSheetProvider>
    </ReleaseNotesProvider>
  </MemoryRouter>,
  { siteConfig: { docs_root: '/qa/' }, user },
);

// a page that adds its commands
const Page = ({ commands }) => { usePageCommands(() => commands); return null };

const press = (key, extra = {}) => fireEvent.keyDown(document.activeElement ?? document.body, { key, ...extra });
// Blueprint's lists pick items on Enter's keyup
const enter = target => {
  fireEvent.keyDown(target, { key: 'Enter' });
  fireEvent.keyUp(target, { key: 'Enter' });
};
const location = () => screen.getByTestId('location').textContent;

describe('the command palette', () => {
  beforeEach(() => {
    fetchMock.mockClear();
    vi.stubGlobal('fetch', fetchMock);
    localStorage.setItem(LAST_SEEN_KEY, '2099-12');
    usePrefsStore.setState({ favorites: { 'kitefin/k5': true }, theme: 'light' });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('opens with Ctrl+K, and goes to the project picked with the keyboard', async () => {
    renderApp();
    // nothing loads until it opens
    expect(requests('/api/v1/batches')).toHaveLength(0);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    press('k', { ctrlKey: true });
    const dialog = await screen.findByRole('dialog', { name: 'Search QA-Board' });
    const input = within(dialog).getByRole('combobox');
    expect(input).toHaveFocus();

    // pinned, then recently used projects, the user's batches, and pages
    const projects_group = await within(dialog).findByRole('group', { name: 'Projects' });
    expect(within(projects_group).getAllByRole('option').map(o => o.textContent)).toEqual(['kitefin/k5', 'kitefin/k3'].map(t => expect.stringContaining(t)));
    expect(await within(dialog).findByRole('group', { name: 'Your recent batches' })).toHaveTextContent('sweep');
    expect(requests('/api/v1/batches')[0].searchParams.get('scope')).toBe('mine');
    expect(requests('/api/v1/batches')[0].searchParams.get('limit')).toBe('8');

    fireEvent.change(input, { target: { value: 'k' } });
    await waitFor(() => expect(within(dialog).getAllByRole('option')[0]).toHaveTextContent('kitefin/k5'));
    // the first result is active
    expect(within(dialog).getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true');
    expect(input).toHaveAttribute('aria-activedescendant', within(dialog).getAllByRole('option')[0].id);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(within(dialog).getAllByRole('option')[1]).toHaveAttribute('aria-selected', 'true');
    enter(input);
    expect(location()).toBe('/kitefin/k3');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('opens the best match of what people typed, also when they press Enter before the list follows', async () => {
    renderApp();
    press('k', { ctrlKey: true });
    const input = await screen.findByRole('combobox');
    await screen.findByRole('group', { name: 'Projects' });
    expect(screen.getAllByRole('option')[0]).toHaveTextContent('kitefin/k5');
    act(() => {
      // the text is drawn at once, the list later (useDeferredValue): a slow machine has the time to get Enter in between
      flushSync(() => { fireEvent.change(input, { target: { value: 'tonemap' } }); });
      expect(input).toHaveValue('tonemap');
      expect(screen.getAllByRole('option')[0]).toHaveTextContent('kitefin/k5');
      enter(input);
    });
    expect(location()).toBe('/hdr/tonemap');
  });

  it('makes the best match active as results arrive, unless people picked another', async () => {
    let answer;
    fetchMock.mockImplementationOnce(() => new Promise(resolve => { answer = () => resolve(json({ 'group/repo': { data: {} } })); }));
    renderApp('/', { user: { ...alice, is_logged: false } });
    press('k', { ctrlKey: true });
    const input = await screen.findByRole('combobox');
    fireEvent.change(input, { target: { value: 'repo' } });
    // "report a bug"
    await waitFor(() => expect(screen.getAllByRole('option')[0]).toHaveTextContent('Send feedback'));
    await act(async () => answer());
    const best = await screen.findByRole('option', { name: /group\/repo/ });
    expect(screen.getAllByRole('option')[0]).toBe(best);
    expect(best).toHaveAttribute('aria-selected', 'true');
    fireEvent.mouseMove(screen.getByRole('option', { name: /Send feedback/ }));
    expect(screen.getByRole('option', { name: /Send feedback/ })).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(best).toHaveAttribute('aria-selected', 'true');
    enter(input);
    expect(location()).toBe('/group/repo');
  });

  it('offers what the page can do, first', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const tiles = vi.fn(), logs = vi.fn();
    renderApp('/', { commands: [
      { key: 'tiles', title: 'Show the runs as tiles', icon: 'layout-grid', suggested: true, run: tiles },
      { key: 'logs', title: 'Logs', icon: 'console', shortcut: 'l', url: '/x?selected_views=logs', run: logs },
      false,
    ] });
    press('k', { ctrlKey: true });
    const group = await screen.findByRole('group', { name: 'On this page' });
    expect(screen.getAllByRole('group')[0]).toBe(group);
    // the others show once people type
    expect(within(group).getAllByRole('option')).toHaveLength(1);
    const input = screen.getByRole('combobox');
    fireEvent.change(input, { target: { value: 'til' } });
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(1));
    enter(input);
    expect(tiles).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    // those that are links too open in a new tab
    press('k', { ctrlKey: true });
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'logs' } });
    const option = await screen.findByRole('option', { name: /Logs/ });
    expect(option).toHaveAttribute('href', '/x?selected_views=logs');
    expect(option).toHaveTextContent('l');
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter', ctrlKey: true });
    fireEvent.keyUp(screen.getByRole('combobox'), { key: 'Enter', ctrlKey: true });
    expect(open).toHaveBeenCalledWith('/x?selected_views=logs', '_blank', 'noopener');
    expect(logs).not.toHaveBeenCalled();
    enter(screen.getByRole('combobox'));
    expect(logs).toHaveBeenCalledTimes(1);
    expect(location()).toBe('/');
    open.mockRestore();
  });

  it('forgets the commands of a page people left', async () => {
    const { rerender } = renderWithProviders(<Page commands={[{ key: 'a', title: 'A', icon: 'add', run: () => {} }]}/>, {});
    expect(page_commands().map(({ key }) => key)).toEqual(['page-command:a']);
    rerender(<div/>);
    expect(page_commands()).toEqual([]);
  });

  it('opens with "/" and a button, but not while typing', async () => {
    renderApp();
    const box = screen.getByRole('textbox', { name: 'Some text box' });
    box.focus();
    fireEvent.keyDown(box, { key: '/' });
    fireEvent.keyDown(box, { key: 'k', ctrlKey: true });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const editor = screen.getByLabelText('Some editor');
    editor.focus();
    fireEvent.keyDown(editor, { key: '/' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    editor.blur();
    press('/');
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    press('Escape');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Search Ctrl K' }));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('keeps what users type before the search box has the focus', async () => {
    renderApp();
    fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true });
    fireEvent.keyDown(document.body, { key: 'k' });
    fireEvent.keyDown(document.body, { key: '5' });
    const input = await screen.findByRole('combobox');
    expect(input).toHaveValue('k5');
    expect(input).toHaveFocus();
    // Ctrl+K again closes it
    fireEvent.keyDown(input, { key: 'k', ctrlKey: true });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('stays open while Ctrl+K is held, and ignores keys composing text (IME)', async () => {
    renderApp();
    fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true });
    const input = await screen.findByRole('combobox');
    fireEvent.keyDown(input, { key: 'k', ctrlKey: true, repeat: true });
    fireEvent.keyDown(input, { key: 'k', ctrlKey: true, repeat: true });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true, keyCode: 229 });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it("finds pages, and does actions", async () => {
    renderApp();
    press('k', { ctrlKey: true });
    const input = await screen.findByRole('combobox');
    fireEvent.change(input, { target: { value: 'tokens' } });
    await waitFor(() => expect(screen.getAllByRole('option')[0]).toHaveTextContent('Access tokens'));
    enter(input);
    expect(location()).toBe('/settings/tokens');

    press('k', { ctrlKey: true });
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'dark' } });
    await waitFor(() => expect(screen.getAllByRole('option')[0]).toHaveTextContent('Switch to the dark theme'));
    fireEvent.click(screen.getAllByRole('option')[0]);
    expect(usePrefsStore.getState().theme).toBe('dark');
  });

  it('says when nothing matches', async () => {
    renderApp();
    press('k', { ctrlKey: true });
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'zzzzqq' } });
    expect(await screen.findByText('No results for “zzzzqq”')).toBeInTheDocument();
    // screen readers hear it from a live region next to the list
    expect(await screen.findByText('0 results')).toBeInTheDocument();
  });

  it("finds the project's branches and commits, debounced", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderApp('/group/repo/commits');
      press('k', { ctrlKey: true });
      const input = await screen.findByRole('combobox');
      fireEvent.change(input, { target: { value: 'd' } });
      fireEvent.change(input, { target: { value: 'deno' } });
      await act(() => vi.advanceTimersByTimeAsync(250));
      const branches = await screen.findByRole('group', { name: /Branches/ });
      expect(within(branches).getAllByRole('option').map(o => o.textContent)).toEqual([expect.stringContaining('denoise-v2'), expect.stringContaining('feature/denoise')]);
      // only the last query was sent, bounded
      expect(requests('/api/v1/project/branches').map(url => url.searchParams.get('q'))).toEqual(['deno']);
      expect(requests('/api/v1/project/branches')[0].searchParams.get('limit')).toBe('8');

      // a hash: we look for the commit first
      fireEvent.change(input, { target: { value: 'abc1' } });
      await act(() => vi.advanceTimersByTimeAsync(250));
      const commits = await screen.findByRole('group', { name: 'Commits' });
      expect(within(commits).getByRole('option')).toHaveTextContent('Go to commit abc123ff');
      expect(within(commits).getByRole('option')).toHaveTextContent('Faster denoising');
      expect(requests('/api/v1/commits')[0].searchParams.get('project')).toBe('group/repo');
      enter(input);
      expect(location()).toBe(`/group/repo/commit/${sha}`);
    } finally {
      vi.useRealTimers();
    }
  });

  it("finds the project's collections and inputs", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderApp('/group/repo/commits');
      press('/');
      const input = await screen.findByRole('combobox');
      fireEvent.change(input, { target: { value: 'night' } });
      await act(() => vi.advanceTimersByTimeAsync(250));
      const collections = await screen.findByRole('group', { name: 'Collections' });
      expect(within(collections).getByRole('option')).toHaveTextContent('night / hard-cases');
      expect(within(collections).getByRole('option')).toHaveTextContent('12 inputs');
      const inputs = await screen.findByRole('group', { name: 'Inputs' });
      expect(within(inputs).getByRole('option')).toHaveTextContent('street-0042.raw');
      expect(requests('/api/v1/inputs').at(-1).searchParams.get('q')).toBe('night');
      expect(requests('/api/v1/inputs').at(-1).searchParams.get('limit')).toBe('5');
      fireEvent.click(within(inputs).getByRole('option'));
      expect(location()).toBe('/group/repo/inputs?input=/data/night/street-0042.raw&in=/data');
    } finally {
      vi.useRealTimers();
    }
  });

  it("has the project's Data pages", async () => {
    renderApp('/group/repo/commits');
    press('k', { ctrlKey: true });
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'collections' } });
    await waitFor(() => expect(screen.getAllByRole('option')[0]).toHaveTextContent('Collections'));
    enter(screen.getByRole('combobox'));
    expect(location()).toBe('/group/repo/collections');
  });

  it("doesn't offer a group the pages that only projects have", async () => {
    renderApp('/kitefin');
    press('k', { ctrlKey: true });
    const input = await screen.findByRole('combobox');
    await screen.findByRole('group', { name: 'Projects' });
    fireEvent.change(input, { target: { value: 'trends' } });
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Projects' })).not.toBeInTheDocument());
    expect(screen.queryByRole('option', { name: /Trends/ })).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'k3' } });
    await waitFor(() => expect(screen.getAllByRole('option')[0]).toHaveTextContent('kitefin/k3'));
    expect(requests('/api/v1/project/branches')).toHaveLength(0);
  });

  it("doesn't look for branches outside of projects, nor batches for signed-out visitors", async () => {
    renderApp('/settings/profile', { user: { is_logged: false, user_id: null } });
    press('k', { ctrlKey: true });
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'sign' } });
    await waitFor(() => expect(screen.getAllByRole('option')[0]).toHaveTextContent('Sign in'));
    expect(requests('/api/v1/project/branches')).toHaveLength(0);
    expect(requests('/api/v1/batches')).toHaveLength(0);
  });
});

it('knows the current project', () => {
  expect(current_project('/')).toBeNull();
  expect(current_project('/settings/tokens')).toBeNull();
  expect(current_project('/projects')).toBeNull();
  expect(current_project('/group/repo/commit/abc')).toBe('group/repo');
  expect(current_project('/group/repo')).toBe('group/repo');
  expect(current_project('/admin/commits')).toBe('admin');
});
