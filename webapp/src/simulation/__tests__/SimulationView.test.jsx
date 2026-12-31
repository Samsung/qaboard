/**
 * The simulation of a run: its blocks, parameters and images, running it again and its history.
 * Run with: cd webapp && npm test -- simulation
 */
import { useContext } from 'react';
import { act, cleanup, screen, fireEvent, waitFor, within } from '@testing-library/react';

import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { RouteMatch, history } from '../../routing/router';
import { route_paths } from '../../routing/route_paths';
import { FeedbackContext } from '../../feedback/Feedback';
import { RunHeader } from '../RunHeader';
import { SimulationView } from '../SimulationView';
import { metric_fields } from '../RunMetrics';
import { runs_by_batch, same_run, simulation_label, simulation_request, simulations_of } from '../request';
import { ComparisonContext } from '../../comparison/useComparison';
import { renderWithProviders } from '../../test-utils';
import { run_ref } from '../../utils/runFilters';
import { usePrefsStore } from '../../stores/prefs';
import { ImageViewerOutside } from '../../viewers/images/outside';

vi.mock('../../viewers/OutputCard', () => ({
  OutputCard: ({ config, output_new, output_ref }) => <div data-testid="image" data-alone={useContext(ImageViewerOutside)?.withoutReference}>{config.outputs?.visualizations[0].path} {output_new.id}{output_ref && ` vs ${config.outputs?.visualizations[0].path_ref} ${output_ref.id}`}</div>,
}));

const run = { id: 11, test_input_path: 'night/street.txt', test_input_database: '/db', platform: 'linux', configurations: ['base.yaml'], extra_parameters: { 'denoise.radius': 3 }, metrics: {}, is_pending: false };
const simulated = (id, extra_parameters, more) => ({ ...run, id, extra_parameters, created_date: `2026-01-0${id - 20}T00:00:00`, ...more });
const label = simulation_label(run);
const commit_with = (...outputs) => ({ id: 'abcdef12', is_loaded: true, batches: { default: { outputs: { 11: run } }, [label]: { outputs: Object.fromEntries(outputs.map(o => [o.id, o])) } } });
const answer = { version: 1, available: true, warnings: [], configurations: [{
  configs: ['base.yaml'], tests: 1,
  blocks: [{ path: ['sensor'], inputs: [], outputs: [{ name: 'raw', file: 'raw.png' }] }, { path: ['denoise'], inputs: [{ name: 'raw' }], outputs: [{ name: 'main', file: 'main.png' }] }],
  params: [
    { key: 'run.hw', type: 'Bool', value: true, flag: true, label: 'Run HW' },
    { key: 'sensor.gain', type: 'Real', value: 1 },
    { key: 'denoise.strength', type: 'Real', value: 0.35, min: 0, max: 1 },
    { key: 'denoise.radius', type: 'Integer', value: 2 },
  ],
}] };
const json = data => Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }));

