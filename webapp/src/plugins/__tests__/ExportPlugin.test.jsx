/**
 * The export dialog: the web app names the runs, the server previews what the export does, then exports.
 * Run with: cd webapp && npm test -- ExportPlugin
 */
import { screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { ExportPlugin } from '../ExportPlugin';
import { history } from '../../routing/router';
import { renderWithProviders } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';
import { setPathMappings } from '../../utils/paths';
import copy from 'copy-to-clipboard';

vi.mock('copy-to-clipboard', () => ({ default: vi.fn() }));

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));

const new_batch = {
  filtered: { outputs: [1, 2] },
  outputs: {
    1: { id: 1, test_input_path: 'scenes/a.raw', configurations: ['base'], extra_parameters: {}, platform: 'linux', reference_id: 11 },
    2: { id: 2, test_input_path: 'scenes/b.raw', configurations: ['base'], extra_parameters: {}, platform: 'linux', reference_id: 12 },
  },
};
const ref_batch = {
  outputs: {
    11: { id: 11, test_input_path: 'scenes/a.raw', configurations: ['base'], extra_parameters: {}, platform: 'linux' },
    12: { id: 12, test_input_path: 'scenes/b.raw', configurations: ['base'], extra_parameters: {}, platform: 'linux' },
  },
};

const plan = (overrides = {}) => ({
  folder: '/exports/alice/p/2026-11-05-abcd1234', folder_exists: false, ours: true, existing_policy: 'replace', type: 'link',
  nb_files: 4, nb_runs: 4, runs_without_files: 0, folders_skipped: 0, nb_collisions: 0, collisions: [], nb_existing: 0, existing: [],
  errors: [], nb_errors: 0, file_in_names: true, max_files_per_run: 1, nb_crops: 0,
  files: [
    { to: 'scenes_a__out__new.png', run: 1, item: 0, side: 'new', file: 'out.png', region: null, exists: false },
    { to: 'scenes_a__out__v1.0.png', run: 11, item: 2, side: 'reference', file: 'out.png', region: null, exists: false },
  ],
  ...overrides,
});

// where two images differ: 8 regions, the largest first
const differences = Array.from({ length: 8 }, (_, i) => ({ x: 10 * i, y: 0, w: 8, h: 8, value: 1 - i / 10, diff: 1 - i / 10 }));
const server = ({ preview = plan(), exported, zip_preview } = {}) => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
  if (url.startsWith('/api/v1/output/image/diff')) return json(differences);
  if (url.startsWith('/api/v1/exports/zip/preview')) return json(zip_preview ?? {});
  if (url.startsWith('/api/v1/exports/preview')) return json(typeof preview === 'function' ? preview(JSON.parse(init.body)) : preview);
  if (url.startsWith('/api/v1/exports')) return json(exported ?? { ...plan(), nb_files_exported: 4, export_id: 7, mapping: '0.export.csv', skipped: [], nb_skipped: 0 });
  return json({});
});
const previews = fetch => fetch.mock.calls.filter(([url]) => url.startsWith('/api/v1/exports/preview')).map(([, init]) => JSON.parse(init.body));

const open = (props, options) => {
  renderWithProviders(<HistoryRouter history={history}>
    <ExportPlugin project="p" new_commit_id="abc" ref_commit_id="def" selected_batch_new="default" selected_batch_ref="default"
      config={{ outputs: { visualizations: [{ path: 'debug/:frame/out.png' }] } }}
      new_batch={new_batch} ref_batch={ref_batch} labels={{ new: 'new', reference: 'v1.0' }} {...props}/>
  </HistoryRouter>, options);
  fireEvent.click(screen.getByRole('button', { name: 'Export files' }));
};
const moreOptions = async () => fireEvent.click(await screen.findByRole('button', { name: /More options/ }));

