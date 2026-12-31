// The viewer on the fixtures it shares with `qa mcp`: what opens, what people can change, and when it reads a file whole
import fs from 'node:fs';
import path from 'node:path';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import { BinaryReport } from '../BinaryReport';
import { bytes_source, ranged_source } from '../source';

const viewer = vi.hoisted(() => vi.fn());
vi.mock('../../../image-viewer', () => ({ ImageViewer: props => { viewer(props); return <div data-testid="image">{props.image.tiles.width}x{props.image.tiles.height}</div>; } }));

// jsdom draws nothing
const context = new Proxy({}, { get: (_, name) => (name === 'createImageData' ? (width, height) => ({ width, height, data: new Uint8ClampedArray(4 * width * height) }) : name === 'measureText' ? () => ({ width: 10 }) : () => {}), set: () => true });
beforeAll(() => { vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => context); });
afterAll(() => vi.restoreAllMocks());

const read = name => new Uint8Array(fs.readFileSync(path.join(import.meta.dirname, '../../../../../tests/fixtures/binary', name)));
const show = (first, second, props) => render(<BinaryReport first={bytes_source(first)} second={second && bytes_source(second)} path="out.bin" {...props}/>);
const open = name => fireEvent.click(screen.getByRole('tab', { name }));

it('opens a matrix as an image, and reads it as people say', async () => {
  const onView = vi.fn();
  show(read('sensor.u12.bin'), null, { onView });
  expect(await screen.findByTestId('image')).toHaveTextContent('160x120');
  const layout = screen.getByDisplayValue('uint16 160x120');
  fireEvent.change(layout, { target: { value: 'uint16 320x60' } });
  fireEvent.keyDown(layout, { key: 'Enter' });
  fireEvent.blur(layout);
  await waitFor(() => expect(screen.getByTestId('image')).toHaveTextContent('320x60'));
  expect(onView).toHaveBeenCalledWith({ layout: expect.stringMatching(/^uint16 320x60/) });
});

it('says what changed', async () => {
  show(read('fields.new.bin'), read('fields.reference.bin'));
  expect(await screen.findByText(/^Only the field \w+ changed, of 5/)).toBeInTheDocument();
  open('Records');
  expect(await screen.findByText('200 records')).toBeInTheDocument();
  open('Bytes');
  expect(await screen.findByText(/60 changes/)).toBeInTheDocument();
});

it('reads each side in its own byte order', async () => {
  show(read('byteswapped.new.bin'), read('byteswapped.reference.bin'), { view: { layout: 'uint16 48x32', lens: 'image' } });
  await screen.findByTestId('image');
  expect(screen.getByText(/reference is read as big endian/)).toBeInTheDocument();
  const { image, reference } = viewer.mock.lastCall[0];
  expect(image.frame.data).toEqual(reference.frame.data);
});

it('follows the link, and says when its layout means nothing', async () => {
  const props = { first: bytes_source(read('sensor.u12.bin')), path: 'out.bin' };
  const { rerender } = render(<BinaryReport {...props} view={{ lens: 'hex', at: 32 }}/>);
  await waitFor(() => expect(screen.getByRole('tab', { name: 'Bytes' })).toHaveAttribute('aria-selected', 'true'));
  rerender(<BinaryReport {...props} view={{ lens: 'numbers' }}/>);
  expect(screen.getByRole('tab', { name: 'Numbers' })).toHaveAttribute('aria-selected', 'true');
  rerender(<BinaryReport {...props} view={{ lens: 'numbers', layout: 'uint17 4x4' }}/>);
  expect(screen.getByRole('alert')).toHaveTextContent('uint17');
});

it('knows files are identical from their hashes', async () => {
  show(read('sensor.u12.bin'), null, { identical: true, view: { lens: 'overview' } });
  expect(await screen.findByText('The files are identical')).toBeInTheDocument();
});

it.each(['Overview', 'Image', 'Bytes', 'Numbers', 'Records', 'Texts', 'Structure', 'Map'])('%s shows files of 0, 1 and 7 bytes', async lens => {
  for (const [a, b] of [[0, 1], [1, 0], [7, 7]]) {
    const { unmount, container } = show(new Uint8Array(a), new Uint8Array(b).fill(3));
    await waitFor(() => expect(container.querySelector('[role="tablist"]')).not.toBeNull());
    const tab = within(container).queryByRole('tab', { name: lens });
    if (tab) fireEvent.click(tab);
    await waitFor(() => expect(container.querySelector('[aria-busy="true"]')).toBeNull());
    unmount();
  }
});

it('shows text as text', async () => {
  show(new TextEncoder().encode('hello\nworld\n'), null, { fallback: <p>the text viewer</p> });
  expect(await screen.findByText('the text viewer')).toBeInTheDocument();
});

describe('a large file', () => {
  const large = (size, options) => {
    const fetch_range = vi.fn(async (from, to) => Uint8Array.from({ length: to - from }, (_, i) => ((from + i) * 7) & 63));
    return { fetch_range, source: ranged_source({ size, fetch_range, ...options }) };
  };
  const downloaded = fetch_range => fetch_range.mock.calls.reduce((sum, [from, to]) => sum + to - from, 0);

  it('is read whole only when people say so', async () => {
    const { source, fetch_range } = large(20_000_000);
    render(<BinaryReport first={source} path="large.bin"/>);
    const button = await screen.findByRole('button', { name: /Read the whole file \(20 MB\)/ });
    expect(downloaded(fetch_range)).toBeLessThan(3_000_000);
    fireEvent.click(button);
    await waitFor(() => expect(source.whole).toHaveLength(20_000_000), { timeout: 10_000 });
    await waitFor(() => expect(screen.queryByText(/Read .* of 20 MB/)).toBeNull(), { timeout: 10_000 });
  }, 20_000);

  it("isn't, when it can't be", async () => {
    const { source, fetch_range } = large(20_000_000_000);
    render(<BinaryReport first={source} path="large.bin"/>);
    expect(await screen.findByText('too large to read whole')).toBeInTheDocument();
    for (const lens of ['Bytes', 'Numbers', 'Texts', 'Map', 'Overview']) open(lens);
    expect(downloaded(fetch_range)).toBeLessThan(4_000_000);
  });

  it('is limited by where it comes from', async () => {
    const { source } = large(20_000_000, { largest_whole: 10_000_000 });
    render(<BinaryReport first={source} path="large.bin"/>);
    expect(await screen.findByText('too large to read whole')).toBeInTheDocument();
  });
});