describe('simulations of a run', () => {
  it('are the runs of one batch, sent with the request', () => {
    const request = simulation_request({ project: 'p', output: run, parameters: { 'color.matrix': [[1, 0]] }, user: 'alice' });
    expect(request).toMatchObject({ batch_label: label, selected_group: 'simulation', platform: 'linux', tuning_search: { parameter_search: { 'color.matrix': [[[1, 0]]] } } });
    expect(label).toBe(`sim-street-${run_ref(run)}`);
    expect(JSON.parse(request.batches_files[0].content)).toEqual({ simulation: { inputs: ['night/street.txt'], database: '/db', configurations: ['base.yaml'] } });
  });

  it('are numbered from the oldest, with what changed from the run', () => {
    const commit = commit_with(simulated(22, { 'denoise.radius': 3, 'denoise.strength': 1 }), simulated(21, { 'denoise.radius': 5 }), simulated(23, {}, { deleted: true }));
    expect(simulations_of(commit, run).map(s => [s.number, s.output.id, s.changes])).toEqual([[1, 21, { 'denoise.radius': 5 }], [2, 22, { 'denoise.strength': 1 }]]);
  });

  it('are not listed with the runs people can go to', () => {
    const commit = commit_with(simulated(21, { 'denoise.radius': 5 }));
    const night = { ...run, id: 12, configurations: ['base.yaml', 'night.yaml'] };
    commit.batches.default.outputs = { 12: night, 11: run, 13: { ...run, id: 13, test_input_path: 'a.txt' } };
    expect(runs_by_batch(commit).map(({ batch, runs }) => [batch.label, runs.map(r => r.id)])).toEqual([['default', [13, 11, 12]]]);
  });

  it('go to the same run of another commit: same input, configuration and values, in the same batch if it can', () => {
    const outputs = { 31: { ...run, id: 31 }, 32: { ...run, id: 32, extra_parameters: {} } };
    const other = { batches: { default: { outputs }, nightly: { outputs: { 41: { ...run, id: 41 } } } } };
    expect(same_run(other, run, { label: 'nightly' }).run.id).toBe(41);
    expect(same_run(other, run, { label: 'gone' }).run.id).toBe(31);
    expect(same_run(other, { ...run, configurations: ['night.yaml'] }, { label: 'default' })).toBeNull();
  });
});

it('metrics say how they changed from the original, better or worse', () => {
  const metrics = { noise: { label: 'Noise', smaller_is_better: true, scale: 1, suffix: '' }, sharp: { label: 'Sharpness', short_label: 'Sharp.', smaller_is_better: false, scale: 1, suffix: '' } };
  const fields = metric_fields(['noise', 'sharp', 'zero', 'mode', 'gone', 'is_failed'], metrics, { noise: 0.5, sharp: 3, zero: 1, mode: 'fast', is_failed: false }, { noise: 1, sharp: 4, zero: 0, mode: 'slow' });
  expect(fields.map(f => [f.label, f.delta, f.intent])).toEqual([['Noise', '-50%', 'success'], ['Sharp.', '-25%', 'danger'], ['zero', '+1', 'none'], ['mode', null, 'none']]);
  expect(fields.map(f => f.before)).toEqual(['1', '4', '0', 'slow']);
  expect(fields[3].value).toBe('fast');
  // the original run itself
  expect(metric_fields(['noise'], metrics, { noise: 1 }, {})[0].delta).toBeNull();
});