describe('ExportPlugin', () => {
  // the dialog loads lazily: its first import (transforming its module tree) can take longer than a findBy waits on a
  // busy runner, so it's loaded once here, with its own timeout
  beforeAll(() => import('../ExportDialog'), 60_000);
  beforeEach(() => usePrefsStore.setState({ exportLast: {}, exportPresets: [] }));
  afterEach(() => vi.restoreAllMocks());

  it('shows the names before exporting, in color, then exports with them', async () => {
    const fetch = server();
    open();
    // the files of the first visualization
    expect(await screen.findByDisplayValue('debug/*/out.png')).toBeInTheDocument();
    // what the export would do, from the server: each part of the names in its color, and what it is on hover
    const files = await screen.findByRole('list', { name: 'Exported files' });
    await waitFor(() => expect(within(files).getAllByRole('listitem').map(i => i.querySelector('span').textContent)).toEqual(['scenes_a__out__new.png', 'scenes_a__out__v1.0.png']));
    const side = within(files).getAllByTitle('new or reference').at(-1);
    expect(side).toHaveTextContent('v1.0');
    expect(within(files).getAllByTitle('input')[0]).toHaveTextContent('scenes_a');
    // what each part says, with the values it takes
    const parts = screen.getByLabelText('What names say');
    expect(parts).toHaveTextContent('New or referencenew and v1.0, as on the page');
    const body = previews(fetch)[0];
    expect(body).toMatchObject({ project: 'p', files: 'debug/*/out.png', template: '{input}__{settings}__{file}__{region}__{side}', separator: '_', type: 'link', windows: true, file_in_names: 'auto' });
    expect(body.runs).toEqual([
      { id: 1, side: 'new', fields: { side: 'new', settings: '', input: 'scenes/a', input_name: 'a' } },
      { id: 2, side: 'new', fields: { side: 'new', settings: '', input: 'scenes/b', input_name: 'b' } },
      { id: 11, side: 'reference', fields: { side: 'v1.0', settings: '', input: 'scenes/a', input_name: 'a' } },
      { id: 12, side: 'reference', fields: { side: 'v1.0', settings: '', input: 'scenes/b', input_name: 'b' } },
    ]);
    expect(body.folder.id).toMatch(/^[0-9a-f]{8}$/);

    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
    expect(await screen.findByText(/4 files exported from 4 runs/)).toBeInTheDocument();
    const exported = fetch.mock.calls.find(([url, init]) => url.startsWith('/api/v1/exports?') && init.method === 'POST');
    expect(JSON.parse(exported[1].body).folder.id).toBe(body.folder.id);
    expect(screen.getByText('0.export.csv')).toBeInTheDocument();
    expect(screen.getAllByText('/exports/alice/p/2026-11-05-abcd1234').length).toBeGreaterThan(0);
    // the next export goes to a new folder
    await waitFor(() => expect(new Set(previews(fetch).map(b => b.folder.id)).size).toBe(2));
  });

  it("says once what went wrong when nothing was exported, with what to do and a reference for admins", async () => {
    const problem = (count, overrides = {}) => ({
      step: 'folder', actor: 'alice', code: 'EACCES', about: 'destination', count,
      message: "Your account (alice) can't write in the export's folder (creating folders).",
      hint: 'Check that you can write in /exports/alice/p/2026-11-05-abcd1234, or export into a new folder.',
      examples: [{ file: 'out.png', to: 'new/scenes_a__out.png', side: 'new', error: "Permission denied: '/exports/alice/p/2026-11-05-abcd1234/new'" }],
      ...overrides,
    });
    const failed = { ...plan(), type: 'copy', nb_files_exported: 0, export_id: 7, mapping: null, skipped: [], nb_skipped: 0,
      nb_failed: 50, nb_not_attempted: 30, reference: '0123456789ab', problems: [problem(50)],
      errors: ["Your account (alice) can't write in the export's folder (creating folders). (50 files) E.g. new/scenes_a__out.png: Permission denied"] };
    server({ exported: failed });
    open(undefined, { siteConfig: { support_url: 'mailto:qa-admins@example.com' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    expect(within(result).getByText('Nothing was exported')).toBeInTheDocument();
    expect(result).not.toHaveTextContent('files exported from');
    // one line for the 50 files, what to do, and why the others weren't tried
    expect(within(result).getAllByText(/can't write in the export's folder/)).toHaveLength(1);
    expect(result).toHaveTextContent('50 files');
    expect(result).toHaveTextContent('Check that you can write in');
    expect(result).toHaveTextContent("QA-Board stopped after the first 50 files failed: the other 30 files weren't tried.");
    expect(result).toHaveTextContent('Reference 0123456789ab');
    const report = within(result).getByRole('link', { name: 'Report it' });
    expect(decodeURIComponent(report.getAttribute('href'))).toContain('Reference: 0123456789ab');
    // the server's error, for those who look
    expect(within(result).getByText('Examples')).toBeInTheDocument();
    // no success message, no "copied" toast
    expect(screen.queryByText(/Copied the export folder/)).not.toBeInTheDocument();
  });

  it("checks what the user's account can do before copying, and offers links instead", async () => {
    const fetch = server({ preview: body => body.type === 'copy'
      ? plan({ type: 'copy', copy_check: { user: 'alice', groups_known: false, nb_checked: 4, error: null, folder_error: "Permission denied: '/exports/alice/p/2026-11-05-abcd1234'",
          unreadable: [{ side: 'reference', error: "Permission denied: '/runs/ref/out.png'" }] } })
      : plan() });
    open();
    await moreOptions();
    fireEvent.click(await screen.findByRole('radio', { name: 'Copies' }));
    expect(await screen.findByText("You can't write in this folder")).toBeInTheDocument();
    expect(screen.getByText("Your account can't read some runs' files")).toBeInTheDocument();
    expect(screen.getByText(/1 of the 4 files checked can't be read by your account \(alice\), from the reference runs/)).toBeInTheDocument();
    expect(screen.getByText(/QA-Board only knows your account's primary group/)).toBeInTheDocument();
    // the copies would fail: no export
    expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeDisabled();
    fireEvent.click(screen.getAllByRole('button', { name: 'Export links instead' })[0]);
    expect(screen.getByRole('radio', { name: 'Links' })).toBeChecked();
    expect(previews(fetch).some(body => body.type === 'copy')).toBe(true);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeEnabled());
    expect(screen.queryByText("You can't write in this folder")).not.toBeInTheDocument();
  });

  it("offers copies when the server can't write links in the folder", async () => {
    const fetch = server({ preview: body => body.type === 'copy' ? plan({ type: 'copy' }) : {} });
    const answer = fetch.getMockImplementation();
    fetch.mockImplementation((url, init) => url.startsWith('/api/v1/exports/preview') && JSON.parse(init.body).type === 'link'
      ? json({ error: "Links are made by the QA-Board server, and it can't write in /mine.", reason: 'folder_not_writable' }, 403)
      : answer(url, init));
    open();
    expect(await screen.findByText(/Links are made by the QA-Board server/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Export copies instead' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeEnabled());
    expect(previews(fetch).at(-1).type).toBe('copy');
  });

  it("says when the server can't make copies at all, and offers links instead", async () => {
    server({ preview: body => body.type === 'copy'
      ? plan({ type: 'copy', copy_check: { user: 'alice', groups_known: true, nb_checked: 4, folder_error: null, unreadable: [],
          server_error: "QA-Board's server can't act as you, so it can't make copies. Export links instead, and tell your QA-Board admins." } })
      : plan() });
    open();
    await moreOptions();
    fireEvent.click(await screen.findByRole('radio', { name: 'Copies' }));
    expect(await screen.findByText("QA-Board can't make copies")).toBeInTheDocument();
    // not the user's account: no "you can't write"
    expect(screen.queryByText("You can't write in this folder")).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Export links instead' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeEnabled());
  });

  it('says how many files failed when others were exported', async () => {
    server({ exported: { ...plan(), nb_files_exported: 3, export_id: 7, mapping: '0.export.csv', skipped: [], nb_skipped: 0, nb_failed: 1, nb_not_attempted: 0,
      reference: 'abcdefabcdef', errors: ['The storage is full. E.g. scenes_b__out__new.png: No space left on device'],
      problems: [{ step: 'link', actor: 'server', code: 'ENOSPC', about: 'destination', count: 1, message: 'The storage is full.', hint: 'Free some space.', examples: [] }] } });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    expect(result).toHaveTextContent('3 files exported from 4 runs, 1 file failed');
    expect(result).toHaveTextContent('The storage is full.');
    expect(result).toHaveTextContent('1 file');
    // the problem's line in `errors` isn't shown twice
    expect(result).not.toHaveTextContent('No space left on device');
    // with the default support address, QA-Board's public issue tracker, no report link: it has the folders' paths
    expect(within(result).queryByRole('link', { name: 'Report it' })).not.toBeInTheDocument();
  });

  it("says the file only when runs have several, and doesn't talk about new and reference without a reference", async () => {
    const fetch = server({ preview: plan({ file_in_names: false, files: [{ to: 'scenes_a.png', run: 1, item: 0, side: 'new', file: 'out.png', region: null, exists: false }] }) });
    const alone = { ...new_batch, outputs: { 1: { ...new_batch.outputs[1], reference_id: null }, 2: { ...new_batch.outputs[2], reference_id: null } } };
    open({ new_batch: alone, ref_batch: { outputs: {} }, config: { outputs: { visualizations: [{ path: 'out.png' }] } } });
    const parts = await screen.findByLabelText('What names say');
    expect(parts).toHaveTextContent('new or reference (no reference: one version)');
    expect(screen.queryByRole('radio', { name: 'A folder for new, one for reference' })).not.toBeInTheDocument();
    await waitFor(() => expect(parts).toHaveTextContent('file (one out.png per run)'));
    expect(previews(fetch)[0].runs.map(r => r.fields.side)).toEqual(['', '']);
    // users can always say it
    fireEvent.click(screen.getByRole('button', { name: 'Always say it' }));
    await waitFor(() => expect(previews(fetch).at(-1).file_in_names).toBe(true));
  });

  it('names a batch exported alone, e.g. after its tuning', async () => {
    const fetch = server();
    const alone = { ...new_batch, outputs: { 1: { ...new_batch.outputs[1], reference_id: null }, 2: { ...new_batch.outputs[2], reference_id: null } } };
    open({ new_batch: alone, ref_batch: { outputs: {} }, selected_batch_new: 'tuning-gain' });
    const parts = await screen.findByLabelText('What names say');
    fireEvent.click(within(parts).getByRole('button', { name: 'Name them' }));
    fireEvent.click(within(parts).getByRole('button', { name: /The batch: tuning-gain/ }));
    expect(screen.getByLabelText('Label in names')).toHaveValue('tuning-gain');
    await waitFor(() => expect(previews(fetch).at(-1).runs.map(r => r.fields.side)).toEqual(['tuning-gain', 'tuning-gain']));
    expect(previews(fetch).at(-1).sides.new.label).toBe('tuning-gain');
    expect(parts).not.toHaveTextContent('no reference: one version');
    fireEvent.click(within(parts).getByRole('button', { name: 'Remove' }));
    expect(parts).toHaveTextContent('no reference: one version');
  });

  it('exports the folders the pattern matches, with their files', async () => {
    const fetch = server({ preview: body => body.folders
      ? plan({ nb_folders: 1, nb_in_folders: 2, files: [
        { to: 'scenes_a__dma_out__new/frame_0.bin', run: 1, item: 0, side: 'new', file: 'dma_out/frame_0.bin', folder: { to: 'scenes_a__dma_out__new', file: 'dma_out' }, region: null, exists: false },
      ] })
      : plan({ folders_skipped: 2, nb_files: 0, files: [] }) });
    open({ config: { outputs: { visualizations: [{ path: 'dma_out' }] } } });
    expect(await screen.findByText(/1 folder with the 2 files in it/)).toBeInTheDocument();
    expect(previews(fetch)[0].folders).toBe(true);
    // the folder's name in colors, then its file
    const list = await screen.findByRole('list', { name: 'Exported files' });
    await waitFor(() => expect(within(list).getByTitle('file')).toHaveTextContent('dma_out'));
    expect(list).toHaveTextContent('scenes_a__dma_out__new/frame_0.bin');
    fireEvent.click(screen.getByRole('button', { name: 'Only files' }));
    expect(await screen.findByText(/2 folders match the pattern, not exported/)).toBeInTheDocument();
    expect(previews(fetch).at(-1).folders).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Export them with their files' }));
    // the preview of the folders, again (cached)
    expect(await screen.findByText(/1 folder with the 2 files in it/)).toBeInTheDocument();
  });

  it('says when links are symbolic: Windows may not open them', async () => {
    server({ exported: { ...plan(), nb_files_exported: 4, nb_symlinks: 4, export_id: 7, mapping: '0.export.csv', skipped: [], nb_skipped: 0 } });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    expect(result).toHaveTextContent('4 files are symbolic links');
  });

  it("says which files come from the project's bucket, and that they're downloaded", async () => {
    const in_bucket = { files: [{ ...plan().files[0], storage: 'bucket', size: 3 * 1024 ** 2 }, plan().files[1]], nb_downloads: 1, download_bytes: 3 * 1024 ** 2 };
    server({ preview: plan(in_bucket), exported: { ...plan(in_bucket), nb_files_exported: 4, nb_downloaded: 1, downloaded_bytes: 3 * 1024 ** 2, mapping: '0.export.csv', skipped: [], nb_skipped: 0 } });
    open();
    expect(await screen.findByText("1 file (3 MB) comes from the project's bucket and will be downloaded: they will be copies, not links, and take space.")).toBeInTheDocument();
    expect(within(await screen.findByRole('list', { name: 'Exported files' })).getByTitle("In the project's bucket: downloaded")).toHaveTextContent('3 MB');
    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
    expect(await screen.findByRole('region', { name: 'Last export' })).toHaveTextContent("1 file was downloaded from the project's bucket (3 MB): they are copies, not links.");
  });

  it('refuses exports that would download more than the server allows', async () => {
    server({ preview: plan({ nb_downloads: 2, download_bytes: 5 * 1024 ** 3, limit: { bytes: 5 * 1024 ** 3, max: 2 * 1024 ** 3, error: 'This export would download 5 GB (2 files) from the project\'s bucket' } }) });
    open();
    expect(await screen.findByText(/This export would download 5 GB/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeDisabled();
  });

  it("doesn't export names used by several files, and says how to fix them", async () => {
    server({ preview: plan({ nb_collisions: 1, collisions: [{ to: 'out.png', count: 4, sources: [{ run: 1, side: 'new', file: 'out.png' }, { run: 2, side: 'new', file: 'out.png' }] }] }) });
    open();
    expect(await screen.findByText('1 name is used by several files')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeDisabled();
    // one click adds the run's id
    fireEvent.click(screen.getByRole('button', { name: /the run's id: always unique/ }));
    expect(screen.getByLabelText('Template')).toHaveValue('{input}__{settings}__{file}__{region}__{side}__{run}');
  });

  it('checks that Windows can open the paths, unless users turn it off', async () => {
    server({ preview: body => body.windows
      ? plan({ nb_too_long: 4, too_long: [{ to: 'scenes_a__out__new.png', length: 270 }], max_path: 259 })
      : plan() });
    open();
    expect(await screen.findByText('4 paths are too long for Windows')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /Turn off Windows-compatible names/ }));
    await moreOptions();
    expect(screen.getByRole('checkbox', { name: 'Windows-compatible names' })).not.toBeChecked();
    expect(screen.getByRole('button', { name: /More options/ })).toHaveTextContent('1 changed');
    // the preview comes back without the problem
    await waitFor(() => expect(screen.queryByText('4 paths are too long for Windows')).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('button', { name: 'Export 4 files' })).toBeEnabled());
  });

  it('lists the settings that differ, and lets users pick them', async () => {
    const fetch = server();
    const tuning = {
      filtered: { outputs: [1, 2] },
      outputs: {
        1: { id: 1, test_input_path: 'a.raw', configurations: ['base'], extra_parameters: { gain: 1, iso: 100 }, platform: 'linux' },
        2: { id: 2, test_input_path: 'a.raw', configurations: ['base'], extra_parameters: { gain: 2 }, platform: 'linux' },
      },
    };
    open({ new_batch: tuning, ref_batch: { outputs: {} } });
    const parts = await screen.findByLabelText('What names say');
    // gain is enough to tell them apart
    expect(parts).toHaveTextContent('what tells runs on the same input apart: gain=1, gain=2');
    fireEvent.click(within(parts).getByRole('button', { name: 'Change' }));
    expect(screen.getByRole('group', { name: 'Settings in names' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /gain/ })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /iso/ })).not.toBeChecked();
    const sent = () => previews(fetch).at(-1).runs.map(r => r.fields.settings);
    await waitFor(() => expect(sent()).toEqual(['gain=1', 'gain=2']));
    // a run only says the parameters it sets...
    fireEvent.click(screen.getByRole('checkbox', { name: /iso/ }));
    await waitFor(() => expect(sent()).toEqual(['gain=1,iso=100', 'gain=2']));
    // ...unless every name should say every setting, for scripts
    fireEvent.click(screen.getByRole('checkbox', { name: /Only in the names that need them/ }));
    await waitFor(() => expect(sent()).toEqual(['gain=1,iso=100', 'gain=2,iso=default']));
    fireEvent.click(screen.getByRole('checkbox', { name: /Only in the names that need them/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: /iso/ }));
    fireEvent.change(screen.getByLabelText('Parameters and their values'), { target: { value: '-' } });
    await waitFor(() => expect(sent()).toEqual(['gain-1', 'gain-2']));
  });

  it('exports only the new results or only the reference, renames them, and puts @ before them', async () => {
    const fetch = server();
    open({ nb_references: 2 });
    const runs = () => previews(fetch).at(-1)?.runs.map(r => [r.id, r.side, r.fields.side]);
    await waitFor(() => expect(runs()).toHaveLength(4));
    // several references on the page: the one shown is exported
    // (it shows once the page's references are known: not always in the render that lists the runs)
    expect(await screen.findByText(/The page compares with 2 references/)).toHaveTextContent('the export takes the one shown, v1.0');
    // names only for this export, and what's before them
    fireEvent.click(within(screen.getByLabelText('What names say')).getByRole('button', { name: 'Rename' }));
    fireEvent.change(screen.getByLabelText('Reference'), { target: { value: 'baseline' } });
    fireEvent.change(screen.getByLabelText('Before it'), { target: { value: '@' } });
    await waitFor(() => {
      expect(previews(fetch).at(-1).template).toBe('{input}__{settings}__{file}__{region}@{side}');
      expect(runs()).toEqual([[1, 'new', 'new'], [2, 'new', 'new'], [11, 'reference', 'baseline'], [12, 'reference', 'baseline']]);
    });
    // it's still the layout "One folder"
    expect(screen.getByRole('radio', { name: 'One folder' })).toBeChecked();
    fireEvent.click(screen.getByRole('radio', { name: 'Only new' }));
    await waitFor(() => expect(runs()).toEqual([[1, 'new', ''], [2, 'new', '']]));
    expect(screen.getByLabelText('What names say')).toHaveTextContent('new or reference (only the new results exported)');
    expect(screen.queryByRole('radio', { name: 'A folder for new, one for reference' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: 'Only v1.0' }));
    await waitFor(() => expect(runs()).toEqual([[11, 'reference', ''], [12, 'reference', '']]));
  });

  it('asks for feedback after an export', async () => {
    server();
    open({}, { siteConfig: { support_url: 'mailto:qaboard@example.com' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
    const link = await screen.findByRole('link', { name: 'Tell us' });
    expect(link.getAttribute('href')).toMatch(/^mailto:qaboard@example\.com\?subject=Feedback%20on%20the%20new%20Export&body=/);
  });

  it('separates runs from different batches of qaboard.yaml on the same input', async () => {
    const fetch = server();
    const batches = {
      filtered: { outputs: [1, 2] },
      outputs: {
        1: { id: 1, test_input_path: 'a.raw', configurations: ['base'], extra_parameters: {}, platform: 'linux', data: { batch: 'night' } },
        2: { id: 2, test_input_path: 'a.raw', configurations: ['base'], extra_parameters: {}, platform: 'linux', data: { batch: 'day' } },
      },
    };
    open({ new_batch: batches, ref_batch: { outputs: {} } });
    await waitFor(() => expect(previews(fetch).at(-1)?.runs.map(r => r.fields.settings)).toEqual(['night', 'day']));
  });

  // Two tests, not one: together they ran over the 5 s limit on CI's slower machines
  it("starts with the last export's settings and saves presets", async () => {
    server();
    usePrefsStore.setState({ exportLast: { p: { template: '{side}/{input}__{file}', separator: '_', files: '*.tif', windows: false } } });
    open();
    expect(await screen.findByDisplayValue('*.tif')).toBeInTheDocument();
    expect(screen.getByLabelText('Template')).toHaveValue('{side}/{input}__{file}');
    fireEvent.click(screen.getByRole('button', { name: 'Presets' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Save these settings as a preset…' }));
    fireEvent.change(screen.getByLabelText('Preset name'), { target: { value: 'For my script' } });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Only for this project' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(usePrefsStore.getState().exportPresets).toMatchObject([{ name: 'For my script', project: 'p', settings: { files: '*.tif', windows: false } }]);
  });

  it("applies presets, and disables those that don't fit", async () => {
    server();
    usePrefsStore.getState().saveExportPreset({ name: 'For my script', project: 'p', settings: { template: '{side}/{input}__{file}', separator: '_', files: '*.tif', windows: false } });
    open();
    // another layout, then the preset again
    fireEvent.click(await screen.findByRole('radio', { name: 'One folder' }));
    expect(screen.getByLabelText('Template')).toHaveValue('{input}__{settings}__{file}__{region}__{side}');
    // a preset whose names don't tell new and reference apart doesn't fit, and says why
    act(() => usePrefsStore.getState().saveExportPreset({ name: 'No side', project: null, settings: { template: '{input}__{file}', separator: '_' } }));
    fireEvent.click(screen.getByRole('button', { name: 'Presets' }));
    const no_side = await screen.findByRole('menuitem', { name: /No side/ });
    expect(no_side).toHaveAttribute('aria-disabled', 'true');
    expect(no_side).toHaveTextContent("Doesn't fit these runs. Runs would get the same names: they don't say new or reference.");
    fireEvent.click(screen.getByRole('menuitem', { name: /For my script/ }));
    expect(screen.getByLabelText('Template')).toHaveValue('{side}/{input}__{file}');
    expect(screen.getByRole('button', { name: 'Preset: For my script' })).toBeInTheDocument();
  });

  it('exports crops of regions of interest: the presets, quarters...', async () => {
    const fetch = server();
    const with_rois = { ...new_batch, outputs: {
      ...new_batch.outputs,
      1: { ...new_batch.outputs[1], test_input_metadata: { roi: [{ x: 1, y: 2, w: 3, h: 4, label: 'face' }] } },
    } };
    open({ new_batch: with_rois, config: { outputs: { visualizations: [{ path: 'out.png' }] } } });
    fireEvent.click(await screen.findByRole('checkbox', { name: /crops of the images' regions of interest/ }));
    // the presets, by default: the input's regions
    expect(screen.getByRole('checkbox', { name: /Presets/ })).toBeChecked();
    fireEvent.click(screen.getByRole('checkbox', { name: /Quarters/ }));
    await waitFor(() => {
      const body = previews(fetch).at(-1);
      expect(body.whole_files).toBe(true);
      expect(body.runs.find(r => r.id === 1).regions.map(r => r.name)).toEqual(['face', 'top-left', 'top-right', 'bottom-left', 'bottom-right']);
      // the reference is cropped at the same place
      expect(body.runs.find(r => r.id === 11).regions.map(r => r.name)).toEqual(['face', 'top-left', 'top-right', 'bottom-left', 'bottom-right']);
      expect(body.runs.find(r => r.id === 2).regions[0]).toEqual({ name: 'top-left', x: 0, y: 0, w: 0.5, h: 0.5, unit: 'fraction', source: 'quarters' });
    });
    // finding where images differ is for one file: here, it's one
    expect(screen.getByLabelText('What names say')).toHaveTextContent('crops only: face, top-left, top-right');
  });

  it('crops the 5 largest differences of each image, or as many as users want', async () => {
    const fetch = server();
    const with_dirs = batch => ({ ...batch, outputs: Object.fromEntries(Object.entries(batch.outputs).map(([id, o]) => [id, { ...o, output_dir_url: `/s/runs/${id}` }])) });
    open({ new_batch: with_dirs(new_batch), ref_batch: with_dirs(ref_batch), config: { outputs: { visualizations: [{ path: 'out.png' }] } } },
      { user: { is_logged: true, user_name: 'alice' } });
    fireEvent.click(await screen.findByRole('checkbox', { name: /crops of the images' regions of interest/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: /Where they differ: perceptual/ }));
    const diffs = run => previews(fetch).at(-1)?.runs.find(r => r.id === run)?.regions?.map(r => r.name);
    await waitFor(() => expect(diffs(1)).toEqual(['diff-01', 'diff-02', 'diff-03', 'diff-04', 'diff-05']));
    // the reference is cropped at the same places
    expect(diffs(11)).toEqual(diffs(1));
    expect(screen.getByRole('checkbox', { name: /Where they differ: perceptual/ }).closest('label')).toHaveTextContent('10 regions in 2 runs (of 16 found)');
    fireEvent.change(screen.getByLabelText('Differences per image'), { target: { value: '2' } });
    await waitFor(() => expect(diffs(2)).toEqual(['diff-01', 'diff-02']));
    // what they don't mean yet isn't applied
    fireEvent.change(screen.getByLabelText('Differences per image'), { target: { value: '' } });
    expect(screen.getByLabelText('Differences per image')).toHaveValue(null);
    fireEvent.blur(screen.getByLabelText('Differences per image'));
    expect(screen.getByLabelText('Differences per image')).toHaveValue(2);
  });

  it('says a script may be all users need', async () => {
    server();
    open();
    expect(await screen.findByText(/You may not need an export/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy a Python snippet' })).toBeInTheDocument();
  });

  it('remembers the settings of the last export', async () => {
    server();
    open();
    fireEvent.click(await screen.findByRole('radio', { name: 'A folder for new, one for reference' }));
    expect(screen.getByLabelText('Template')).toHaveValue('{side}/{input}__{settings}__{file}__{region}');
    fireEvent.change(screen.getByLabelText('Template'), { target: { value: '{input}__{nope}' } });
    expect(await screen.findByText(/Unknown field \{nope\}/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: 'A folder for new, one for reference' }));
    // the button says how many files once the preview is back, after its debounce: like above, slow CI runners need time
    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
    await waitFor(() => expect(usePrefsStore.getState().exportLast.p).toMatchObject({ layout: 'by-side', template: '{side}/{input}__{settings}__{file}__{region}', files: 'debug/*/out.png', settings_keys: null, file_in_names: 'auto' }));
  });

  // the collection's name is checked apart from the preview (GET /collections/name-check)
  const name_check = (url, taken = []) => {
    const name = new URL(url, 'http://x').searchParams.get('name');
    return json({ name, ref: name, available: !taken.includes(name), reason: taken.includes(name) ? 'name_taken' : null,
      error: taken.includes(name) ? `p already has a collection named ${name}.` : null });
  };

  it('saves the exported files as a collection: copies, with where they come from', async () => {
    const check = body => body.collection ? { collection_check: { name: body.collection.name ?? null, ref: null, shared: false, error: null, reason: null } } : {};
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
      if (url.startsWith('/api/v1/collections/name-check')) return name_check(url);
      if (url.startsWith('/api/v1/collections')) return json({ collections: [], can_create: true, can_share: true });
      if (url.startsWith('/api/v1/exports/preview')) return json({ ...plan({ type: 'copy' }), ...check(JSON.parse(init.body)), copy_check: { user: 'alice', nb_checked: 2, unreadable: [], folder_error: null } });
      if (url.startsWith('/api/v1/exports')) return json({ ...plan({ type: 'copy' }), nb_files_exported: 4, export_id: 7, mapping: '0.export.csv', skipped: [], nb_skipped: 0,
        collection: { id: 3, public_id: 'c0ffee', name: 'sim/training', ref: 'sim/training', version: 1, size: 4, shared: false } });
      return json({});
    });
    open({ filter_batch_new: 'scenes' });
    const step = await screen.findByRole('region', { name: 'Save as a collection' });
    fireEvent.click(within(step).getByRole('switch', { name: 'Save the exported files as a collection' }));
    // links break when runs are cleaned up
    expect(within(step).getByText(/copied/)).toBeInTheDocument();
    // where they come from, prefilled
    expect(within(step).getByLabelText('Notes for version 1')).toHaveValue('Exported from p, commit abc, batch default, filter "scenes": debug/*/out.png.');
    // a name first
    expect(await screen.findByRole('button', { name: 'Export 4 files as a collection' })).toBeDisabled();
    await waitFor(() => expect(previews(fetch).at(-1)).toMatchObject({ type: 'copy', collection: {} }));
    const planned = previews(fetch).length;
    fireEvent.change(within(step).getByLabelText('Collection name'), { target: { value: ' sim / training ' } });
    fireEvent.change(within(step).getByLabelText(/^Description/), { target: { value: 'flat maps' } });
    fireEvent.change(within(step).getByLabelText('Notes for version 1'), { target: { value: 'from the simulator' } });
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url.includes('/api/v1/collections/name-check') && url.includes('name=sim+%2F+training'))).toBe(true));
    expect(await screen.findByText(/Then saved as the collection/)).toHaveTextContent('sim / training');
    // typing the name, the description or the notes doesn't plan the export again (past the preview's debounce)
    await act(() => new Promise(resolve => setTimeout(resolve, 600)));
    expect(previews(fetch)).toHaveLength(planned);
    await moreOptions();
    expect(screen.getByRole('radio', { name: 'Links' })).toBeDisabled();
    const button = await screen.findByRole('button', { name: 'Export 4 files as a collection' });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    const result = await screen.findByRole('region', { name: 'Last export' });
    const [, init] = fetch.mock.calls.find(([url]) => url.startsWith('/api/v1/exports?'));
    expect(JSON.parse(init.body).collection).toEqual({ name: 'sim / training', description: 'flat maps', notes: 'from the simulator', shared: false });
    expect(await within(result).findByRole('link', { name: 'sim / training' })).toHaveAttribute('href', '/p/collections/c0ffee');
    expect(result).toHaveTextContent('qaboard.collections.get("sim/training")');
    // the copies were forced: the next export starts with the user's own choice
    await waitFor(() => expect(usePrefsStore.getState().exportLast.p).toBeDefined());
    expect(usePrefsStore.getState().exportLast.p.type).toBeUndefined();
  });

  it("says why an export can't be saved as a collection, and that the files are there when saving failed", async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
      if (url.startsWith('/api/v1/collections/name-check')) return name_check(url, ['taken']);
      if (url.startsWith('/api/v1/collections')) return json({ collections: [], can_create: true, can_share: true });
      if (url.startsWith('/api/v1/exports/preview')) {
        const body = JSON.parse(init.body);
        return json({ ...plan({ type: 'copy' }), ...(body.collection ? { collection_check: { name: null, error: null, reason: null } } : {}) });
      }
      if (url.startsWith('/api/v1/exports')) return json({ ...plan({ type: 'copy' }), nb_files_exported: 4, mapping: '0.export.csv', skipped: [], nb_skipped: 0,
        collection: { error: 'The files are exported, but QA-Board could not save them as a collection: boom', reason: 'registration_failed' } });
      return json({});
    });
    open();
    const step = await screen.findByRole('region', { name: 'Save as a collection' });
    fireEvent.click(within(step).getByRole('switch', { name: 'Save the exported files as a collection' }));
    fireEvent.change(within(step).getByLabelText('Collection name'), { target: { value: 'taken' } });
    expect(await within(step).findByText('p already has a collection named taken.')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /as a collection/ })).toBeDisabled();
    fireEvent.change(within(step).getByLabelText('Collection name'), { target: { value: 'free' } });
    const button = await screen.findByRole('button', { name: 'Export 4 files as a collection' });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    const result = await screen.findByRole('region', { name: 'Last export' });
    expect(await within(result).findByText('Not saved as a collection')).toBeInTheDocument();
    expect(result).toHaveTextContent('4 files exported');
    expect(result).toHaveTextContent('could not save them as a collection: boom');
  });

  it('says files already in the folder keep an export from being a collection', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
      if (url.startsWith('/api/v1/collections/name-check')) return name_check(url);
      if (url.startsWith('/api/v1/collections')) return json({ collections: [], can_create: true, can_share: true });
      if (url.startsWith('/api/v1/exports/preview')) return json({ ...plan({ type: 'copy' }), ...(JSON.parse(init.body).collection ? { collection_check: { name: null, reason: 'files_exist',
        error: "2 of these files are already in the folder: a collection's files are never replaced, its versions keep pointing at them. Export into a new folder." } } : {}) });
      return json({});
    });
    open();
    const step = await screen.findByRole('region', { name: 'Save as a collection' });
    fireEvent.click(within(step).getByRole('switch', { name: 'Save the exported files as a collection' }));
    fireEvent.change(within(step).getByLabelText('Collection name'), { target: { value: 'free' } });
    expect(await screen.findByText(/2 of these files are already in the folder/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Export 4 files as a collection' })).toBeDisabled());
  });

  it('offers collections to the developers of the project only, who add inputs to it', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/collections')) return json({ collections: [], can_create: true, can_share: false });
      if (url.startsWith('/api/v1/exports/preview')) return json(plan());
      return json({});
    });
    open();
    const step = await screen.findByRole('region', { name: 'Save as a collection' });
    await waitFor(() => expect(within(step).getByRole('switch', { name: 'Save the exported files as a collection' })).toBeDisabled());
    expect(step).toHaveTextContent("adds them to p's inputs: only its developers can");
  });

  // a zip: the browser downloads it itself, from a form submitted into a hidden frame
  const zip_plan = (overrides = {}) => {
    const { folder: _folder, folder_exists: _exists, ours: _ours, existing_policy: _policy, nb_existing: _nb, existing: _existing, ...rest } = plan();
    return { ...rest, destination: 'zip', type: 'copy', limit: { bytes: 12 * 1024 ** 2, max: 2 * 1024 ** 3, error: null }, filename: 'p-abc-night.zip', ...overrides };
  };
  const zip_previews = fetch => fetch.mock.calls.filter(([url]) => url.startsWith('/api/v1/exports/zip/preview')).map(([, init]) => JSON.parse(init.body));
  const forms = () => {
    const submitted = [];
    vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(function () {
      submitted.push({ action: this.action, method: this.method, target: this.target, request: JSON.parse(this.elements.request.value) });
    });
    return submitted;
  };

  it('downloads a zip, next to the folders, where people open the server\'s folders', async () => {
    const fetch = server({ zip_preview: zip_plan() });
    const submitted = forms();
    // the server's admins offer zips too (storage.export_destinations)
    open(undefined, { siteConfig: { exports: { destinations: ['folder', 'zip'] } } });
    // folders by default
    const where = await screen.findByRole('radiogroup', { name: 'Where' });
    expect(within(where).getAllByRole('radio').map(r => r.closest('label').textContent)).toEqual(['A new folder', 'A folder I choose', 'A zip to download']);
    expect(within(where).getByRole('radio', { name: 'A new folder' })).toBeChecked();
    // each option says what it is in a line
    expect(within(where).getByRole('radio', { name: 'A new folder' })).toHaveAccessibleDescription(/^On the shared storage, ready at once/);
    expect(previews(fetch)[0]).toMatchObject({ type: 'link' });
    fireEvent.click(within(where).getByRole('radio', { name: 'A zip to download' }));
    expect(within(where).getByRole('radio', { name: 'A zip to download' })).toHaveAccessibleDescription(/^Your browser downloads it/);
    // what it weighs, the cap, its name; no links in a zip
    const preview = await screen.findByRole('region', { name: 'Preview' });
    await waitFor(() => expect(preview).toHaveTextContent('4 files from 4 runs in a zip of about 12 MB, p-abc-night.zip. QA-Board sends up to 2 GB per download.'));
    expect(zip_previews(fetch).at(-1)).not.toHaveProperty('type');
    expect(screen.getByText(/Your browser downloads it as/)).toHaveTextContent('Your browser downloads it as p-abc-night.zip');
    await moreOptions();
    expect(screen.queryByRole('radio', { name: 'Links' })).not.toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: 'Download 4 files as a zip' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    expect(result).toHaveTextContent('Download started: 4 files from 4 runs');
    expect(result).toHaveTextContent('Your browser saves p-abc-night.zip in its downloads.');
    expect(result).toHaveTextContent('If files fail, 0.export-errors.txt lists them.');
    // the request, in a form, into a hidden frame
    expect(submitted).toHaveLength(1);
    const [{ action, method, target, request }] = submitted;
    expect([new URL(action).pathname + new URL(action).search, method]).toEqual(['/api/v1/exports/zip?project=p', 'post']);
    expect(document.querySelector(`iframe[name="${target}"]`)).not.toBeNull();
    expect(request).toMatchObject({ folder: { name: '', id: zip_previews(fetch).at(-1).folder.id } });
    // again: the same request, the same zip
    fireEvent.click(within(result).getByRole('button', { name: 'Download it again' }));
    expect(submitted).toHaveLength(2);
    expect(submitted[1].request).toEqual(request);
    // the next export starts with a zip
    await waitFor(() => expect(usePrefsStore.getState().exportLast.p).toMatchObject({ folder_mode: 'zip' }));
    // the same settings keep the zip's name; others get a new one
    expect(new Set(zip_previews(fetch).map(b => b.folder.id))).toEqual(new Set([request.folder.id]));
    fireEvent.change(screen.getByRole('textbox', { name: /Name of the export/ }), { target: { value: 'night' } });
    await waitFor(() => expect(zip_previews(fetch).at(-1).folder).toMatchObject({ name: 'night' }));
    expect(zip_previews(fetch).at(-1).folder.id).not.toBe(request.folder.id);
  });

  it('says what the server refused in the frame', async () => {
    server({ zip_preview: zip_plan() });
    const submitted = forms();
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false } } });
    fireEvent.click(await screen.findByRole('button', { name: 'Download 4 files as a zip' }));
    const frame = document.querySelector(`iframe[name="${submitted[0].target}"]`);
    frame.contentDocument.body.textContent = JSON.stringify({ error: "Unknown runs: 7" });
    act(() => { frame.dispatchEvent(new Event('load')); });
    const result = await screen.findByRole('region', { name: 'Last export' });
    await waitFor(() => expect(result).toHaveTextContent('The export failedUnknown runs: 7'));
  });

  it("only downloads zips where people don't open the server's folders", async () => {
    const fetch = server({ zip_preview: zip_plan({ limit: { bytes: 3 * 1024 ** 3, max: 2 * 1024 ** 3, error: 'This zip would be 3 GB: QA-Board sends at most 2 GB per download.' } }) });
    // what /api/v1/config says
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false } } });
    expect(await screen.findByText(/This zip would be 3 GB/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download 4 files as a zip' })).toBeDisabled();
    // no folders, no links or copies, no paths
    expect(screen.queryByRole('radiogroup', { name: 'Where' })).not.toBeInTheDocument();
    await moreOptions();
    expect(screen.queryByRole('radio', { name: 'Links' })).not.toBeInTheDocument();
    expect(previews(fetch)).toEqual([]);
    expect(zip_previews(fetch).every(body => !('type' in body))).toBe(true);
    // even when the last export went to a folder
    usePrefsStore.setState({ exportLast: { p: { folder_mode: 'path', folder_path: '/algo/mine' } } });
    expect(screen.getByRole('button', { name: /as a zip/ })).toBeInTheDocument();
  });

  it("saves collections from folders only: not from zips", async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/collections/name-check')) return json({ name: 'night', available: true, error: null });
      if (url.startsWith('/api/v1/collections')) return json({ collections: [], can_create: true, can_share: true });
      if (url.startsWith('/api/v1/exports/zip/preview')) return json(zip_plan());
      if (url.startsWith('/api/v1/exports/preview')) return json(plan({ type: 'copy' }));
      return json({});
    });
    const submitted = forms();
    open(undefined, { siteConfig: { exports: { destinations: ['folder', 'zip'] } } });
    const step = await screen.findByRole('region', { name: 'Save as a collection' });
    fireEvent.click(within(step).getByRole('switch', { name: 'Save the exported files as a collection' }));
    await waitFor(() => expect(previews(fetch).at(-1)).toMatchObject({ collection: {} }));
    // a zip isn't in the server's folders: no collection, nothing about one in its request
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Where' })).getByRole('radio', { name: 'A zip to download' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Save as a collection' })).not.toBeInTheDocument());
    fireEvent.click(await screen.findByRole('button', { name: 'Download 4 files as a zip' }));
    expect(zip_previews(fetch).every(body => !('collection' in body))).toBe(true);
    expect(submitted[0].request).not.toHaveProperty('collection');
  });

  // big zips: the server writes them, the dialog follows them, then offers them to download
  it('prepares big zips on the server, and emails a link', async () => {
    const asked = { id: 9, public_id: 'abcdefghijklmnop', destination: 'archive', state: 'queued', filename: 'p-abc-night.zip', progress: { files: 4, done: 0, failed: 0 } };
    let polls = 0;
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/exports/zip/preview'))
        return json(zip_plan({ delivery: 'archive', limit: { bytes: 300 * 1024 ** 2, max: 2 * 1024 ** 3, error: null }, archive: { from: 200 * 1024 ** 2, days: 7, available: true }, email: 'alice@example.com' }));
      if (url.startsWith('/api/v1/exports/archive')) return json({ ...asked, preview: {} }, 201);
      if (url.startsWith('/api/v1/exports/abcdefghijklmnop')) {
        polls += 1;
        return json(polls < 2 ? { ...asked, state: 'running', progress: { files: 4, done: 2, failed: 0 } }
          : { ...asked, state: 'done', files: 8, bytes: 300 * 1024 ** 2, expires_at: '2027-04-20T10:00:00Z', download_url: '/api/v1/exports/abcdefghijklmnop/download' });
      }
      return json({});
    });
    const submitted = forms();
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false } } });
    const preview = await screen.findByRole('region', { name: 'Preview' });
    await waitFor(() => expect(preview).toHaveTextContent("It's big: QA-Board prepares it, then emails you a download link. It keeps it 7 days."));
    fireEvent.click(await screen.findByRole('button', { name: 'Prepare the zip and email me a link' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    await waitFor(() => expect(result).toHaveTextContent("We'll email you a download link at alice@example.com when it's ready."));
    // no download in a frame: the server writes it
    expect(submitted).toEqual([]);
    const [, init] = fetch.mock.calls.find(([url]) => url.startsWith('/api/v1/exports/archive'));
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toMatchObject({ project: 'p', folder: { name: '' } });
    // it follows the export until it's ready
    await waitFor(() => expect(result).toHaveTextContent('Ready: 8 files in p-abc-night.zip (300 MB)'), { timeout: 8000 });
    expect(within(result).getByRole('button', { name: 'Download' })).toHaveAttribute('href', '/api/v1/exports/abcdefghijklmnop/download');
    expect(result).toHaveTextContent('QA-Board keeps it until April 20.');
  }, 15_000);

  // exports to a folder of a team machine: its agent (`qa agent run --export-to`) writes them
  it("exports to a folder on a team machine, and follows it", async () => {
    const location = 'results/alice/p/2026-11-05-night-abcd1234 on lab';
    const agent = { name: 'lab', root: 'results', folder: 'alice/p/2026-11-05-night-abcd1234' };
    const asked = { id: 9, public_id: 'abcdefghijklmnop', destination: 'agent', state: 'queued', where: location, agent, progress: { files: 4, done: 0, failed: 0 } };
    const agents = [{ name: 'gpu', online: true, export_roots: [] }, { name: 'old', online: false, export_roots: ['archive'] }, { name: 'lab', online: true, export_roots: ['results'] }];
    let polls = 0;
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
      if (url.startsWith('/api/v1/agents')) return json({ enabled: true, agents });
      if (url.startsWith('/api/v1/exports/agent/preview')) {
        // like the server: the agent the request names, and whether it can take it
        const { name, root } = JSON.parse(init.body).agent;
        const online = agents.find(a => a.name === name).online;
        return json(zip_plan({ destination: 'agent', delivery: 'agent', agent: { ...agent, name, root, online, busy: false, state: online ? 'ready' : 'offline' },
          where: name === 'lab' ? location : `${root}/${agent.folder} on ${name}`,
          refusal: online ? null : { message: `${name} isn't running, so it can't take exports. Ask whoever runs it to start it again, or export elsewhere.`, reason: 'no_export_agent' } }));
      }
      if (url.startsWith('/api/v1/exports/agent')) return json({ ...asked, preview: {} }, 201);
      if (url.startsWith('/api/v1/exports/zip/preview')) return json(zip_plan());
      if (url.startsWith('/api/v1/exports/abcdefghijklmnop')) {
        polls += 1;
        return json(polls < 2 ? { ...asked, state: 'running', progress: { files: 4, done: 2, failed: 0 } }
          : { ...asked, state: 'done', files: 8, agent_path: '/data/results/alice/p/2026-11-05-night-abcd1234' });
      }
      return json({});
    });
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false }, exports: { destinations: ['zip', 'bucket', 'agent'] } } });
    fireEvent.click(await screen.findByRole('radio', { name: 'A team machine' }));
    // the agents with export folders, those that run first
    const machine = await screen.findByLabelText('Folder');
    expect([...machine.options].map(o => o.textContent)).toEqual(['results on lab', 'archive on old (not running)']);
    expect(screen.getByText('lab copies the files into a new folder inside results.')).toBeInTheDocument();
    const preview = await screen.findByRole('region', { name: 'Preview' });
    await waitFor(() => expect(preview).toHaveTextContent('4 files from 4 runs, copied by lab into a new folder in results: alice/p/2026-11-05-night-abcd1234.'));
    const [, previewed] = fetch.mock.calls.find(([url]) => url.startsWith('/api/v1/exports/agent/preview'));
    expect(JSON.parse(previewed.body)).toMatchObject({ agent: { name: 'lab', root: 'results' } });
    expect(JSON.parse(previewed.body)).not.toHaveProperty('type');

    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files to lab' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    await waitFor(() => expect(result).toHaveTextContent('Exporting to results on lab'));
    const [, init] = fetch.mock.calls.find(([url, init]) => url.startsWith('/api/v1/exports/agent?') && init.method === 'POST');
    expect(JSON.parse(init.body)).toMatchObject({ project: 'p', agent: { name: 'lab', root: 'results' } });
    await waitFor(() => expect(result).toHaveTextContent('Done: 8 files on lab'), { timeout: 8000 });
    expect(result).toHaveTextContent('In /data/results/alice/p/2026-11-05-night-abcd1234 on lab.');
    expect(within(result).queryByRole('button', { name: 'Download' })).not.toBeInTheDocument();
    await waitFor(() => expect(usePrefsStore.getState().exportLast.p).toMatchObject({ folder_mode: 'agent', agent_target: 'lab/results' }));

    // an agent that doesn't run takes nothing
    fireEvent.change(machine, { target: { value: 'old/archive' } });
    expect(await screen.findByText("old isn't running")).toBeInTheDocument();
    expect(screen.getByText(/Ask whoever runs it to start it again/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: "See the project's agents" })).toHaveAttribute('href', '/p/access');
    expect(screen.getByRole('button', { name: /^Export 4 files/ })).toBeDisabled();
  }, 15_000);

  it("says where to find the export when the server can't email, and exports again once it failed", async () => {
    let asked = 0;
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/exports/zip/preview'))
        return json(zip_plan({ delivery: 'archive', archive: { from: 0, days: 7, available: true }, email: null }));
      if (url.startsWith('/api/v1/exports/archive')) {
        asked += 1;
        return json({ id: 8 + asked, destination: 'archive', state: 'queued', filename: 'p-abc-night.zip' }, 201);
      }
      if (url.startsWith('/api/v1/exports/9')) return json({ id: 9, destination: 'archive', state: 'failed', message: 'The disk is full.' });
      // deleted meanwhile
      if (url.startsWith('/api/v1/exports/10')) return json({ error: 'This export was deleted on April 3. Export again from its commit\'s page.', reason: 'export_gone' }, 410);
      return json({});
    });
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false } } });
    fireEvent.click(await screen.findByRole('button', { name: 'Prepare the zip' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    expect(result).toHaveTextContent("Keep QA-Board open to be told when it's ready, or find it later in Storage usage → Exports.");
    await waitFor(() => expect(result).toHaveTextContent('The export failedThe disk is full.'), { timeout: 8000 });
    // the same request again
    fireEvent.click(within(result).getByRole('button', { name: 'Export again' }));
    await waitFor(() => expect(fetch.mock.calls.filter(([url, init]) => url.startsWith('/api/v1/exports/archive') && init.method === 'POST')).toHaveLength(2));
    const [first, second] = fetch.mock.calls.filter(([url, init]) => url.startsWith('/api/v1/exports/archive') && init.method === 'POST');
    expect(JSON.parse(second[1].body)).toEqual(JSON.parse(first[1].body));
    // and says when it's gone
    await waitFor(() => expect(result).toHaveTextContent("This export isn't here anymoreThis export was deleted on April 3."), { timeout: 8000 });
  }, 15_000);

  // the project's bucket for exports (api/export_bucket.py): the server writes the files there, people get them with their tools
  it("exports to the project's bucket when its owners connected one for exports", async () => {
    const url = 's3://team/qaboard/exports/alice/2027-04-01-night-abcd1234/';
    const asked = { id: 9, public_id: 'abcdefghijklmnop', destination: 'bucket', state: 'queued', path: url, progress: { files: 4, done: 0, failed: 0 } };
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(request_url => {
      if (request_url.startsWith('/api/v1/project/storage/destination')) return json({ bucket: null, artifacts: null, exports: { url: 's3://team/qaboard/' } });
      if (request_url.startsWith('/api/v1/exports/zip/preview')) return json(zip_plan());
      if (request_url.startsWith('/api/v1/exports/bucket/preview'))
        return json(zip_plan({ destination: 'bucket', filename: undefined, delivery: 'bucket', where: 's3://team/qaboard/exports/alice/p/', email: 'alice@example.com' }));
      if (request_url.startsWith('/api/v1/exports/bucket')) return json({ ...asked, preview: {} }, 201);
      if (request_url.startsWith('/api/v1/exports/abcdefghijklmnop'))
        return json({ ...asked, state: 'done', files: 10, bytes: 12 * 1024 ** 2, bucket_url: url, sync_command: `aws s3 sync ${url} 2027-04-01-night-abcd1234`, console_url: 'https://s3.console.aws.amazon.com/s3/buckets/team' });
      return json({});
    });
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false }, exports: { destinations: ['zip', 'bucket', 'agent'] } } });
    // a zip, or the bucket
    fireEvent.click(await screen.findByRole('radio', { name: "The project's bucket" }));
    expect(screen.getByRole('radio', { name: 'A zip to download' })).toBeInTheDocument();
    expect(screen.queryByRole('radio', { name: 'A new folder' })).not.toBeInTheDocument();
    const preview = await screen.findByRole('region', { name: 'Preview' });
    await waitFor(() => expect(preview).toHaveTextContent('4 files from 4 runs into a new folder of s3://team/qaboard/exports/alice/p/'));
    expect(preview).toHaveTextContent('QA-Board writes them in the background, then emails you');
    expect(preview).toHaveTextContent("You need read access to this bucket to download them: ask the project's owners if you don't have it.");
    fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files to the bucket' }));
    const result = await screen.findByRole('region', { name: 'Last export' });
    const [, init] = fetch.mock.calls.find(([request_url]) => request_url === '/api/v1/exports/bucket?project=p' || request_url.startsWith('/api/v1/exports/bucket?'));
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).not.toHaveProperty('type');
    await waitFor(() => expect(result).toHaveTextContent("In the project's bucket: 10 files (12 MB)"), { timeout: 8000 });
    expect(result).toHaveTextContent(`aws s3 sync ${url} 2027-04-01-night-abcd1234`);
    expect(within(result).getByRole('button', { name: 'Open in the AWS console' })).toHaveAttribute('href', 'https://s3.console.aws.amazon.com/s3/buckets/team');
  }, 15_000);

  it("offers the destinations without a size limit when a zip is too big", async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/project/storage/destination')) return json({ bucket: null, artifacts: null, exports: { url: 's3://team/qaboard/' } });
      if (url.startsWith('/api/v1/exports/bucket/preview'))
        return json(zip_plan({ destination: 'bucket', filename: undefined, delivery: 'bucket', where: 's3://team/qaboard/exports/alice/p/' }));
      if (url.startsWith('/api/v1/exports/zip/preview'))
        return json(zip_plan({ limit: { bytes: 3 * 1024 ** 3, max: 2 * 1024 ** 3, error: 'This zip would be 3 GB: QA-Board makes zips of 2 GB at most.' } }));
      return json({});
    });
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false }, exports: { destinations: ['zip', 'bucket', 'agent'] } } });
    expect(await screen.findByText(/This zip would be 3 GB/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: "Export to the project's bucket" }));
    expect(screen.getByRole('radio', { name: "The project's bucket" })).toBeChecked();
    expect(await screen.findByRole('button', { name: 'Export 4 files to the bucket' })).toBeEnabled();
  }, 15_000);

  it("offers every destination under Where: a zip, the project's bucket and a team machine", async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/project/storage/destination')) return json({ bucket: null, artifacts: null, exports: { url: 's3://team/qaboard/' } });
      if (url.startsWith('/api/v1/agents')) return json({ enabled: true, agents: [{ name: 'lab', online: true, export_roots: ['results'] }] });
      if (url.startsWith('/api/v1/exports/agent/preview'))
        return json(zip_plan({ destination: 'agent', delivery: 'agent', agent: { name: 'lab', root: 'results', folder: 'alice/p/x', online: true, busy: false, state: 'ready' }, where: 'results/alice/p/x on lab', refusal: null }));
      if (url.startsWith('/api/v1/exports/bucket/preview'))
        return json(zip_plan({ destination: 'bucket', filename: undefined, delivery: 'bucket', where: 's3://team/qaboard/exports/alice/p/' }));
      if (url.startsWith('/api/v1/exports/zip/preview')) return json(zip_plan());
      return json({});
    });
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false }, exports: { destinations: ['zip', 'bucket', 'agent'] } } });
    await screen.findByRole('radio', { name: 'A team machine' });
    const where = screen.getByRole('radiogroup', { name: 'Where' });
    expect(within(where).getAllByRole('radio').map(r => r.closest('label').textContent)).toEqual(['A zip to download', "The project's bucket", 'A team machine']);
    expect(within(where).getByRole('radio', { name: "The project's bucket" })).toHaveAccessibleDescription("QA-Board writes the files in s3://team/qaboard/, with no size limit. You download them with your own access to the bucket.");
    expect(within(where).getByRole('radio', { name: 'A team machine' })).toHaveAccessibleDescription('lab copies the files into a new folder there, with no size limit.');
    fireEvent.click(screen.getByRole('radio', { name: "The project's bucket" }));
    expect(await screen.findByRole('button', { name: 'Export 4 files to the bucket' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: 'A team machine' }));
    expect(await screen.findByRole('button', { name: 'Export 4 files to lab' })).toBeInTheDocument();
  }, 15_000);

  // what servers offer by default (/api/v1/config's exports.destinations): folders where people open the server's folders
  it("offers only folders where people open the server's folders: a new folder by default, or one they choose", async () => {
    const fetch = server();
    open();
    // no list of one destination: the choice between a new folder and one people choose
    const where = await screen.findByRole('radiogroup', { name: 'Where' });
    expect(within(where).getAllByRole('radio').map(r => r.textContent)).toEqual(['A new folder', 'A folder I choose']);
    expect(within(where).getByRole('radio', { name: 'A new folder' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByText('On the shared storage, ready at once.')).toBeInTheDocument();
    expect(screen.queryByRole('radio', { name: 'A zip to download' })).not.toBeInTheDocument();
    // with names Windows opens
    await waitFor(() => expect(previews(fetch)[0]).toMatchObject({ windows: true, type: 'link', folder: { name: '' } }));
    // nothing asked about destinations the server doesn't offer
    expect(fetch.mock.calls.filter(([url]) => /^\/api\/v1\/(exports\/zip|agents|project\/storage)/.test(url))).toEqual([]);
    fireEvent.click(within(where).getByRole('radio', { name: 'A folder I choose' }));
    expect(screen.getByText(/A folder of yours on the shared storage, its Linux or Windows path/)).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Folder' })).toBeInTheDocument();
  });

  it("offers nothing to choose for zips where people don't open the server's folders, and says when nothing is offered", async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/project/storage/destination')
      ? json({ bucket: null, artifacts: null, exports: null }) : json({}));
    // the server's admins offer only the projects' buckets, and this project has none
    open(undefined, { siteConfig: { storage: { shared_folders: false, shared_paths: false }, exports: { destinations: ['bucket'] } } });
    expect(await screen.findByText('Nowhere to export')).toBeInTheDocument();
    expect(screen.getByText(/This QA-Board server exports to projects' buckets, and this project has none/)).toBeInTheDocument();
    expect(screen.queryByRole('radiogroup', { name: 'Where' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download a zip' })).toBeDisabled();
  });

  it("takes a folder's Windows path, as Explorer copies it, and says which shares the server knows", async () => {
    setPathMappings([['\\\\netapp\\algo', '/algo']]);
    try {
      const fetch = server({ preview: plan({ folder: '/algo/mine', folder_exists: true }) });
      open(undefined, { siteConfig: { path_mappings: [['\\\\netapp\\algo', '/algo']] } });
      fireEvent.click(await screen.findByRole('radio', { name: 'A folder I choose' }));
      const folder = screen.getByRole('textbox', { name: 'Folder' });
      expect(folder).toHaveAttribute('placeholder', '/linux/path or \\\\netapp\\algo\\folder');
      // in quotes, the share in another case
      fireEvent.change(folder, { target: { value: ' "\\\\NetApp\\Algo\\mine" ' } });
      expect(await screen.findByText(/On the server:/)).toHaveTextContent("On the server: /algo/mine. QA-Board adds files there, it doesn't replace what's there.");
      await waitFor(() => expect(previews(fetch).at(-1).folder).toMatchObject({ path: '\\\\NetApp\\Algo\\mine' }));
      // a share the server doesn't map: said here, not previewed
      const asked = previews(fetch).length;
      fireEvent.change(folder, { target: { value: '\\\\other\\share\\x' } });
      expect(await screen.findByText(/QA-Board doesn't know this share/)).toHaveTextContent("QA-Board doesn't know this share. The shares it knows: \\\\netapp\\algo. Or give the folder's Linux path.");
      expect(screen.getByRole('button', { name: 'Export' })).toBeDisabled();
      // and Linux paths
      fireEvent.change(folder, { target: { value: '/algo/mine' } });
      await waitFor(() => expect(previews(fetch).at(-1).folder).toMatchObject({ path: '/algo/mine' }));
      expect(previews(fetch).slice(asked).every(body => body.folder.path === '/algo/mine')).toBe(true);
    } finally {
      setPathMappings([]);
    }
  });

  it.each([
    ['Win32', ['Windows', 'Linux']],
    ['MacIntel', ['Linux', 'Windows']],
  ])("shows the export's folder with the path of the person's computer first, each to copy (%s)", async (platform, order) => {
    setPathMappings([['\\\\netapp\\algo', '/algo']]);
    vi.spyOn(window.navigator, 'platform', 'get').mockReturnValue(platform);
    const paths = { Windows: '\\\\netapp\\algo\\exports\\x', Linux: '/algo/exports/x' };
    try {
      const done = plan({ folder: '/algo/exports/x' });
      server({ preview: done, exported: { ...done, nb_files_exported: 4, export_id: 7, mapping: '0.export.csv', skipped: [], nb_skipped: 0 } });
      open(undefined, { siteConfig: { path_mappings: [['\\\\netapp\\algo', '/algo']] } });
      fireEvent.click(await screen.findByRole('button', { name: 'Export 4 files' }));
      const result = await screen.findByRole('region', { name: 'Last export' });
      await waitFor(() => expect(result).toHaveTextContent(order.map(os => `${os}${paths[os]}`).join('')));
      // the first is copied at once
      expect(copy).toHaveBeenLastCalledWith(paths[order[0]], { format: 'text/plain' });
      fireEvent.click(within(result).getByRole('button', { name: `Copy the ${order[1]} path` }));
      await waitFor(() => expect(copy).toHaveBeenLastCalledWith(paths[order[1]], { format: 'text/plain' }));
    } finally {
      setPathMappings([]);
    }
  });
});
