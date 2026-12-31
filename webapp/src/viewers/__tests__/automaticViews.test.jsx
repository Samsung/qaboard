/**
 * What run cards show by themselves for runs started from code ("Logged series"...: runView.js with_run_files): the
 * view options list them, and people hide them like the project's visualizations. Hidden, they ask for no file: a
 * batch of 200 such runs doesn't poll 200 series. Run with: cd webapp && npm test -- automaticViews
 */
import { act, screen, waitFor } from '@testing-library/react';

import { OutputCard } from '../OutputCard';
import { renderWithProviders } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';

vi.mock('../../components/Plot', () => ({ usePreloadPlotly: () => {}, default: () => <div data-testid="plot"/> }));
vi.mock('../images/QaboardImageViewer', () => ({ default: props => <div data-testid="image-viewer" data-path={props.path}/> }));

const series = JSON.stringify({ format: 'qaboard-series', version: 1, started_at: 0, series: { loss: { points: 2, step: [0, 1], time: [0, 1], value: [2, 1] } } });
const files = {
  '/s/run/manifest.outputs.json': JSON.stringify({ 'series.json': { md5: 'a', st_size: series.length } }),
  '/s/run/series.json': series,
  '/s/media/manifest.outputs.json': JSON.stringify({ 'series.json': { md5: 'a', st_size: series.length }, 'media.jsonl': { md5: 'b', st_size: 1 } }),
  '/s/media/series.json': series,
  '/s/media/media.jsonl': JSON.stringify({ _step: 0, key: 'answer', kind: 'text', path: 'media/answer/0_0.txt' }),
  // `qa upload results/`: a folder of images
  '/s/upload/manifest.outputs.json': JSON.stringify(Object.fromEntries(
    ['results/cat.png', 'results/frames/frame_000.png', 'results/frames/frame_001.png', 'system.series.json'].map(path => [path, { md5: path, st_size: 1 }])
  )),
};
// viewers load on demand: not in the time of the test that comes first, whichever it is
beforeAll(() => Promise.all([import('../media/LoggedMedia'), import('../series')]), 60_000);
const requested = () => fetch.mock.calls.map(([url]) => new URL(String(url?.url ?? url), 'http://localhost').pathname);
beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async url => {
    const path = new URL(String(url?.url ?? url), 'http://localhost').pathname;
    return path in files ? new Response(files[path]) : new Response('not found', { status: 404 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const output = { id: 1, output_dir_url: '/s/run', data: { sdk: {} }, test_input_path: 'train', configurations: [], extra_parameters: {}, metrics: {} };
const renderCard = (controls, run, onRegisterOutputOptions = () => {}) => renderWithProviders(
  <OutputCard project="p" config={{}} output_new={run} viewable controls={controls} onRegisterOutputOptions={onRegisterOutputOptions} onControlsChange={() => {}}/>,
);
const render = (controls, run = output) => {
  const onRegisterOutputOptions = vi.fn();
  renderCard(controls, run, onRegisterOutputOptions);
  return onRegisterOutputOptions;
};

test("a run started from code shows its series, and tells the view options it does", async () => {
  const onRegister = render({ show: {} });
  expect(await screen.findByRole('heading', { name: 'Logged series' })).toBeInTheDocument();
  await waitFor(() => expect(requested()).toContain('/s/run/series.json'));
  await waitFor(() => expect(onRegister).toHaveBeenCalledWith(1, {}, expect.objectContaining({ 'series.json': expect.anything() }), ['Logged series']));
});

test("cards follow people's order, and their viewers stay when it changes", async () => {
  render({ show: { 'System metrics': false } }, { ...output, output_dir_url: '/s/upload' });
  const viewers = () => screen.getAllByTestId('image-viewer');
  const paths = () => viewers().map(viewer => viewer.dataset.path);
  await waitFor(() => expect(paths()).toEqual(['results/frames/frame_001.png', 'results/cat.png']));
  const [frame, cat] = viewers();
  act(() => usePrefsStore.getState().setVisualizationsOrder('p', ['Cat', 'Frame']));
  expect(viewers()[0]).toBe(cat);
  expect(viewers()[1]).toBe(frame);
  expect(paths()).toEqual(['results/cat.png', 'results/frames/frame_001.png']);
  act(() => usePrefsStore.getState().setVisualizationsOrder('p', undefined));
  expect(viewers()[0]).toBe(frame);
});

test("hidden in the view options, the run's series aren't asked for", async () => {
  const onRegister = render({ show: { 'Logged series': false } });
  // still listed in the view options, to show it again
  await waitFor(() => expect(onRegister).toHaveBeenCalledWith(1, {}, expect.anything(), ['Logged series']));
  expect(requested()).toContain('/s/run/manifest.outputs.json');
  // the card says it shows nothing, and why
  expect(await screen.findByTestId('empty-card-hidden')).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Logged series' })).not.toBeInTheDocument();
  expect(requested()).not.toContain('/s/run/series.json');
});

test("hidden, the run's series aren't asked for behind the logged media's timeline either", async () => {
  const media = { ...output, output_dir_url: '/s/media' };
  const { unmount } = renderCard({ show: {} }, media);
  expect(await screen.findByRole('combobox', { name: 'Series behind the timeline' })).toHaveValue('loss');
  expect(requested()).toContain('/s/media/series.json');
  unmount();

  fetch.mockClear();
  renderCard({ show: { 'Logged series': false } }, media);
  // the media and its timeline are there, with no series to pick
  expect(await screen.findByTestId('media-step')).toHaveTextContent('0');
  expect(screen.queryByRole('combobox', { name: 'Series behind the timeline' })).not.toBeInTheDocument();
  expect(requested()).toContain('/s/media/media.jsonl');
  expect(requested()).not.toContain('/s/media/series.json');
});

test("a run's images are shown without a qaboard.yaml, its frames with an option of the view options", async () => {
  const onRegister = render({ show: { 'System metrics': false } }, { ...output, output_dir_url: '/s/upload' });
  expect(await screen.findByRole('heading', { name: 'Cat' })).toBeInTheDocument();
  expect(await screen.findByRole('heading', { name: 'Frame' })).toBeInTheDocument();
  const paths = (await screen.findAllByTestId('image-viewer')).map(viewer => viewer.dataset.path);
  // the last frame by default, like the project's visualizations
  expect(paths).toEqual(['results/frames/frame_001.png', 'results/cat.png']);
  await waitFor(() => expect(onRegister).toHaveBeenCalledWith(1, { frame: expect.objectContaining({ values: ['000', '001'], views: ['Frame'] }) }, expect.anything(), ['System metrics', 'Frame', 'Cat']));
});
