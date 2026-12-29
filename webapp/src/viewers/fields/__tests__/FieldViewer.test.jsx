// What the viewer of fields says. What it draws: e2e/fields.spec.js
import fs from 'node:fs';
import path from 'node:path';
import { Buffer } from 'node:buffer';
import OpenSeadragon from 'openseadragon';
import { screen, within } from '@testing-library/react';

import { OutputViewer } from '../../OutputViewer';
import { renderWithProviders } from '../../../test-utils';

vi.mock('../../../components/MonacoEditor', () => ({
  default: ({ value }) => <pre data-testid="editor">{value}</pre>,
  MonacoDiffEditor: () => null,
  preloadMonaco: () => {},
}));
vi.mock('web-worker', () => ({ default: class {} }));

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../../tests/fixtures/fields', name));
const npy = (width, height, value_at) => {
  const text = `{'descr': '<f4', 'fortran_order': False, 'shape': (${height}, ${width}), }`;
  const header = Buffer.from(`\x93NUMPY\x01\x00\x00\x00${text.padEnd(117)}\n`, 'latin1');
  header.writeUInt16LE(118, 8);
  const data = Float32Array.from({ length: width * height }, (_, i) => value_at(i % width, Math.floor(i / width)));
  return Buffer.concat([header, Buffer.from(data.buffer)]);
};
// OpenSeadragon checks for canvases when it loads: jsdom has none, we fake their 2D context
OpenSeadragon.supportsCanvas = true;
const fakeContext = () => new Proxy({}, {
  get: (target, key) => {
    if (key in target) return target[key];
    if (key === 'getImageData') return (...args) => ({ data: new Uint8ClampedArray(4 * args[2] * args[3]), width: args[2], height: args[3] });
    if (key === 'measureText') return () => ({ width: 10 });
    if (key === 'getTransform') return () => ({ a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 });
    return () => {};
  },
  set: (target, key, value) => (target[key] = value, true),
});
const files = {
  '/new/t.npy': npy(6, 5, (x, y) => (x === 1 && y === 1 ? NaN : x + 10 * y + (x === 4 && y === 2 ? -3 : 0))),
  '/ref/t.npy': npy(6, 5, (x, y) => x + 10 * y),
  '/same/t.npy': npy(6, 5, (x, y) => (x === 1 && y === 1 ? NaN : x + 10 * y + (x === 4 && y === 2 ? -3 : 0))),
  '/wide/t.npy': npy(7, 5, () => 1),
  '/new/part.nc': 'G21 G90\nG1 X10 Y20 F300',
  '/new/dem.tif': fixture('rasterio.tiled.tif'),
  '/new/weather.nc': fixture('xarray.classic.nc'),
  '/ref/weather.nc': fixture('xarray.records.nc'),
  '/new/objects.npy': fixture('refused.objects.npy'),
  '/new/stack.npy': fixture('numpy.stack.npy'),
  '/new/both.npz': fixture('numpy.npz'),
};
// loaded when it's first shown: not in the first test's time
beforeAll(() => import('../FieldViewer'), 30_000);
beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(fakeContext);
  vi.stubGlobal('ImageData', class {});
  vi.stubGlobal('fetch', vi.fn(async url => url in files ? new Response(files[url]) : new Response('', { status: 404, statusText: 'NOT FOUND' })));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const run = (id, folder) => ({ id, output_dir_url: `/${folder}` });
const render = (file, reference, props) => renderWithProviders(<OutputViewer path={file} output_new={run(1, 'new')} output_ref={reference && run(2, reference)} {...props}/>);

