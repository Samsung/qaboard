/**
 * The URLs of runs' files: names can have %, # and ?, which mean something else in a URL.
 * Run with: cd webapp && npx vitest run src/__tests__/fileUrls.test.jsx
 */
import { describe, expect, it, vi, afterEach } from 'vitest';
import { waitFor } from '@testing-library/react';

import { renderWithProviders } from '../test-utils';
import { OutputViewer } from '../viewers/OutputViewer';
import { file_url, run_file_url } from '../utils/paths';

// They don't run in jsdom
vi.mock('../components/Plot', () => ({ default: () => null, usePreloadPlotly: () => {} }));
vi.mock('../components/MonacoEditor', () => ({ default: () => null, MonacoDiffEditor: () => null, preloadMonaco: () => {} }));

afterEach(() => vi.unstubAllGlobals());

// each viewer, by the name of its file: what it asks for
const names = [
  'results.txt', 'report.html', 'table.csv', 'plot.plotly.json', 'junit.xml', 'events.jsonl', 'series.json', 'profile.folded', 'benchmarks.json',
  'cloud.ply', 'volume.nii', 'field.npy', 'trajectory.tum', 'filter.s2p', 'image.raw', 'image.tif', 'media.jsonl', 'talk.vtt',
];
const types = {
  'chat.json': 'transcript', 'results.xml': 'junit/xml', 'path.txt': '6dof/txt', 'stacks.txt': 'flame/folded', 'curves.json': 'series', 'log.json': 'events',
  'bench.json': 'benchmarks', 'data.txt': 'csv', 'media.json': 'media', 'words.txt': 'text',
};

it('encodes the name, not its folder: the server did', () => {
  expect(file_url('/s/runs/a%20b', 'checkpoints/epoch=3 #1.pt')).toBe('/s/runs/a%20b/checkpoints/epoch%3D3%20%231.pt');
  expect(run_file_url({ output_dir_url: '/s/runs/1' }, 'a%20b?.csv')).toBe('/s/runs/1/a%2520b%3F.csv');
  expect(run_file_url(undefined, 'a.csv')).toBeUndefined();
  expect(run_file_url({ output_dir_url: '/s/runs/1' }, undefined)).toBeUndefined();
});

// `${output.output_dir_url}/${path}`. A name written there, `${output.output_dir_url}/log.txt`, is fine
const by_hand = code => code.match(/_dir_url\}\/[^`]*\$\{[^`]*`/g) ?? [];
const sources = import.meta.glob(['../**/*.{js,jsx,ts,tsx}', '!../**/__tests__/**', '!../**/playground.jsx'], { query: '?raw', import: 'default', eager: true });

it('no URL of a file is written by hand: file_url and run_file_url (utils/paths.js) do it', () => {
  expect(by_hand('`${output?.output_dir_url}/${path}` `${batch_dir_url}/dask/${id}/x` `${output_dir_url}/log.txt` `${a}`')).toHaveLength(2);
  expect(Object.keys(sources).length).toBeGreaterThan(300);
  expect(Object.entries(sources).flatMap(([file, code]) => by_hand(code).map(url => `${file}: ${url}`))).toEqual([]);
});

describe("a name with %, # and ?", () => {
  it.each([...names.map(name => [name]), ...Object.entries(types)])('%s %s', async (name, type) => {
    const fetched = [];
    vi.stubGlobal('fetch', vi.fn(async url => {
      fetched.push(String(url));
      return new Response('', { status: 404 });
    }));
    const path = `50% #1?/${name}`;
    const listed = { [path]: { st_size: 10 } };
    const run = (id, output_dir_url) => ({ id, output_dir_url, metrics: {}, test_input_path: 'a' });
    renderWithProviders(<OutputViewer
      type={type} path={path} output_new={run(1, '/s/runs/a%20b')} output_ref={run(2, '/s/runs/ref')}
      manifests={{ new: listed, reference: { [path]: { st_size: 11 } } }}
    />);
    // the folder's URL comes encoded from the server: not twice
    // (the first to show a viewer waits for its code: with the image viewer's, it took more than waitFor's 5 s on a busy CI machine)
    await waitFor(() => expect(fetched).toContain(`/s/runs/a%20b/50%25%20%231%3F/${name}`), { timeout: 15_000 });
    expect(fetched.filter(url => url.startsWith('/s/') && !url.includes('/50%25%20%231%3F/'))).toEqual([]);
  });
});
