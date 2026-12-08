/**
 * What run cards show by themselves for runs started from code ("Logged series"...: runView.js with_run_files): the
 * view options list them, and people hide them like the project's visualizations. Hidden, they ask for no file: a
 * batch of 200 such runs doesn't poll 200 series. Run with: cd webapp && npm test -- automaticViews
 */
import { screen, waitFor } from '@testing-library/react';

import { OutputCard } from '../OutputCard';
import { renderWithProviders } from '../../test-utils';

vi.mock('../../components/Plot', () => ({ default: () => <div data-testid="plot"/> }));

const series = JSON.stringify({ format: 'qaboard-series', version: 1, started_at: 0, series: { loss: { points: 2, step: [0, 1], time: [0, 1], value: [2, 1] } } });
const files = {
  '/s/run/manifest.outputs.json': JSON.stringify({ 'series.json': { md5: 'a', st_size: series.length } }),
  '/s/run/series.json': series,
};
const requested = () => fetch.mock.calls.map(([url]) => new URL(String(url?.url ?? url), 'http://localhost').pathname);
beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async url => {
    const path = new URL(String(url?.url ?? url), 'http://localhost').pathname;
    return path in files ? new Response(files[path]) : new Response('not found', { status: 404 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const output = { id: 1, output_dir_url: '/s/run', data: { sdk: {} }, test_input_path: 'train', configurations: [], extra_parameters: {}, metrics: {} };
const render = controls => {
  const onRegisterOutputOptions = vi.fn();
  renderWithProviders(<OutputCard project="p" config={{}} output_new={output} viewable controls={controls} onRegisterOutputOptions={onRegisterOutputOptions} onControlsChange={() => {}}/>);
  return onRegisterOutputOptions;
};

test("a run started from code shows its series, and tells the view options it does", async () => {
  const onRegister = render({ show: {} });
  expect(await screen.findByRole('heading', { name: 'Logged series' })).toBeInTheDocument();
  await waitFor(() => expect(requested()).toContain('/s/run/series.json'));
  await waitFor(() => expect(onRegister).toHaveBeenCalledWith(1, {}, expect.objectContaining({ 'series.json': expect.anything() }), ['Logged series']));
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