describe('the viewer of fields', () => {
  it('says how far the field is from the reference, and what only one of them has', async () => {
    render('t.npy', 'ref');
    const summary = await screen.findByTestId('field-difference');
    expect(summary).toHaveTextContent('new − reference');
    expect(summary).toHaveTextContent('largest −3');
    expect(within(summary).getByRole('button', { name: 'at column 4 row 2' })).toBeInTheDocument();
    expect(summary).toHaveTextContent('1 only in reference');
    expect(screen.getByText('1 missing in new')).toBeInTheDocument();
    // the same colors for both: from the lowest value of the two to the highest
    expect(screen.getByLabelText('Values: value of the first color')).toHaveValue('0');
    expect(screen.getByLabelText('Values: value of the last color')).toHaveValue('45');
  });

  it('says when nothing differs', async () => {
    render('t.npy', 'same');
    expect(await screen.findByText('the same values')).toBeInTheDocument();
  });

  it("doesn't subtract fields of other shapes", async () => {
    render('t.npy', 'wide');
    expect(await screen.findByText(/Not subtracted. They don't have the same shape: 6 × 5 for new, 7 × 5 for reference/)).toBeInTheDocument();
  });

  it('has a slider for each other dimension, and a menu of the variables', async () => {
    const { unmount } = render('stack.npy');
    expect(await screen.findByText('axis 0')).toBeInTheDocument();
    expect(screen.getByRole('slider', { name: 'axis 0' })).toBeInTheDocument();
    unmount();
    render('both.npz');
    expect(await screen.findByLabelText('Variable')).toHaveDisplayValue('pressure');
  });

  it("shows a machine's .nc program as text", async () => {
    render('part.nc');
    expect(await screen.findByTestId('editor')).toHaveTextContent('G1 X10 Y20 F300');
  });

  it('opens NetCDF files, with their steps as dates and their units', async () => {
    render('weather.nc', 'ref');
    expect(await screen.findByText('2024-01-01 00:00')).toBeInTheDocument();
    expect(screen.getByText('t2m: 2 metre temperature')).toBeInTheDocument();
    // written in another order, packed in integers: the same grid, and values as close as the packing allows
    expect(await screen.findByTestId('field-difference')).toHaveTextContent(/new − reference/);
    expect(screen.queryByText(/Not subtracted/)).not.toBeInTheDocument();
  });

  it('opens elevations saved as .tif as numbers, and as an image when people ask', async () => {
    render('dem.tif');
    expect(await screen.findByText('1 missing')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show as image' })).toBeInTheDocument();
  });

  it('starts with the window the project asks for', async () => {
    render('t.npy', 'ref', { window: [10, 20] });
    expect(await screen.findByLabelText('Values: value of the first color')).toHaveValue('10');
    expect(screen.getByLabelText('Values: value of the last color')).toHaveValue('20');
  });

  it('starts with the colormap the project asks for', async () => {
    render('t.npy', 'ref', { colormap: 'diverging' });
    expect(await screen.findByLabelText('Colormap')).toHaveValue('diverging');
  });

  it('writes the unit the project says', async () => {
    render('t.npy', 'ref', { unit: 'K' });
    expect(await screen.findByTestId('field-difference')).toHaveTextContent('largest −3 K');
  });

  it('starts with the variable the project asks for', async () => {
    render('both.npz', null, { variable: 'speed' });
    expect(await screen.findByLabelText('Variable')).toHaveDisplayValue('speed');
  });

  it('says it quietly when nobody asked for the file: arrays of a run that are no fields', async () => {
    render('objects.npy', null, { automatic: true });
    expect(await screen.findByText(/isn't drawn. This array has Python objects/)).toBeInTheDocument();
    expect(screen.queryByText(/Could not load/)).not.toBeInTheDocument();
  });

  it("still says that an automatic file couldn't be downloaded", async () => {
    render('nowhere.npy', null, { automatic: true });
    expect(await screen.findByText(/Could not load/)).toBeInTheDocument();
  });

  it("says why it can't show a file, and waits for a click before downloading a large one", async () => {
    const { unmount } = render('objects.npy');
    expect(await screen.findByText(/Python objects \(pickle\)/)).toBeInTheDocument();
    unmount();
    render('t.npy', null, { manifests: { new: { 't.npy': { st_size: 4e8 } } } });
    expect(await screen.findByRole('button', { name: 'Show it' })).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalledWith('/new/t.npy', expect.anything());
  });
});
