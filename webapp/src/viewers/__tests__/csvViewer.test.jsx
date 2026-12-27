/**
 * The CSV viewer: curves or a table, the rows that changed, the text a click away.
 * Run with: cd webapp && npx vitest run src/viewers/__tests__/csvViewer
 */
import fs from 'fs';
import path from 'path';
import { fireEvent, screen, within } from '@testing-library/react';

import { OutputCard } from '../OutputCard';
import { OutputViewer } from '../OutputViewer';
import { renderWithProviders } from '../../test-utils';

// jsdom has no canvas: what the plots are given, and the text's editor
const drawn = vi.hoisted(() => ({ plots: [] }));
vi.mock('../../components/Plot', () => ({
  default: props => { drawn.plots.push(props); return <div data-testid="plot"/>; },
  relayoutPlotLikeUsers: vi.fn(), restylePlotLikeUsers: vi.fn(), hoverPlot: vi.fn(), unhoverPlot: vi.fn(), downloadPlot: vi.fn(),
}));
vi.mock('../textViewer', () => ({ default: ({ path }) => <pre data-testid="text">{path}</pre> }));

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures/csv', name), 'utf8');
const output = id => ({ id, output_dir_url: `/s/${id}`, is_pending: false });

let files;
beforeEach(() => {
  drawn.plots = [];
  vi.stubGlobal('fetch', vi.fn(async url => files[url] === undefined ? new Response('', { status: 404 }) : new Response(files[url])));
});
afterEach(() => vi.unstubAllGlobals());

const show = (name, text, text_ref, props) => {
  files = { [`/s/1/${name}`]: text, ...(text_ref === undefined ? {} : { [`/s/2/${name}`]: text_ref }) };
  return renderWithProviders(<OutputViewer path={name} output_new={output(1)} output_ref={text_ref === undefined ? undefined : output(2)} {...props}/>);
};
const views = async () => within(await screen.findByRole('radiogroup', { name: /^Show .* as$/ }));

it('a log opens as curves, on the axes of the reference', async () => {
  show('battery.csv', fixture('battery-new.csv'), fixture('battery-ref.csv'));
  await screen.findByTestId('plot');
  const { data, layout } = drawn.plots.at(-1);
  expect(data.filter(trace => trace.line.dash === undefined).map(trace => trace.name)).toEqual(['voltage', 'current', 'temperature', 'soc']);
  expect(data).toHaveLength(8);
  expect(layout.xaxis4.title.text).toBe('time');
  // another axis
  fireEvent.change(screen.getByLabelText('X axis'), { target: { value: 'soc' } });
  expect(drawn.plots.at(-1).layout.xaxis3.title.text).toBe('soc');
});

it('a list opens as a table, its rows matched with the reference', async () => {
  show('peaks.csv', fixture('peaks-new.csv'), fixture('peaks-ref.csv'), { tolerance: { rt_min: 0.02, area: '1%', height: '1%', snr: 1 } });
  expect(await screen.findByText(/1 changed, 1 added, 1 removed, compared with/)).toBeInTheDocument();
  expect(screen.getByLabelText('Rows matched by')).toHaveValue('["peak"]');
  const table = await screen.findByRole('region', { name: 'peaks.csv' });
  expect(await within(table).findByText('impurity A')).toBeInTheDocument();
  // what a cell was is next to what it is
  const area = within(table).getByText('← 120934').parentElement;
  expect(area).toHaveTextContent('98211 ← 120934');
  expect(area).toHaveAttribute('title', expect.stringContaining('−22723 (−18.79%)'));
  // within the tolerance
  expect(within(table).queryByText('← 6.01')).toBeNull();
  // only what differs
  fireEvent.click(screen.getByText('Differences (3)'));
  await vi.waitFor(() => expect(within(table).queryByText('theobromine')).toBeNull());
  expect(within(table).getByText('caffeine')).toBeInTheDocument();
});

it('says when nothing changed', async () => {
  show('peaks.csv', fixture('peaks-ref.csv'), fixture('peaks-ref.csv'));
  expect(await screen.findByText(/^Same values as/)).toBeInTheDocument();
  expect(screen.queryByText(/^Differences/)).toBeNull();
});

it('the text is a click away, and the choice is for all the cards', async () => {
  const onControlsChange = vi.fn();
  show('peaks.csv', fixture('peaks-new.csv'), undefined, { onControlsChange, name: 'Peaks' });
  fireEvent.click((await views()).getByText('Text'));
  expect(onControlsChange).toHaveBeenCalledWith({ csv: { Peaks: { view: 'text' } } });
});
it('opens on what people chose', async () => {
  show('peaks.csv', fixture('peaks-new.csv'), undefined, { csv: { 'peaks.csv': { view: 'text' } } });
  expect(await screen.findByTestId('text')).toBeInTheDocument();
});

it("files that aren't tables are shown as text, with why", async () => {
  show('notes.csv', 'nothing here\nlooks like\na table\n');
  expect(await screen.findByTestId('text')).toBeInTheDocument();
  expect(screen.getByText(/this file isn't a table, its lines have no columns/)).toBeInTheDocument();
});

it('an empty file says so', async () => {
  show('empty.csv', '');
  expect(await screen.findByText('This file is empty.')).toBeInTheDocument();
});

it('a missing file says so', async () => {
  files = {};
  renderWithProviders(<OutputViewer path="gone.csv" output_new={output(1)}/>);
  expect(await screen.findByText(/Could not load/)).toBeInTheDocument();
});

it("a card gives the viewer qaboard.yaml's `key`, which React keeps for itself", async () => {
  const table = 'frame,object,score\n1,a,0.5\n1,b,0.6\n';
  const manifest = JSON.stringify({ 'detections.csv': { md5: 'a', st_size: 40 } });
  files = {
    '/s/1/manifest.outputs.json': manifest, '/s/2/manifest.outputs.json': manifest.replace('"a"', '"b"'),
    '/s/1/detections.csv': table, '/s/2/detections.csv': 'frame,object,score\n1,b,0.6\n1,a,0.4\n',
  };
  const run = id => ({ ...output(id), test_input_path: 'street', configurations: [], extra_parameters: {}, metrics: {} });
  const config = { outputs: { visualizations: [{ name: 'Detections', path: 'detections.csv', key: ['frame', 'object'] }] } };
  renderWithProviders(<OutputCard project="p" config={config} output_new={run(1)} output_ref={run(2)} viewable controls={{}} onControlsChange={() => {}}/>);
  expect(await screen.findByLabelText('Rows matched by')).toHaveValue('["frame","object"]');
  expect(screen.getByText(/^1 changed, compared with/)).toBeInTheDocument();
});

it("Locust's *_stats.csv are benchmarks, unless their type says csv", async () => {
  const locust = fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures/benchmarks/locust_stats.csv'), 'utf8');
  const { unmount } = show('locust_stats.csv', locust);
  expect(await screen.findByText('Locust', {}, { timeout: 20_000 })).toBeInTheDocument();
  expect(screen.queryByRole('radiogroup', { name: /^Show .* as$/ })).toBeNull();
  unmount();
  show('locust_stats.csv', locust, undefined, { type: 'csv' });
  expect((await views()).getByText('Table')).toBeInTheDocument();
}, 30_000);
