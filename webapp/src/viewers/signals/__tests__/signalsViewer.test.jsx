// The files of circuits in a run's card: which viewer opens them, what it draws, what people choose
import fs from 'node:fs';
import path from 'node:path';
import { fireEvent, screen } from '@testing-library/react';

import { OutputViewer } from '../../OutputViewer';
import { renderWithProviders } from '../../../test-utils';

const drawn = vi.hoisted(() => []);
vi.mock('../../plotly/PlotComparison', () => ({
  default: props => { drawn.push(props); return <div data-testid="plot">{props.sides.map(side => side.figure.data.map(trace => trace.name).join(' ')).join(' | ')}</div>; },
}));
vi.mock('../../images/QaboardImageViewer', () => ({ default: () => <div data-testid="image"/> }));

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../../tests/fixtures', name));
const files = {
  '/new/filter.s2p': fixture('touchstone/filter.s2p'), '/ref/filter.s2p': fixture('touchstone/filter.s2p'),
  '/new/two.raw': fixture('spice/ngspice.two.raw'), '/ref/two.raw': fixture('spice/ngspice.two.raw'),
  '/new/tran.raw': fixture('spice/ngspice.tran.raw'),
  '/new/sensor.raw': new Uint8Array(4096).fill(64),
  '/new/broken.s2p': '1 2 3',
};
// loaded on demand: on a busy machine their first import can take longer than the first test waits
beforeAll(() => Promise.all([import('../../signals-viewer'), import('../../raw-viewer'), import('../../binary-viewer')]), 60_000);
beforeEach(() => {
  drawn.length = 0;
  vi.stubGlobal('fetch', vi.fn(async url => url in files ? new Response(files[url]) : new Response('', { status: 404, statusText: 'NOT FOUND' })));
});
afterEach(() => vi.unstubAllGlobals());
const render = (file, props) => renderWithProviders(<OutputViewer path={file} output_new={{ id: 1, output_dir_url: '/new' }} {...props}/>);
const output_ref = { id: 2, output_dir_url: '/ref' };

describe("the signals' viewer", () => {
  it("draws S-parameters in dB with the reference's, or their phase", async () => {
    render('filter.s2p', { output_ref });
    expect(await screen.findByTestId('plot')).toHaveTextContent('S11 S21 S12 S22 | S11 S21 S12 S22');
    expect(drawn.at(-1).sides[0].figure.layout).toMatchObject({ xaxis: { title: { text: 'Frequency (Hz)' } }, yaxis: { title: { text: 'dB' } } });
    fireEvent.click(screen.getByRole('radio', { name: 'Phase' }));
    expect(drawn.at(-1).sides[0].figure.layout.yaxis.title.text).toBe('degrees');
  });

  it('draws the signals people pick, of the simulation they pick', async () => {
    render('two.raw', { output_ref });
    expect(await screen.findByTestId('plot')).toHaveTextContent('v(out) | v(out)');
    // real values: no phase
    expect(screen.queryByRole('radio', { name: 'Phase' })).toBeNull();
    fireEvent.change(screen.getByRole('combobox', { name: 'Simulation' }), { target: { value: '1' } });
    expect(screen.getByRole('radio', { name: 'Phase' })).toBeInTheDocument();
    expect(drawn.at(-1).sides[1].figure.layout.xaxis.type).toBe('log');
  });

  it('starts on the signals of qaboard.yaml', async () => {
    const onControlsChange = vi.fn();
    render('tran.raw', { columns: ['V(OUT)'], onControlsChange });
    expect(await screen.findByTestId('plot')).toHaveTextContent(/^v\(out\)$/);
    fireEvent.click(screen.getByRole('button', { name: '1 of 3 signals' }));
    fireEvent.click(await screen.findByRole('checkbox', { name: 'i(v1)' }));
    expect(onControlsChange).toHaveBeenCalledWith({ signals: { 'tran.raw': { shown: ['v(out)', 'i(v1)'] } } });
  });

  it("leaves cameras' images to the image server that reads them, else to the viewer of binary files", async () => {
    const { unmount } = render('sensor.raw');
    fireEvent.click(await screen.findByRole('button', { name: 'Show with the image server' }));
    expect(await screen.findByTestId('image')).toBeInTheDocument();
    unmount();
    renderWithProviders(<OutputViewer path="sensor.raw" output_new={{ id: 1, output_dir_url: '/new' }}/>, { siteConfig: { image_servers: { 'raw,dng': '/raw-images' } } });
    expect(await screen.findByTestId('image')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show its numbers and bytes' }));
    expect(await screen.findByRole('tablist', { name: 'Lenses' })).toBeInTheDocument();
    // and those the project says are images aren't even looked at
    fetch.mockClear();
    render('other.raw', { type: 'image/raw' });
    expect(fetch).not.toHaveBeenCalledWith('/new/other.raw', expect.anything());
  });

  it("doesn't download files too large for the browser", async () => {
    render('filter.s2p', { manifests: { new: { 'filter.s2p': { st_size: 2 ** 30 } } } });
    expect(await screen.findByText(/the viewer reads up to/)).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalledWith('/new/filter.s2p', expect.anything());
  });

  it("says why it can't read a file", async () => {
    render('broken.s2p');
    expect(await screen.findByText(/Can't read/)).toHaveTextContent("Can't read broken.s2p: it has 3 numbers, 2 ports have 9 for each frequency.");
  });
});
