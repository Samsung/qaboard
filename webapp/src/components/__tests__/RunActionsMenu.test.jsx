/**
 * Tests for what users can do with a run: redo it, delete it, open it in WebCDE...
 * Run with: cd webapp && npm test -- RunActionsMenu
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { Button, PopoverNext } from '@blueprintjs/core';

import { RunActionsMenu, OutputActions } from '../tags';
import { toaster } from '../../toaster';
import { renderWithProviders } from '../../test-utils';


const output = { id: 7, test_input_path: 'scenes/indoor.mp4', test_input_metadata: {}, is_pending: false, deleted: false };
const renderMenu = (user = { is_logged: true, user_name: 'alice' }) => renderWithProviders(<RunActionsMenu output={output} project="p" commit={{ id: 'abc' }} />, { siteConfig: {}, user });


describe('RunActionsMenu', () => {
  beforeEach(() => vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 200 }))));
  afterEach(() => vi.unstubAllGlobals());

  it('asks before deleting a run, then names it', async () => {
    renderMenu();
    fireEvent.click(screen.getByText('Delete…'));
    const alert = within(screen.getByRole('alertdialog'));
    expect(alert.getByText('Delete scenes/indoor.mp4?')).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(alert.getByText('Delete run'));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/v1/output/7/', expect.objectContaining({ method: 'DELETE' })));
    // the toaster is mocked in setupTests.js
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Deleted scenes/indoor.mp4' }), 'run-action-7'));
  });

  it("says why runs can't be redone here, instead of redoing them", async () => {
    renderWithProviders(<RunActionsMenu output={output} project="p" commit={{ id: 'abc' }} />, {
      siteConfig: { batches: { start: 'no_runner', redo: 'no_runner' } }, user: { is_logged: true, user_name: 'alice' },
    });
    const note = await screen.findByTestId('batches-unavailable-menu');
    expect(note).toHaveTextContent("This QA-Board server doesn't redo runs itself, and no agent runs this project's.");
    expect(screen.getByText('Redo').closest('a')).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(note);
    const dialog = within(await screen.findByRole('dialog'));
    expect(dialog.getByText("Runs can't be redone from here")).toBeInTheDocument();
    expect(dialog.getByTestId('agent-command')).toHaveTextContent('qa agent run');
    expect(fetch.mock.calls.map(([url]) => url)).not.toContain('/api/v1/output/redo/7/');
  });

  it('redoes a run right away', async () => {
    renderMenu();
    fireEvent.click(screen.getByText('Redo'));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/v1/output/redo/7/', expect.objectContaining({ method: 'POST' })));
  });

  it('says that a run that ran local changes is redone without them', async () => {
    const local = { ...output, data: { local_changes: { dirty: true, files_total: 2 } } };
    renderWithProviders(<RunActionsMenu output={local} project="p" commit={{ id: 'abc' }} />, { siteConfig: {}, user: { is_logged: true, user_name: 'alice' } });
    fireEvent.click(screen.getByText('Redo'));
    const alert = within(screen.getByRole('alertdialog'));
    expect(alert.getByText('Redo scenes/indoor.mp4 without its local changes?')).toBeInTheDocument();
    expect(alert.getByText('qa restore 7')).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(alert.getByText('Redo without them'));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/v1/output/redo/7/', expect.objectContaining({ method: 'POST' })));
  });

  it("can delete only the run's files", async () => {
    renderMenu();
    fireEvent.click(screen.getByText('Delete output files…'));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByText('Delete files'));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/v1/output/7/?soft=true', expect.objectContaining({ method: 'DELETE' })));
  });

  it('confirms from the popover menu of the logs', async () => {
    renderWithProviders(<PopoverNext content={<RunActionsMenu output={output} project="p" commit={{ id: 'abc' }} />}>
      <Button aria-label="Run actions" />
    </PopoverNext>, { siteConfig: {}, user: { is_logged: true, user_name: 'alice' } });
    fireEvent.click(screen.getByLabelText('Run actions'));
    fireEvent.click(await screen.findByText('Delete…'));
    const confirm = within(await screen.findByRole('alertdialog')).getByText('Delete run');
    fireEvent.mouseDown(confirm);
    fireEvent.click(confirm);
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/v1/output/7/', expect.objectContaining({ method: 'DELETE' })));
  });

  it('is disabled for logged-out users, who are asked to log in', () => {
    renderMenu({ is_logged: false });
    expect(screen.getByTestId('login-menu-item')).toBeInTheDocument();
    expect(screen.getByText('Delete…').closest('[role="menuitem"]')).toHaveAttribute('aria-disabled', 'true');
  });

  it('cancels', async () => {
    renderMenu();
    fireEvent.click(screen.getByText('Delete…'));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByText('Cancel'));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(fetch).not.toHaveBeenCalled();
  });
});


describe('OutputActions', () => {
  afterEach(() => vi.unstubAllGlobals());

  it("says where to install WebCDE when it isn't running", async () => {
    vi.stubGlobal('fetch', vi.fn(async url => {
      if (url.startsWith('http://localhost:2020/')) throw new TypeError('Failed to fetch');
      return new Response('"cde run"', { status: 200 });
    }));
    const run = { ...output, platform: 'linux', configurations: [], output_dir_url: '/s/mnt/qaboard/run', output_type: 'run' };
    renderWithProviders(
      <OutputActions output={run} manifests={{ new: { 'sim/cde.sh': {} } }} project="p" commit={{ id: 'abcdef12' }}/>,
      { siteConfig: { webcde_installer: '\\\\server\\share\\WebCDE_Setup.exe' } },
    );
    fireEvent.click(screen.getByText('WebCDE'));
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({
      message: 'Could not connect to WebCDE (CDEWebService) on your computer. Please start WebCDE.exe (install it from \\\\server\\share\\WebCDE_Setup.exe).',
    })));
  });
});
