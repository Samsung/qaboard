// Runs' binary files in their card: which files open in the viewer, what's downloaded, links
import fs from 'node:fs';
import path from 'node:path';
import { fireEvent, screen, waitFor } from '@testing-library/react';

import { renderWithProviders } from '../../test-utils';
import { OutputViewer } from '../OutputViewer';
import { is_binary, is_surely_text } from '../fileTypes';

vi.mock('../../image-viewer', () => ({ ImageViewer: props => <div data-testid="image">{props.image.tiles.width}x{props.image.tiles.height}</div> }));
vi.mock('../textViewer', () => ({ default: ({ path }) => <pre>the text of {path}</pre> }));

const read = name => new Uint8Array(fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures/binary', name)));
const LARGE = 200_000_000;
const files = {
  '/new/frame.bin': read('sensor.u12.bin'), '/ref/frame.bin': read('sensor.u12.bin').with(1000, 1), '/new/result.dat': new TextEncoder().encode('1.5 2.5\n3.5 4.5\n'),
  '/new/README.weird': new TextEncoder().encode('hello there'), '/new/empty.bin': new Uint8Array(0),
};
let ranges = true, sent = 0;
// like nginx, or like a server that doesn't know ranges
const answer = (url, { headers } = {}) => {
  const range = /bytes=(\d+)-(\d+)/.exec(new Headers(headers).get('Range') ?? '');
  if (url === '/new/large.bin') {
    const from = range ? Number(range[1]) : 0, to = range ? Number(range[2]) + 1 : LARGE;
    if (range && ranges) {
      sent += to - from;
      return new Response(new Uint8Array(to - from).fill(7), { status: 206, headers: { 'Content-Range': `bytes ${from}-${to - 1}/${LARGE}` } });
    }
    let left = LARGE / 1_000_000;
    return new Response(new ReadableStream({ pull(controller) { if (!left--) return controller.close(); sent += 1_000_000; controller.enqueue(new Uint8Array(1_000_000)); } }), { headers: { 'Content-Length': String(LARGE) } });
  }
  const content = files[url];
  if (!content) return new Response('', { status: 404, statusText: 'NOT FOUND' });
  if (!range || !ranges) return new Response(content);
  if (!content.length) return new Response('', { status: 416 });
  return new Response(content.slice(Number(range[1]), Number(range[2]) + 1), { status: 206, headers: { 'Content-Range': `bytes ${range[1]}-${Math.min(content.length, Number(range[2]) + 1) - 1}/${content.length}` } });
};
beforeAll(() => Promise.all([import('../binary-viewer'), import('../textViewer')]), 60_000);
beforeEach(() => { ranges = true; sent = 0; vi.stubGlobal('fetch', vi.fn(async (url, options) => answer(String(url), options))); });
afterEach(() => vi.unstubAllGlobals());
const show = (file, props) => renderWithProviders(<OutputViewer path={file} output_new={{ id: 1, output_dir_url: '/new' }} {...props}/>);
const output_ref = { id: 2, output_dir_url: '/ref' };

it('opens matrices next to the reference\'s, and links to how people read them', async () => {
  const onControlsChange = vi.fn();
  show('frame.bin', { output_ref, onControlsChange });
  expect(await screen.findByTestId('image')).toHaveTextContent('160x120');
  expect(screen.getByText(/^1 value changed/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Numbers' }));
  await waitFor(() => expect(onControlsChange).toHaveBeenCalledWith({ binary: { path: 'frame.bin', lens: 'numbers' } }));
});

it('opens as the link, or qaboard.yaml, says', async () => {
  show('frame.bin', { type: 'binary', layout: 'uint16 80x240', binary: { path: 'other.bin', layout: 'uint8 4x4' }, onControlsChange: () => {} });
  expect(await screen.findByTestId('image')).toHaveTextContent('80x240');
});

it('downloads little of large files', async () => {
  show('large.bin');
  expect(await screen.findByRole('button', { name: /Read the whole file \(200 MB\)/ })).toBeInTheDocument();
  expect(sent).toBeLessThan(3_000_000);
});

it("asks before a server that can't send parts sends a large file", async () => {
  ranges = false;
  show('large.bin');
  expect(await screen.findByText(/can only send this file whole: 200 MB/)).toBeInTheDocument();
  expect(sent).toBeLessThan(12_000_000);
});

it.each(['result.dat', 'README.weird'])('shows %s, which is text, as text', async file => {
  show(file);
  expect(await screen.findByText(`the text of ${file}`)).toBeInTheDocument();
  expect(screen.queryByRole('tablist', { name: 'Lenses' })).toBeNull();
});

it('shows empty files, and says why it can\'t read others', async () => {
  show('empty.bin');
  expect(await screen.findByText('Nothing: the file is empty')).toBeInTheDocument();
  show('nope.bin');
  expect(await screen.findByText(/NOT FOUND/)).toBeInTheDocument();
});

it('knows binary files and texts by their names', () => {
  for (const name of ['a.bin', 'out/A.BIN', 'fw.elf', 'libx.so.1.2', 'model.safetensors', 'frame.nv12', 'dump.f32']) expect([name, is_binary(name), is_surely_text(name)]).toEqual([name, true, false]);
  for (const name of ['a.txt', 'metrics.json', 'log.out', 'main.cpp', 'fw.hex']) expect([name, is_binary(name), is_surely_text(name)]).toEqual([name, false, true]);
  for (const name of ['README', 'a.weird', 'bin', '', undefined]) expect([name, is_binary(name), is_surely_text(name)]).toEqual([name, false, false]);
});
