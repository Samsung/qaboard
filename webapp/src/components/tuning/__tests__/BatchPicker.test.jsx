/**
 * Run tests / tuning's field of batches to run: finding them, what they hold, editing them from the form.
 * Run with: cd webapp && npm test -- BatchPicker
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';

import { BatchPicker, parse_selection, format_selection } from '../BatchPicker';
import { renderWithProviders } from '../../../test-utils';
import { useAvailableTestsRequest } from '../availableTests';
import { toaster } from '../../../toaster';

let unsaved = false;
vi.mock('../BatchesEditor', () => ({
  BatchesEditor: ({ available_tests_files }) => <div data-testid="batches-editor">editing {available_tests_files.usr}</div>,
  hasUnsavedDraft: () => unsaved,
}));

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const text = body => Promise.resolve(new Response(body, { status: 200, headers: { 'Content-Type': 'text/html' } }));

const batches = [
  { name: 'smoke', kind: 'batch', files: ['qa/batches.yaml'], sources: ['commit'], inputs: 2 },
  { name: 'mine', kind: 'batch', files: ['alice.yml'], sources: ['qaboard'], inputs: 1 },
  { name: 'team', kind: 'batch', files: ['extra-batches.yml'], sources: ['qaboard'], inputs: 4, configurations: 2 },
];
const no_tests = { group_info: { tests: [] }, loading: false, error: null };
const props = { project: 'proj', commit: { id: 'abcdef12' }, tests: no_tests, available_tests_files: { gr: 'extra-batches', usr: 'alice' }, is_logged: true };

describe('BatchPicker', () => {
  beforeEach(() => { unsaved = false; useAvailableTestsRequest.setState({ request: null }); });
  afterEach(() => vi.restoreAllMocks());

  it('remembers the batches as text', () => {
    expect(parse_selection(' ci,  night-* ,,')).toEqual(['ci', 'night-*']);
    expect(parse_selection(undefined)).toEqual([]);
    expect(format_selection(['ci', 'night-*'])).toBe('ci, night-*');
  });

  const field = () => screen.getByLabelText('Find a batch, or type a name');

  it('finds batches as people type, and shows the tests of the chosen ones on demand', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ batches }));
    const tests = { group_info: { tests: Array.from({ length: 12 }, (_, i) => ({ input_path: `img/${i % 6}.jpg`, configurations: [i < 6 ? 'base' : { iso: 800 }] })) }, loading: false, error: null };
    const onChange = vi.fn();
    renderWithProviders(<BatchPicker {...props} value="smoke" onChange={onChange} tests={tests}/>);
    // the chosen batch, with what it holds once the list is there; the list only shows when people look for a batch
    expect(await screen.findByText('2 inputs')).toBeInTheDocument();
    expect(screen.getByTestId('batch-chip-smoke')).toHaveTextContent('smoke2 inputs');
    expect(screen.queryByTestId('batch-team')).not.toBeInTheDocument();
    // the tests are a line, until asked for
    const listed = screen.getByTestId('batch-tests');
    expect(listed).toHaveTextContent('12 tests6 inputs × 2 configurations');
    expect(listed).not.toHaveTextContent('img/5.jpg');
    fireEvent.click(screen.getByTestId('batch-tests-toggle'));
    expect(listed).toHaveTextContent('img/5.jpg');
    expect(listed).toHaveTextContent('{"iso":800}');
    fireEvent.change(screen.getByLabelText('Filter the tests'), { target: { value: 'img/3' } });
    expect(listed).not.toHaveTextContent('img/5.jpg');
    expect(listed).toHaveTextContent('img/3.jpg');

    fireEvent.focus(field());
    expect(screen.getByTestId('batch-team')).toHaveTextContent('4 inputs · 2 configs');
    expect(screen.getByTestId('batch-smoke')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('Yours')).toBeInTheDocument();
    fireEvent.change(field(), { target: { value: 'tea' } });
    expect(screen.queryByTestId('batch-mine')).not.toBeInTheDocument();
    // what matched, and where the batch comes from
    expect(screen.getByTestId('batch-team').querySelector('mark')).toHaveTextContent('tea');
    expect(screen.getByTestId('batch-team')).toHaveTextContent('shared');
    // Enter picks the best match
    fireEvent.keyDown(field(), { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith('smoke, team');
    expect(field()).toHaveValue('');
    fireEvent.click(screen.getByText('Clear'));
    expect(onChange).toHaveBeenLastCalledWith('');
  });

  it('is driven from the keyboard', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ batches }));
    const onChange = vi.fn();
    renderWithProviders(<BatchPicker {...props} value="smoke" onChange={onChange}/>);
    await screen.findByText('2 inputs');
    // the arrows open the list and move in it: yours, shared, then the code's
    fireEvent.keyDown(field(), { key: 'ArrowDown' });
    expect(field()).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('batch-mine')).toHaveAttribute('data-active', 'true');
    fireEvent.keyDown(field(), { key: 'ArrowDown' });
    expect(field()).toHaveAttribute('aria-activedescendant', screen.getByTestId('batch-team').id);
    fireEvent.keyDown(field(), { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith('smoke, team');
    // Enter on a chosen batch removes it, like Backspace in the empty field does the last one
    fireEvent.keyDown(field(), { key: 'ArrowUp' });
    expect(screen.getByTestId('batch-smoke')).toHaveAttribute('data-active', 'true');
    fireEvent.keyDown(field(), { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith('');
    fireEvent.keyDown(field(), { key: 'Backspace' });
    expect(onChange).toHaveBeenLastCalledWith('');
    fireEvent.keyDown(field(), { key: 'Escape' });
    expect(screen.queryByTestId('batch-options')).not.toBeInTheDocument();
    // several names at once, with commas: typed or pasted
    fireEvent.change(field(), { target: { value: 'team,' } });
    expect(onChange).toHaveBeenLastCalledWith('smoke, team');
    fireEvent.paste(field(), { clipboardData: { getData: () => 'mine, night-*\nsmoke' } });
    expect(onChange).toHaveBeenLastCalledWith('smoke, mine, night-*');
  });

  it('says what a pattern matches, and what a name the list does not have could be', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ batches: [...batches, { name: 'all', kind: 'alias', batches: ['smoke', 'team'] }] }));
    const onChange = vi.fn();
    const { rerender } = renderWithProviders(<BatchPicker {...props} value="" onChange={onChange}/>);
    fireEvent.focus(field());
    await screen.findByTestId('batch-mine');
    fireEvent.change(field(), { target: { value: '*m*' } });
    expect(screen.getByTestId('batch-use-typed')).toHaveTextContent('Use *m* — smoke, mine, team3 batches match');
    fireEvent.keyDown(field(), { key: 'Enter' });
    expect(onChange).toHaveBeenLastCalledWith('*m*');
    rerender(<BatchPicker {...props} value="*m*, smoek, all" onChange={onChange}/>);
    expect(screen.getByTestId('batch-chip-*m*')).toHaveTextContent('3 batches');
    expect(screen.getByTestId('batch-chip-all')).toHaveTextContent('2 batches');
    expect(screen.getByTestId('batch-chip-smoek')).toHaveTextContent('not in the batch files');
    fireEvent.click(within(screen.getByTestId('batch-guess')).getByRole('button'));
    expect(onChange).toHaveBeenLastCalledWith('*m*, smoke, all');
    fireEvent.click(screen.getByLabelText('Remove all'));
    expect(onChange).toHaveBeenLastCalledWith('*m*, smoek');
  });

  it("takes typed names when an agent of the project runs the batches: the server doesn't have the commit's batch files", async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ batches: [], files: [], warnings: [], agents: true }));
    const tests = { group_info: { tests: [], unlisted: true, warnings: [] }, loading: false, error: null };
    renderWithProviders(<BatchPicker {...props} tests={tests} value="nightly" onChange={vi.fn()} onChangeForThisRun={vi.fn()}/>);
    // a name the list doesn't have isn't a typo here
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    await screen.findByText(/An agent of the project runs the batch from its own copy of the repository/);
    expect(screen.getByTestId('batch-chip-nightly')).not.toHaveTextContent('not in the batch files');
    expect(screen.getByText('Tests found when the batch runs')).toBeInTheDocument();
    // nothing to edit or send from here: the batches are the commit's
    expect(screen.queryByTestId('batch-edit')).not.toBeInTheDocument();
    expect(screen.queryByTestId('batch-change-for-this-run')).not.toBeInTheDocument();
  });

  // a chosen batch's chip opens what it is, and what people can do with it
  const details = async name => {
    fireEvent.click(screen.getByLabelText(`${name}: details`));
    return screen.findByTestId(`batch-details-${name}`);
  };

  it('edits a batch of QA-Board in a panel, at the batch', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ batches }));
    renderWithProviders(<BatchPicker {...props} value="mine" onChange={() => {}}/>);
    await screen.findByText('1 input');
    const opened = await details('mine');
    expect(opened).toHaveTextContent('One of your batches: only you see it. It lists 1 input.');
    fireEvent.click(within(opened).getByLabelText('Edit mine'));
    expect(await screen.findByTestId('batches-editor')).toHaveTextContent('editing alice');
    expect(useAvailableTestsRequest.getState().request).toMatchObject({ file: 'alice', batch: 'mine' });
  });

  it("copies a batch of the code to the user's batches, to change it", async () => {
    const posted = [];
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
      if (url.startsWith('/api/v1/tests/batches?') && url.includes('definition=smoke'))
        return json({ batches: [...batches, { name: 'smoke-copy', kind: 'batch', files: ['alice.yml'], sources: ['qaboard'] }], definition: { inputs: ['a.jpg', 'b.jpg'], database: { linux: '/mnt/db' } } });
      if (url.startsWith('/api/v1/tests/batches?')) return json({ batches });
      if (url.startsWith('/api/v1/tests/groups?') && init?.method === 'POST') { posted.push(JSON.parse(init.body)); return json('OK'); }
      if (url.startsWith('/api/v1/tests/groups?')) return text('mine:\n  inputs: [x]\n');
      return json({});
    });
    const onChange = vi.fn();
    renderWithProviders(<BatchPicker {...props} value="smoke, team" onChange={onChange}/>);
    await screen.findByText('2 inputs');
    fireEvent.click(within(await details('smoke')).getByLabelText('Copy smoke to your batches'));
    await waitFor(() => expect(posted).toHaveLength(1));
    // a name that is free, after what the file had, with the file's defaults that applied to the batch
    expect(posted[0].groups).toBe('mine:\n  inputs: [x]\n\n# A copy of smoke\nsmoke-copy-2:\n  inputs:\n    - a.jpg\n    - b.jpg\n  database:\n    linux: /mnt/db\n');
    expect(fetch.mock.calls.find(([url, init]) => url.startsWith('/api/v1/tests/groups?') && init?.method === 'POST')[0]).toBe('/api/v1/tests/groups?project=proj&name=alice');
    // the copy replaces the batch in what runs, and opens in the editor
    await waitFor(() => expect(onChange).toHaveBeenCalledWith('smoke-copy-2, team'));
    expect(useAvailableTestsRequest.getState().request).toMatchObject({ file: 'alice', batch: 'smoke-copy-2' });
  });

  it("doesn't write over unsaved changes", async () => {
    unsaved = true;
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ batches }));
    const onChange = vi.fn();
    renderWithProviders(<BatchPicker {...props} value="smoke" onChange={onChange}/>);
    // until the list is there, we don't say the chosen batch is unknown
    expect(screen.getByTestId('batch-chip-smoke')).not.toHaveTextContent('not in the batch files');
    await screen.findByText('2 inputs');
    fireEvent.click(within(await details('smoke')).getByLabelText('Copy smoke to your batches'));
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Your batches have unsaved changes: save or discard them first.' })));
    expect(fetch.mock.calls.some(([url]) => url.startsWith('/api/v1/tests/groups'))).toBe(false);
    expect(onChange).not.toHaveBeenCalled();
    expect(await screen.findByTestId('batches-editor')).toBeInTheDocument();
  });

  it('says when nothing is defined, or when listing failed', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({}));
    const { unmount } = renderWithProviders(<BatchPicker {...props} value="" onChange={() => {}}/>);
    fireEvent.focus(field());
    expect(await screen.findByText(/No batch is defined yet/)).toBeInTheDocument();
    unmount();
    renderWithProviders(<BatchPicker {...props} is_logged={false} value="" onChange={() => {}}/>);
    fireEvent.focus(field());
    expect(screen.getByText('Sign in to list the batches.')).toBeInTheDocument();
  });
});
