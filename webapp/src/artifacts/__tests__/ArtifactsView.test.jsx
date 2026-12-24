/**
 * Tests for the Artifacts view, and the line about them in Run tests / tuning.
 * Run with: cd webapp && npx vitest run src/artifacts
 */
import { screen, fireEvent, act, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { ArtifactsView } from '../ArtifactsView';
import { ArtifactsLine } from '../ArtifactsLine';
import { artifact_groups, compare_files, comparison_text, select_files } from '../artifacts';
import { history } from '../../router';
import { code, renderWithProviders } from '../../test-utils';
import { ComparisonContext } from '../../hooks';

vi.mock('copy-to-clipboard', () => ({ default: vi.fn() }));
vi.mock('../../viewers/OutputViewer', () => ({
  OutputViewer: ({ manifests, expand_all, show_all_files }) => <div data-testid="viewer">{JSON.stringify({ new: Object.keys(manifests.new), reference: manifests.reference && Object.keys(manifests.reference), expand_all, show_all_files })}</div>,
}));

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const file = (sha256, groups, in_git, st_size = 1000) => ({ sha256, st_size, groups, ...(in_git === undefined ? {} : { in_git }) });

const saved = {
  files: {
    'build/isp.bin': file('b2', ['binary'], false, 2000),
    'models/net.onnx': file('m1', ['models'], false),
    'qaboard.yaml': file('y1', ['__qaboard.yaml', '__sub-qaboard.yaml'], true),
    'run.py': file('r1', ['binary'], true),
  },
  groups: ['__envrc', '__qaboard.yaml', '__sub-qaboard.yaml', 'binary', 'models'], problems: [],
  saved_at: '2027-05-02T10:00:00+00:00', sent_by: { user_name: 'ci-bot', trusted: true },
};
const saved_reference = { ...saved, files: { ...saved.files, 'build/isp.bin': file('b1', ['binary'], false) } };
const config = { artifacts: { binary: { glob: 'build/*' }, models: { glob: 'models/*' }, luts: { glob: 'luts/*' } } };

const serve = answers => vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
  const id = /\/api\/v1\/commit\/(\w+)\/artifacts\/groups/.exec(url)?.[1];
  const answer = answers[id];
  return Array.isArray(answer) ? json(...answer) : json(answer ?? { files: {}, groups: [], problems: [], saved_at: null });
});
const show = (search = '', props = {}) => {
  history.replace(`/p/commit/new${search}`);
  return renderWithProviders(<HistoryRouter history={history}>
    <ArtifactsView project="p" config={config} new_commit={{ id: 'new', artifacts_url: '/new' }} ref_commit={{ id: 'ref', artifacts_url: '/ref' }} {...props}/>
  </HistoryRouter>, { siteConfig: {} });
};
const viewer = async () => JSON.parse((await screen.findByTestId('viewer')).textContent);

afterEach(() => vi.restoreAllMocks());