describe('SimulationView', () => {
  let started;
  beforeEach(() => {
    started = [];
    history.replace(`/p/commit/abcdef12?selected_views=simulation&simulation=${run_ref(run)}`);
    vi.spyOn(globalThis, 'fetch').mockImplementation((url, options) => {
      if (String(url).includes('/tests/params')) return json(answer);
      if (options?.method === 'POST' && String(url).includes('/batch')) started.push(JSON.parse(options.body));
      return json({});
    });
  });
  afterEach(() => { vi.restoreAllMocks(); act(() => history.replace('/')); });

  const show = commit => renderWithProviders(
    <HistoryRouter history={history}><SimulationView project="p" commit={commit} config={{}} metrics={{ main_metrics: [], available_metrics: {} }} controls={{}} onControlsChange={() => {}} header_height={50}/></HistoryRouter>,
    { user: { is_logged: true, user_name: 'alice' }, siteConfig: { batches: { start: null, redo: null } } },
  );

  it("shows the run's images and the parameters of the block selected, and runs it with the values changed", async () => {
    show(commit_with());
    fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
    expect(screen.getAllByTestId('image').map(i => i.textContent)).toEqual(['raw.png 11', 'main.png 11']);
    fireEvent.click(screen.getByRole('button', { name: 'sensor' }));
    expect(screen.getAllByTestId('image').map(i => i.textContent)).toEqual(['raw.png 11', 'main.png 11']);
    fireEvent.click(screen.getByRole('button', { name: 'denoise' }));
    // the run's own value, not its configuration's
    expect(screen.getByLabelText('radius')).toHaveValue('3');
    expect(screen.queryByLabelText('gain')).not.toBeInTheDocument();
    expect(screen.getByTestId('simulation-history')).toBeDisabled();

    fireEvent.change(screen.getByLabelText('strength'), { target: { value: '3' } });
    expect(screen.getByRole('alert')).toHaveTextContent('3 is above the maximum, 1');
    expect(screen.getByTestId('simulation-run')).toBeDisabled();

    fireEvent.change(screen.getByLabelText('strength'), { target: { value: '0.5' } });
    fireEvent.click(screen.getByLabelText('Run HW'));
    fireEvent.click(screen.getByTestId('simulation-run'));
    await waitFor(() => expect(started).toHaveLength(1));
    expect(started[0].tuning_search.parameter_search).toEqual({ 'denoise.radius': [3], 'denoise.strength': [0.5], 'run.hw': [false] });
  });

  it('can have no block selected', async () => {
    show(commit_with());
    const denoise = await screen.findByRole('button', { name: 'denoise' });
    fireEvent.click(denoise);
    fireEvent.click(denoise);
    expect(denoise).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText('Select a block to see its parameters.')).toBeInTheDocument();
    expect(screen.getAllByTestId('image')).toHaveLength(2);
    fireEvent.click(denoise);
    expect(screen.getByLabelText('radius')).toBeInTheDocument();
  });

  it("shows the run's metrics under the panels, declared or not", async () => {
    show(commit_with(simulated(21, { 'denoise.radius': 5 }, { metrics: { noise: 0.5, compute_time: 2 } })));
    fireEvent.click(await screen.findByTestId('simulation-history'));
    fireEvent.click(within(await screen.findByRole('menu')).getByText('Run 1'));
    expect(await screen.findByLabelText("The run's metrics")).toHaveTextContent(/noise0.5.*2/);
    // the history says which run it is
    expect(screen.getByTestId('simulation-history')).toHaveTextContent('Run 1');
  });

  it('shows the metrics people chose, in this project', async () => {
    const measured = { ...run, metrics: { noise: 0.5, sharpness: 3, compute_time: 2 } };
    show({ ...commit_with(), batches: { default: { outputs: { 11: measured } } } });
    const names = () => [...screen.getByLabelText("The run's metrics").querySelectorAll('dt')].map(dt => dt.textContent);
    expect(names()).toHaveLength(3);
    fireEvent.click(screen.getByRole('button', { name: 'Choose the metrics' }));
    fireEvent.click(await screen.findByRole('checkbox', { name: 'sharpness' }));
    expect(names()).toHaveLength(2);
    expect(usePrefsStore.getState().simulationMetrics).toEqual({ p: ['noise', 'compute_time'] });
    // none is a choice too: the button stays
    fireEvent.click(screen.getByRole('checkbox', { name: 'noise' }));
    fireEvent.click(screen.getByRole('checkbox', { name: /time/i }));
    expect(screen.queryByLabelText("The run's metrics")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: "Back to the project's metrics" }));
    expect(names()).toHaveLength(3);
    expect(usePrefsStore.getState().simulationMetrics).toEqual({});
  });

  it("keeps a block's parameters while the project describes another version of it", async () => {
    const [configuration] = answer.configurations;
    const at_version = version => ({ ...answer, configurations: [{ ...configuration, params: [
      { key: 'denoise.version', type: 'Categorical', categories: ['1', '2', '3'], value: version, structural: true },
      ...(version === '1' ? [] : [{ key: 'denoise.extra', type: 'Real', value: 7 }]),
    ] }] });
    let asked_3 = false;
    fetch.mockImplementation((url, options) => {
      if (!String(url).includes('/tests/params')) return json({});
      const version = JSON.parse(options.body).changes['denoise.version'] ?? '1';
      if (version !== '3') return json(at_version(version));
      asked_3 = true;
      return new Promise(() => {});
    });
    show(commit_with());
    fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
    // (an option's value is its position)
    expect(screen.queryByLabelText('extra')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('version'), { target: { value: '1' } });
    expect(await screen.findByLabelText('extra')).toHaveValue('7');
    fireEvent.change(screen.getByLabelText('version'), { target: { value: '2' } });
    await waitFor(() => expect(asked_3).toBe(true));
    expect(screen.getByLabelText('extra')).toBeInTheDocument();
    expect(screen.getByTestId('simulation-run')).toBeDisabled();
  });

  describe('with blocks that can be skipped', () => {
    beforeEach(() => {
      const [configuration] = answer.configurations;
      const [sensor, denoise] = configuration.blocks;
      const described = { ...answer, configurations: [{ ...configuration,
        blocks: [sensor, { ...denoise, bypass: 'denoise.bypass' }],
        params: [...configuration.params, { key: 'denoise.bypass', type: 'Bool', value: false }, { key: 'stop', type: 'String', value: '', stop: true }],
      }] };
      vi.spyOn(globalThis, 'fetch').mockImplementation((url, options) => {
        if (String(url).includes('/tests/params')) return json(described);
        if (options?.method === 'POST' && String(url).includes('/batch')) started.push(JSON.parse(options.body));
        return json({});
      });
    });
    const shaded = () => [...document.querySelectorAll('[data-block][data-off]')].map(row => row.dataset.block);

    it('stops the run after a block, like a breakpoint', async () => {
      show(commit_with());
      fireEvent.click(await screen.findByRole('button', { name: 'Stop after sensor' }));
      expect(shaded()).toEqual(['denoise']);
      fireEvent.click(screen.getByTestId('simulation-run'));
      await waitFor(() => expect(started).toHaveLength(1));
      expect(started[0].tuning_search.parameter_search).toMatchObject({ stop: ['sensor'] });
      fireEvent.click(screen.getByRole('button', { name: 'Stop after sensor' }));
      expect(shaded()).toEqual([]);
    });

    it('bypasses a block', async () => {
      show(commit_with());
      fireEvent.click(await screen.findByRole('button', { name: 'Bypass denoise' }));
      expect(shaded()).toEqual(['denoise']);
      expect(screen.getByRole('button', { name: 'Bypass denoise' })).toHaveAttribute('aria-pressed', 'true');
    });

    it("shows how far the run went, compared with the original's own image", async () => {
      show(commit_with(simulated(21, { stop: 'sensor' }, { metrics: {} })));
      fireEvent.click(await screen.findByTestId('simulation-history'));
      fireEvent.click(within(await screen.findByRole('menu')).getByText('Run 1'));
      fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
      expect(screen.getAllByTestId('image').map(i => i.textContent)).toEqual(['raw.png 21', 'raw.png 21 vs main.png 11']);
      expect(screen.getByText('Run 1: up to sensor')).toBeInTheDocument();
    });
  });

  it('marks where streams come from and go', async () => {
    show(commit_with());
    fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
    const [written, read] = screen.getAllByRole('button', { name: 'raw' });
    const links = () => [written.dataset.link, read.dataset.link];
    // the block selected: its input, and the output it comes from
    expect(links()).toEqual(['from', 'input']);
    // they stay under the pointer
    fireEvent.pointerEnter(written);
    expect(links()).toEqual(['from', 'input']);
    fireEvent.pointerLeave(written);
    // an output nothing reads
    const main = screen.getAllByRole('button', { name: 'main' })[0];
    fireEvent.pointerEnter(main);
    expect(main).toHaveAttribute('data-pointed');
    fireEvent.pointerLeave(main);
    // a click on a stream selects its block: then, where its output goes
    fireEvent.click(written);
    expect(screen.getByRole('button', { name: 'sensor' })).toHaveAttribute('aria-pressed', 'true');
    expect(links()).toEqual([undefined, undefined]);
    fireEvent.pointerEnter(written);
    expect([written.dataset.pointed, read.dataset.pointed]).toEqual(['true', 'true']);
    // from its other end too
    fireEvent.pointerLeave(written);
    fireEvent.pointerEnter(read);
    expect([written.dataset.pointed, read.dataset.pointed]).toEqual(['true', 'true']);
  });

  it('opens its simulations from the history, compared with the original', async () => {
    show(commit_with(simulated(21, { 'denoise.radius': 5 }), simulated(22, { 'denoise.radius': 3, 'denoise.strength': 1 })));
    fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
    fireEvent.click(screen.getByTestId('simulation-history'));
    const menu = await screen.findByRole('menu');
    expect(within(menu).getAllByRole('menuitem').map(item => item.textContent)).toEqual(['Run 2strength 1', 'Run 1radius 5', 'Original run']);
    fireEvent.click(within(menu).getByText('Run 1'));
    await waitFor(() => expect(screen.getAllByTestId('image')[1]).toHaveTextContent('main.png 21 vs main.png 11'));
    expect(screen.getByLabelText('radius')).toHaveValue('5');
    expect(new URLSearchParams(history.location.search).get('simulated')).toBe(String(run_ref(simulated(21, {}))));
  });

  it("shows the run's images full screen over the simulation, and goes back to it as it was", async () => {
    show(commit_with());
    fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
    fireEvent.click(screen.getByRole('button', { name: 'Images full screen' }));
    // one viewer at a time: the simulation is behind, with what was selected
    const page = screen.getByTestId('simulation-images-full');
    expect(within(page).getByRole('heading', { name: 'Images' })).toBeInTheDocument();
    expect(screen.getAllByTestId('image').every(image => page.contains(image))).toBe(true);
    expect(screen.getByTestId('simulation')).toHaveAttribute('inert');
    fireEvent.click(within(page).getByRole('button', { name: 'Back to the simulation' }));
    expect(screen.queryByTestId('simulation-images-full')).not.toBeInTheDocument();
    expect(screen.getByTestId('simulation')).not.toHaveAttribute('inert');
    expect(document.documentElement).toHaveAttribute('data-sim-palette');
    expect(document.documentElement).toHaveAttribute('data-sim-look');
    expect(screen.getAllByTestId('image').at(-1)).toHaveTextContent('main.png 11');
  });

  it("shows the run's images in their own window, until it closes", async () => {
    const other = { closed: false };
    vi.spyOn(window, 'open').mockReturnValue(other);
    show(commit_with());
    fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open the images in their own window' }));
    expect(screen.queryByTestId('image')).not.toBeInTheDocument();
    const url = new URL(window.open.mock.calls[0][0], 'http://localhost');
    const id = url.searchParams.get('images_window');
    expect(url.searchParams.get('simulation')).toBe(String(run_ref(run)));

    // the window: it asks what to show, and what people pick there comes back
    const channel = new BroadcastChannel(`qaboard-simulation-images-${id}`);
    const views = [];
    channel.addEventListener('message', ({ data }) => { if (data.type === 'view') views.push(JSON.parse(data.text)); });
    try {
      channel.postMessage({ type: 'here' });
      await waitFor(() => expect(views.at(-1)).toMatchObject({ label: 'original', output: { id: 11 }, original: null, images: { input: { file: 'raw.png' }, output: { file: 'main.png' } } }));
      channel.postMessage({ type: 'gone' });
      await waitFor(() => expect(screen.getAllByTestId('image').at(-1)).toHaveTextContent('main.png 11'));
    } finally {
      channel.close();
    }
  });

  it('is only the images in their window, that the simulation chooses', async () => {
    const channel = new BroadcastChannel('qaboard-simulation-images-w1');
    const said = [];
    channel.addEventListener('message', ({ data }) => said.push(data));
    try {
      act(() => history.replace(`${history.location.pathname}${history.location.search}&images_window=w1`));
      show(commit_with());
      expect(screen.getByText('Waiting for the simulation…')).toBeInTheDocument();
      expect(screen.queryByTestId('simulation')).not.toBeInTheDocument();
      await waitFor(() => expect(said).toEqual([{ type: 'here' }]));
      const view = { output: simulated(21, {}), original: run, label: 'Run 1', controls: {}, images: { input: null, output: { name: 'main', file: 'main.png' }, until: 'denoise' }, original_images: { input: null, output: { name: 'rgb', file: 'rgb.png' }, until: null } };
      channel.postMessage({ type: 'view', text: JSON.stringify(view) });
      expect(await screen.findByTestId('image')).toHaveTextContent('main.png 21 vs rgb.png 11');
      expect(document.title).toBe('Images · Run 1');
      expect(screen.getByText('Run 1: up to denoise')).toBeInTheDocument();
      // the simulation decides what shows
      channel.postMessage({ type: 'view', text: JSON.stringify({ ...view, output: run, original: null, label: 'original', images: view.original_images }) });
      await waitFor(() => expect(screen.getByTestId('image')).toHaveTextContent('rgb.png 11'));
    } finally {
      channel.close();
    }
  });

  it("shows the input in the images' window large, small or closed, and selects the image people click", async () => {
    const channel = new BroadcastChannel('qaboard-simulation-images-w2');
    try {
      act(() => history.replace(`${history.location.pathname}${history.location.search}&images_window=w2`));
      show(commit_with());
      const view = { output: simulated(21, {}), original: run, label: 'Run 1', controls: {}, images: { input: { name: 'raw', file: 'raw.png' }, output: { name: 'main', file: 'main.png' }, until: null }, original_images: { input: null, output: { name: 'main', file: 'main.png' }, until: null } };
      await act(async () => { channel.postMessage({ type: 'view', text: JSON.stringify(view) }); });
      const input = await screen.findByRole('region', { name: 'Input of Run 1' });
      const output = screen.getByRole('region', { name: 'Output of Run 1' });
      // the input is the run's alone
      expect((await within(input).findByTestId('image')).textContent).not.toContain('vs');
      expect(output).toHaveAttribute('data-selected');
      // resizing it doesn't select it
      fireEvent.pointerDown(screen.getByRole('button', { name: 'Make the input small' }));
      expect(output).toHaveAttribute('data-selected');
      fireEvent.pointerDown(within(input).getByTestId('image'));
      expect(input).toHaveAttribute('data-selected');
      expect(output).not.toHaveAttribute('data-selected');
      fireEvent.click(screen.getByRole('button', { name: 'Make the input small' }));
      fireEvent.click(screen.getByRole('button', { name: 'Fold the input to the side' }));
      expect(input).not.toBeInTheDocument();
      // the tools are for an image that shows
      expect(output).toHaveAttribute('data-selected');
      fireEvent.click(screen.getByRole('button', { name: 'Input' }));
      fireEvent.click(screen.getByRole('button', { name: 'Make the input large' }));
      expect(screen.getByRole('button', { name: 'Make the input small' })).toBeInTheDocument();
    } finally {
      channel.close();
    }
  });

  it('folds the input in its title', async () => {
    show(commit_with());
    fireEvent.click(await screen.findByRole('button', { name: 'denoise' }));
    const input = await screen.findByRole('region', { name: 'Input of original' });
    fireEvent.click(screen.getByRole('button', { name: 'Hide the input' }));
    expect(input).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Output of original' })).toHaveAttribute('data-selected');
    fireEvent.click(screen.getByRole('button', { name: 'Show the input' }));
    expect(screen.getByRole('region', { name: 'Input of original' })).toBeInTheDocument();
  });

  it('has thin rows, or shows everything', async () => {
    show(commit_with());
    const table = await screen.findByRole('table', { name: 'Blocks' });
    expect(table).not.toHaveAttribute('data-thin');
    fireEvent.click(screen.getByRole('button', { name: 'Thin rows' }));
    expect(table).toHaveAttribute('data-thin');
    fireEvent.click(screen.getByRole('button', { name: 'Show everything' }));
    expect(table).not.toHaveAttribute('data-thin');
  });

  it('keeps the output alone while the tools are the input\'s', async () => {
    usePrefsStore.setState({ simulationOutputAlone: true });
    show(commit_with());
    const input = await screen.findByRole('region', { name: 'Input of original' });
    fireEvent.pointerDown(input);
    expect(input).toHaveAttribute('data-selected');
    expect(within(screen.getByRole('region', { name: 'Output of original' })).getByTestId('image')).toHaveAttribute('data-alone', 'true');
    usePrefsStore.setState({ simulationOutputAlone: false });
  });

  it('takes the whole screen, until people leave it', async () => {
    const page = document.documentElement;
    let shown = null;
    const change = element => { shown = element; document.dispatchEvent(new Event('fullscreenchange')); return Promise.resolve(); };
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => shown });
    page.requestFullscreen = vi.fn(() => change(page));
    document.exitFullscreen = vi.fn(() => change(null));
    try {
      show(commit_with());
      const simulation = screen.getByTestId('simulation');
      fireEvent.click(screen.getByRole('button', { name: 'Full screen' }));
      expect(simulation).toHaveAttribute('data-full-screen');
      // an image goes full screen, and comes back
      act(() => { change(simulation); change(page); });
      fireEvent.click(screen.getByRole('button', { name: 'Exit full screen' }));
      expect(simulation).not.toHaveAttribute('data-full-screen');
      expect(document.exitFullscreen).toHaveBeenCalledTimes(1);
      // with Esc
      fireEvent.click(screen.getByRole('button', { name: 'Full screen' }));
      act(() => { change(null); });
      expect(screen.getByRole('button', { name: 'Full screen' })).toBeInTheDocument();
    } finally {
      delete document.fullscreenElement;
      delete document.exitFullscreen;
      delete page.requestFullscreen;
    }
  });

  it('takes the colors people pick, and gives the page its own back', () => {
    const { unmount } = show(commit_with());
    expect(document.documentElement).toHaveAttribute('data-sim-palette', 'blue');
    fireEvent.click(screen.getByRole('button', { name: 'Pink' }));
    expect(document.documentElement).toHaveAttribute('data-sim-palette', 'pink');
    expect(screen.getByRole('button', { name: 'Pink' })).toHaveAttribute('aria-pressed', 'true');
    const page = document.documentElement;
    expect(page).toHaveAttribute('data-sim-look', 'aged');
    fireEvent.click(screen.getByRole('button', { name: 'Clean look' }));
    expect(page).toHaveAttribute('data-sim-look', 'clean');
    fireEvent.click(screen.getByRole('button', { name: 'Grey look' }));
    expect(page).toHaveAttribute('data-sim-look', 'aged');
    fireEvent.click(screen.getByRole('button', { name: 'Night' }));
    // both looks, at night too
    fireEvent.click(screen.getByRole('button', { name: 'Clean look' }));
    expect(page).toHaveAttribute('data-sim-look', 'clean');
    expect(usePrefsStore.getState().theme).toBe('dark');
    expect(screen.getByRole('button', { name: 'Night' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Day' })).toHaveAttribute('aria-pressed', 'false');
    unmount();
    expect(document.documentElement).not.toHaveAttribute('data-sim-palette');
    expect(document.documentElement).not.toHaveAttribute('data-sim-look');
  });

  it('has a header about the run, not about its group of runs', () => {
    const commit = { ...commit_with(), message: 'Less noise\n\nmore about it' };
    renderWithProviders(<HistoryRouter history={history}><ComparisonContext.Provider value={{ new_commit: commit, selected: {} }}><RunHeader/></ComparisonContext.Provider></HistoryRouter>);
    const header = within(screen.getByRole('region', { name: 'The run simulated' }));
    expect(header.getByTestId('simulation-commit')).toHaveTextContent('Less noise abcdef1');
    expect(header.getByTestId('simulation-run-picker')).toHaveTextContent('night/street.txt base.yaml, denoise.radius=3');
    expect(header.queryByText('default')).not.toBeInTheDocument();
    fireEvent.click(header.getByRole('button', { name: 'All runs' }));
    const query = new URLSearchParams(window.location.search);
    expect([query.get('selected_views'), query.get('simulation')]).not.toContain('simulation');
    expect(query.has('simulation')).toBe(false);
  });

  it("has the page's Feedback button beside the copy button, when the page offers one", async () => {
    const open_feedback = vi.fn();
    const header = <HistoryRouter history={history}><ComparisonContext.Provider value={{ new_commit: commit_with(), selected: {} }}><RunHeader/></ComparisonContext.Provider></HistoryRouter>;
    renderWithProviders(<FeedbackContext.Provider value={{ open: open_feedback, isOpen: false, offered: true }}>{header}</FeedbackContext.Provider>);
    fireEvent.click(screen.getByRole('button', { name: 'Send feedback' }));
    expect(open_feedback).toHaveBeenCalledWith('simulation');
    cleanup();
    renderWithProviders(header);
    expect(screen.queryByRole('button', { name: 'Send feedback' })).not.toBeInTheDocument();
  });

  it('colors the copy button for a second after a click', async () => {
    renderWithProviders(<HistoryRouter history={history}><ComparisonContext.Provider value={{ new_commit: commit_with(), selected: {} }}><RunHeader/></ComparisonContext.Provider></HistoryRouter>);
    const button = screen.getByRole('button', { name: 'Copy a link to this page' });
    expect(button).not.toHaveAttribute('data-clicked');
    fireEvent.click(button);
    expect(button).toHaveAttribute('data-clicked');
    await waitFor(() => expect(button).not.toHaveAttribute('data-clicked'), { timeout: 2000 });
  });

  it('goes to another run, and to the same run of another commit', async () => {
    const other = { ...run, id: 12, test_input_path: 'night/park.txt' };
    const commit = { ...commit_with(), branch: 'main', message: 'Less noise' };
    commit.batches.default.outputs[12] = other;
    const batches = { default: { valid_outputs: 1, outputs: { 51: { ...run, id: 51 } } } };
    const older = { id: 'fedcba98', message: 'Before', branch: 'main', batches };
    fetch.mockImplementation(url => json(String(url).includes('/project/branches') ? ['origin/main', 'origin/feat/new'] : String(url).includes('/commits/feat') ? [{ id: 'aaaa1111', batches: {} }, older] : String(url).includes('/commits/') ? [{ ...commit, batches }, older] : String(url).includes('/commit/fedcba98') ? older : {}));
    renderWithProviders(<HistoryRouter history={history}><RouteMatch match={{ path: route_paths.commit, params: { project_id: 'p', name: 'abcdef12' } }}>
      <ComparisonContext.Provider value={{ new_commit: commit, selected: {} }}><RunHeader/></ComparisonContext.Provider>
    </RouteMatch></HistoryRouter>);
    const simulation = () => new URLSearchParams(history.location.search).get('simulation');
    fireEvent.click(screen.getByTestId('simulation-commit'));
    fireEvent.click(await screen.findByRole('menuitem', { name: /Before/ }));
    await waitFor(() => expect(history.location.pathname).toBe('/p/commit/fedcba98'));
    expect(simulation()).toBe('51');
    act(() => history.replace(`/p/commit/abcdef12?selected_views=simulation&simulation=${run_ref(run)}`));
    // a branch: its latest commit that has runs
    fireEvent.click(screen.getByTestId('simulation-branch'));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'feat/new' }));
    await waitFor(() => expect(history.location.pathname).toBe('/p/commit/fedcba98'));
    expect(simulation()).toBe('51');
    act(() => history.replace(`/p/commit/abcdef12?selected_views=simulation&simulation=${run_ref(run)}`));
    fireEvent.click(screen.getByTestId('simulation-run-picker'));
    fireEvent.click(await screen.findByRole('menuitem', { name: /park/ }));
    expect(simulation()).toBe('12');
  });

  it('says when the run is not on the commit', () => {
    history.replace('/p/commit/abcdef12?selected_views=simulation&simulation=nope');
    show(commit_with());
    expect(screen.getByText('This run is not on this commit')).toBeInTheDocument();
  });
});
