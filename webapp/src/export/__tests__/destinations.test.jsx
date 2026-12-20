/**
 * Where exports go (destinations.jsx), what their records say, and the toast that says when an export ends.
 * Run with: cd webapp && npm test -- export/
 */
import { screen, waitFor } from '@testing-library/react';

import { WHERE, where_of, state_label, kind_of, agent_waits, refusal_title } from '../destinations';
import { ExportCallout } from '../ExportLater';
import { ExportWatcher, watchExport, useWatched } from '../watched';
import { toaster } from '../../toaster';
import { renderWithProviders } from '../../test-utils';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));

describe('Where exports go', () => {
  afterEach(() => vi.restoreAllMocks());

  it('offers what the server offers: folders where people open its storage, zips elsewhere, buckets and team machines when admins turn them on', () => {
    const offered = ctx => WHERE.filter(w => w.available(ctx)).map(w => w.value);
    const lab = [{ name: 'lab', root: 'results' }];
    // by default (exports.destinations)
    expect(offered({ shared: true, destinations: ['folder'], exports_bucket: 's3://team/', targets: lab })).toEqual(['new', 'path']);
    expect(offered({ shared: false, destinations: ['zip'], exports_bucket: 's3://team/', targets: lab })).toEqual(['zip']);
    // what admins chose: the bucket and team machines when the project has them
    const all = ['folder', 'zip', 'bucket', 'agent'];
    expect(offered({ shared: true, destinations: all, exports_bucket: null, targets: [] })).toEqual(['new', 'path', 'zip']);
    expect(offered({ shared: false, destinations: all, exports_bucket: 's3://team/', targets: lab })).toEqual(['zip', 'bucket', 'agent']);
    // what admins call them
    expect(WHERE.map(w => w.offer)).toEqual(['folder', 'folder', 'zip', 'bucket', 'agent']);
  });

  it('says how a zip is made: downloaded at once, or prepared, and keeps its button while the preview reloads', () => {
    const zip = where_of('zip');
    const small = { nb_files: 4, delivery: 'download' };
    const big = { nb_files: 4, delivery: 'archive', archive: { from: 200 * 1024 ** 2, days: 7, available: true }, email: 'alice@example.com' };
    expect([zip.flow(small), zip.endpoint(small)]).toEqual(['download', '/api/v1/exports/zip']);
    expect([zip.flow(big), zip.endpoint(big)]).toEqual(['later', '/api/v1/exports/archive']);
    expect(zip.button({ p: small, current: true })).toBe('Download 4 files as a zip');
    expect(zip.button({ p: small, current: false })).toBe('Download a zip');
    expect(zip.button({ p: big, current: false, email: 'alice@example.com' })).toBe('Prepare the zip and email me a link');
    expect(zip.button({ p: { ...big, email: null }, current: true, email: null })).toBe('Prepare the zip');
    expect(zip.help({ p: big })).toBe('Your browser downloads it. Over 200 MB, QA-Board prepares the zip first, then emails you a download link.');
    expect(zip.help({ p: { ...big, archive: { available: false } } })).toBe('Your browser downloads it.');
  });

  it('names exports on team machines after the machine, and says why they wait', () => {
    const item = { destination: 'agent', where: 'results/alice/p/x on lab', agent: { name: 'lab', root: 'results', folder: 'alice/p/x', state: 'busy' }, files: 3 };
    expect(state_label({ ...item, state: 'queued' })).toBe('Waiting for lab');
    expect(state_label({ ...item, state: 'running' })).toBe('lab is writing');
    expect(state_label({ ...item, state: 'failed' })).toBe('Failed');
    expect(kind_of(item).waiting(item)).toBe('lab is running batches: it takes the export when one ends.');
    expect(agent_waits({ name: 'lab', state: 'offline' })).toBe("lab isn't running. If it doesn't start within 15 minutes, the export fails.");
    expect(kind_of({ ...item, agent: { ...item.agent, state: 'ready' } }).waiting({ ...item, agent: { ...item.agent, state: 'ready' } })).toBe('lab takes it in a few seconds.');
    expect(kind_of(item).done_title(item)).toBe('Done: 3 files on lab');
    expect(kind_of(item).ready(item)).toBe('is on lab: 3 files');
    expect(refusal_title({ agent: { name: 'lab', state: 'offline' } })).toBe("lab isn't running");
    expect(refusal_title({})).toBe("Can't export there now");
    expect(state_label({ destination: 'archive', state: 'running' })).toBe('Preparing');
  });

  // a destination of a newer server: what its record says of itself
  it('shows exports to destinations it doesn\'t know with their label and where they are', () => {
    renderWithProviders(<ExportCallout item={{ destination: 'drive', destination_label: 'Your drive', where: 'drive://alice/x', state: 'done', files: 2 }}/>);
    expect(screen.getByText('Your drive: 2 files')).toBeInTheDocument();
    expect(screen.getByText('drive://alice/x')).toBeInTheDocument();
  });

  it('says when an export asked for in this tab is ready, then forgets it', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/exports/abc')
      ? json({ id: 9, public_id: 'abc', destination: 'archive', state: 'done', name: 'night', filename: 'p-abc-night.zip', files: 8, download_url: '/api/v1/exports/abc/download' })
      : json({}));
    const show = vi.spyOn(toaster, 'show').mockResolvedValue('key');
    renderWithProviders(<ExportWatcher/>);
    watchExport('abc');
    await waitFor(() => expect(show).toHaveBeenCalled());
    const [props, key] = show.mock.calls[0];
    expect(props.message).toBe('Your export "night" is ready to download: p-abc-night.zip');
    expect(props.action).toMatchObject({ text: 'Download', href: '/api/v1/exports/abc/download' });
    expect(key).toBe('export-abc');
    await waitFor(() => expect(useWatched.getState().ids).toEqual([]));
  });

  it('says when it failed, with a link to why', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ id: 9, public_id: 'abd', destination: 'bucket', state: 'failed', message: 'The bucket refused.' }));
    const show = vi.spyOn(toaster, 'show').mockResolvedValue('key');
    renderWithProviders(<ExportWatcher/>);
    watchExport('abd');
    await waitFor(() => expect(show).toHaveBeenCalled());
    expect(show.mock.calls[0][0]).toMatchObject({ message: 'Your export failed: The bucket refused.', action: { text: 'See why' } });
  });
});