describe('ArtifactsView', () => {
  it('shows the files of every group in one tree, compared with the reference', async () => {
    const fetch = serve({ new: saved, ref: saved_reference });
    show('', { ref_project: 'other' });
    expect(await viewer()).toEqual({ new: Object.keys(saved.files), reference: Object.keys(saved.files), expand_all: true, show_all_files: false });
    expect(fetch.mock.calls.map(([url]) => url).sort()).toEqual(['/api/v1/commit/new/artifacts/groups?project=p', '/api/v1/commit/ref/artifacts/groups?project=other']);
    const summary = screen.getByTestId('artifacts-summary');
    expect(summary).toHaveTextContent('4 files, 5.0 kB');
    expect(summary).toHaveTextContent('1 differs from the reference');
    expect(summary).toHaveTextContent(/Last saved May 2, 2027.* by ci-bot$/);
    expect(screen.getByText(/the files QA-Board needs to run this commit again/)).toBeInTheDocument();

    await act(async () => fireEvent.click(screen.getByLabelText('Show all files')));
    expect(history.location.search).toBe('?params_show_all_files=true');
    expect((await viewer()).show_all_files).toBe(true);
  });

  it('shows one group, chosen among those of qaboard.yaml and what qa always saves', async () => {
    serve({ new: saved, ref: saved_reference });
    show('?params_artifact=models');
    // nothing differs in the models: what was saved shows
    expect(await viewer()).toMatchObject({ new: ['models/net.onnx'], reference: ['models/net.onnx'], show_all_files: true });
    expect(screen.getByTestId('artifacts-summary')).toHaveTextContent('same as the reference');
    const groups = screen.getByRole('radiogroup', { name: 'Group of artifacts' });
    expect(within(groups).getAllByRole('radio').map(button => button.textContent)).toEqual(['All (4)', 'binary (2)', 'models (1)', 'luts (0)', 'always saved (1)']);
    await act(async () => fireEvent.click(within(groups).getByText('always saved (1)')));
    expect((await viewer()).new).toEqual(['qaboard.yaml']);
    await act(async () => fireEvent.click(within(groups).getByText('All (4)')));
    expect(history.location.search).toBe('');
  });

  it('says why a group has no files', async () => {
    serve({ new: saved });
    show('?params_artifact=luts');
    expect(await screen.findByText(/patterns in/)).toHaveTextContent("nothing matched luts's patterns in qaboard.yaml when the artifacts were saved");
    expect(screen.queryByTestId('viewer')).not.toBeInTheDocument();
  });

  it('shows everything for links to a group that is gone', async () => {
    serve({ new: saved, ref: saved_reference });
    show('?params_artifact=configurations');
    expect((await viewer()).new).toHaveLength(4);
  });

  it('hides the files that are in git, when qa said which are', async () => {
    serve({ new: saved, ref: saved_reference });
    show();
    await act(async () => fireEvent.click(await screen.findByLabelText('Hide files in git')));
    expect((await viewer()).new).toEqual(['build/isp.bin', 'models/net.onnx']);
  });

  it("doesn't call files added when the reference has no artifacts", async () => {
    const { in_git: _, ...from_older_qa } = file('1', ['binary']);
    serve({ new: { ...saved, sent_by: { user_name: 'eve', trusted: false }, files: { a: from_older_qa } } });
    show();
    expect(await viewer()).toEqual({ new: ['a'], expand_all: true, show_all_files: true });
    expect(screen.getByText('The reference has no artifacts to compare with')).toBeInTheDocument();
    expect(screen.queryByLabelText('Hide files in git')).not.toBeInTheDocument();
    expect(screen.getByTestId('artifacts-summary')).toHaveTextContent("by eve, not the project's CI nor an owner");
  });

  it('explains how to save them when there are none', async () => {
    serve({});
    show('', { config: {} });
    expect(await screen.findByText('No artifacts were saved for this commit')).toBeInTheDocument();
    expect(screen.getByText(code(/^artifacts:\n {2}build:/))).toBeInTheDocument();
    expect(screen.getByText(code(/make.*\nqa save-artifacts.*\nqa batch ci/))).toBeInTheDocument();
    expect(screen.getByText('Learn more')).toHaveAttribute('href', expect.stringMatching(/docs\/storage\/artifacts$/));
    expect(screen.queryByPlaceholderText('Filter by path')).not.toBeInTheDocument();
  });

  it('says when they were deleted, or their lists are unreadable', async () => {
    serve({ new: { files: {}, groups: [], problems: [], deleted: true } });
    const { unmount } = show();
    expect(await screen.findByText("This commit's artifacts were deleted")).toBeInTheDocument();
    unmount();
    serve({ new: { files: {}, groups: [], problems: ['Could not read the list of the group binary: Expecting value'] } });
    show();
    expect(await screen.findByText(/group binary: Expecting value/)).toBeInTheDocument();
    expect(screen.queryByText('No artifacts were saved for this commit')).not.toBeInTheDocument();
  });

  it('says when the server refuses, and offers to retry when it fails', async () => {
    serve({ new: [{ error: 'Not a member' }, 403] });
    const { unmount } = show();
    expect(await screen.findByText("You don't have access to this commit's artifacts")).toBeInTheDocument();
    expect(screen.getByText(/Not a member/).closest('details')).not.toHaveAttribute('open');
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    unmount();
    serve({ new: [{}, 502] });
    show();
    expect(await screen.findByText('Could not load the artifacts')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});

describe('ArtifactsLine', () => {
  const line = ref_commit => <HistoryRouter history={history}>
    <ComparisonContext.Provider value={{ ref_commit, ref_project: 'p' }}><ArtifactsLine project="p" commit={{ id: 'new' }}/></ComparisonContext.Provider>
  </HistoryRouter>;

  it('says what the runs use, how it differs from the reference, and opens the view', async () => {
    history.replace('/p/commit/new?selected_views=tuning');
    serve({ new: saved, ref: saved_reference });
    renderWithProviders(line({ id: 'ref' }));
    expect(await screen.findByText(/1 differs from the reference/)).toHaveTextContent("Uses this commit's artifacts: 4 files, 5.0 kB, 1 differs from the reference");
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'See them' })));
    expect(history.location.search).toBe('?selected_views=artifacts');
  });

  it('compares with nothing when the reference has none', async () => {
    serve({ new: saved });
    renderWithProviders(line({ id: 'ref' }));
    expect(await screen.findByText(/Uses this commit's artifacts/)).toHaveTextContent(/5\.0 kB$/);
  });

  it('says when there are none, and nothing when the server fails', async () => {
    serve({});
    const { unmount } = renderWithProviders(line());
    expect(await screen.findByText(/This commit has no saved artifacts/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'How to save them' })).toBeInTheDocument();
    unmount();
    vi.useFakeTimers();
    serve({ new: [{}, 500] });
    renderWithProviders(line());
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(screen.queryByTestId('artifacts-line')).not.toBeInTheDocument();
  });
});

describe('artifacts', () => {
  it("lists the groups of qaboard.yaml first, qa's own last, as one", () => {
    const artifacts = { files: { a: file('1', ['__build/*']), 'qaboard.yaml': file('1', ['__qaboard.yaml', 'binary']) }, groups: ['__batches.yaml', '__build/*', '__qaboard.yaml', 'binary'] };
    expect(artifact_groups(artifacts, config)).toEqual([
      { id: 'binary', label: 'binary', count: 1 }, { id: 'models', label: 'models', count: 0 }, { id: 'luts', label: 'luts', count: 0 },
      { id: '__build/*', label: 'build/*', count: 1 }, { id: '__qaboard', label: 'always saved', count: 1 },
    ]);
    expect(artifact_groups(undefined, undefined)).toEqual([]);
    expect(Object.keys(select_files(artifacts, { group: '__qaboard' }))).toEqual(['qaboard.yaml']);
  });

  it('counts added, removed and changed files, and those that cannot be compared', () => {
    const counts = compare_files({ same: file('1'), changed: file('1'), added: file('1'), hashless: { st_size: 1 } }, { same: file('1'), changed: file('2'), removed: file('1'), hashless: { st_size: 1 } });
    expect(counts).toEqual({ differ: 3, unknown: 1 });
    expect(comparison_text(counts)).toBe("3 differ from the reference, 1 can't be compared");
    expect(comparison_text({ differ: 0, unknown: 1 })).toBe("1 can't be compared");
  });
});
