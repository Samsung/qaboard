/**
 * The series of many runs on the same plots, in the Summary view: naming and coloring the runs, the traces, and the
 * component. Run with: cd webapp && npm test -- seriesComparison
 */
import { useEffect, useRef } from 'react';
import { act, fireEvent, screen, within } from '@testing-library/react';

import SeriesComparison from '../SeriesComparison';
import { RUN_COLORS, clean_comparison_choice, comparison_traces, hidden_runs, highlight_update, run_labels, run_params, run_style, run_styles, series_counts, toggle_run, varying_params } from '../series/comparison';
import { controls_changes, controls_defaults } from '../controls';
import { renderWithProviders } from '../../test-utils';

// Plotly doesn't run in jsdom: we only check what would be plotted. Like it, the plot keeps the traces it was given,
// changes them when restyled (a little later, like Plot.jsx), and tells us when it drew them or changed them (onUpdate)
const { restylePlot, restyled, on_update } = vi.hoisted(() => {
  const on_update = new Map();
  // the changes made, [element, change]
  const restyled = [];
  const restylePlot = (element, update) => Promise.resolve().then(() => {
    const change = typeof update === 'function' ? update() : update;
    if (!change) return;
    restyled.push([element, change]);
    element.data.forEach((trace, i) => {
      trace.opacity = change.opacity[i];
      trace.line.width = change['line.width'][i];
    });
    on_update.get(element.title)?.({}, element);
  });
  return { restylePlot, restyled, on_update };
});
// once the plots stop changing
const settled = () => act(() => new Promise(resolve => setTimeout(resolve, 20)));
let drawn = 0;
vi.mock('../../components/Plot', () => ({
  restylePlot,
  default: function Plot({ data, layout, onInitialized, onUpdate }) {
    const element = useRef(null);
    const title = layout.title.text;
    useEffect(() => {
      on_update.set(title, onUpdate);
      drawn += 1;
      const first = !element.current;
      element.current ??= {};
      Object.assign(element.current, { data, title });
      (first ? onInitialized : onUpdate)?.({}, element.current);
    });
    return <div
      data-testid="plot"
      data-title={title}
      data-hovermode={layout.hovermode}
      data-traces={data.map(t => `${t.name}|${t.line.color}|${t.line.dash}|${t.opacity}|${t.y.join(' ')}`).join(',')}
    />;
  },
}));

const run = (id, lr, extra = {}) => ({
  id, platform: 'linux', configurations: ['resnet50', { lr }], extra_parameters: {}, data: { sdk: {} },
  test_input_path: 'train/coco-mini', output_dir_url: `/s/run-${id}`, ...extra,
});
const summary = series => JSON.stringify({ format: 'qaboard-series', version: 1, started_at: 0, series });
const curve = (...value) => ({ points: value.length, step: value.map((_, i) => i), time: value.map((_, i) => 2 * i), value });


describe('naming and coloring runs', () => {
  const runs = [run(1, 0.1), run(2, 0.01), run(3, 0.01, { configurations: ['resnet50', 'augment', { lr: 0.01 }] })];

  it("reads a run's parameters from its configurations, tuning and what it reported", () => {
    expect(run_params({ configurations: ['base', { lr: 0.1, view: { show: [] } }], extra_parameters: { depth: 50 }, data: { params: { device: 'cuda' } } }))
      .toEqual({ lr: 0.1, depth: 50, device: 'cuda' });
  });

  it('finds the parameters that tell runs apart', () => {
    expect(varying_params(runs)).toEqual(['lr']);
    expect(varying_params([run(1, 0.1), run(2, 0.1)])).toEqual([]);
    // a parameter only some runs have
    expect(varying_params([run(1, 0.1), run(2, 0.1, { extra_parameters: { seed: 1 } })])).toEqual(['seed']);
  });

  it('names runs by what differs', () => {
    expect(run_labels(runs)).toEqual({ 1: 'lr=0.1', 2: 'lr=0.01', 3: 'augment · lr=0.01' });
    expect(run_labels([run(1, 0.1), run(2, 0.1, { test_input_path: 'train/full' })])).toEqual({ 1: 'train/coco-mini', 2: 'train/full' });
    // the same for all we show: their id tells them apart
    expect(run_labels([run(1, 0.1), run(2, 0.1)])).toEqual({ 1: 'train/coco-mini', 2: 'train/coco-mini · #2' });
  });

  it('gives each run a color, then dotted lines', () => {
    expect(run_styles(runs).styles[2]).toEqual({ color: RUN_COLORS[1], dash: 'solid' });
    expect(run_style(RUN_COLORS.length)).toEqual({ color: RUN_COLORS[0], dash: 'dot' });
  });

  it('or a color per value of a parameter', () => {
    const { styles, groups } = run_styles(runs, 'lr');
    expect(styles[2]).toBe(styles[3]);
    expect(styles[1].color).not.toBe(styles[2].color);
    expect(groups.map(group => [group.value, group.ids])).toEqual([['0.1', [1]], ['0.01', [2, 3]]]);
  });
});

describe('comparison_traces', () => {
  const options = { smoothing: 0, log: false, x: 'step' };
  const model = (...value) => ({ series: { loss: curve(...value) } });
  const runs = [
    { id: 1, label: 'lr=0.1', style: run_style(0), model: model(3, 2), ref_model: model(4, 3) },
    { id: 2, label: 'lr=0.01', style: run_style(1), model: model(5, 4) },
    { id: 3, label: 'no loss', style: run_style(2), model: { series: { lr: curve(1) } } },
  ];

  it('draws a line per run that logged the series, its reference dashed in the same color', () => {
    const traces = comparison_traces('loss', { runs, hidden: new Set(), options, reference_name: 'release' });
    expect(traces.map(t => [t.name, t.line.color, t.line.dash])).toEqual([
      ['lr=0.1 (release)', RUN_COLORS[0], 'dash'], ['lr=0.1', RUN_COLORS[0], 'solid'], ['lr=0.01', RUN_COLORS[1], 'solid'],
    ]);
  });

  it('leaves hidden runs out', () => {
    expect(comparison_traces('loss', { runs, hidden: new Set([1]), options }).map(t => t.name)).toEqual(['lr=0.01']);
  });

  it('says how the traces change when a run is highlighted, and back', () => {
    const traces = comparison_traces('loss', { runs, hidden: new Set(), options });
    // the run's reference and its own line stay, thicker; the other run fades
    expect(highlight_update(traces, 1)).toEqual({ opacity: [0.7, 1, 0.12], 'line.width': [1.5, 3, 2] });
    expect(highlight_update(traces, null)).toEqual({ opacity: traces.map(t => t.opacity), 'line.width': traces.map(t => t.line.width) });
  });

  it('counts the runs that logged each series', () => {
    expect(series_counts(runs.map(r => r.model))).toEqual({ loss: 2, lr: 1 });
  });
});

describe("the comparison's choices, in the address", () => {
  it('keeps what it knows of what the address says', () => {
    expect(clean_comparison_choice({ hidden: [1, '2', null], color_by: 'lr', with_reference: true, other: 1 })).toEqual({ hidden: [1, '2'], color_by: 'lr', with_reference: true });
    expect(clean_comparison_choice({ only: [], hidden: [3], color_by: '', with_reference: 'yes' })).toEqual({ only: [] });
    expect(clean_comparison_choice({ hidden: [] })).toEqual({});
    expect(clean_comparison_choice('lr')).toEqual({});
    expect(clean_comparison_choice(null)).toEqual({});
  });

  it('hides the runs hidden, or all but those shown: runs that show up later stay hidden', () => {
    expect([...hidden_runs({ hidden: [2] }, [1, 2, 3])]).toEqual([2]);
    expect([...hidden_runs({ only: [2] }, [1, 2, 3, 4])]).toEqual([1, 3, 4]);
    // ids from the address can be strings
    expect([...hidden_runs({ hidden: ['2'] }, [1, 2])]).toEqual([2]);
    expect([...hidden_runs({}, [1, 2])]).toEqual([]);
  });

  it('toggles a run the way people chose so far', () => {
    expect(toggle_run({ color_by: 'lr' }, 1)).toEqual({ color_by: 'lr', hidden: [1] });
    expect(toggle_run({ hidden: [1] }, 1)).toEqual({});
    expect(toggle_run({ only: [2] }, 1)).toEqual({ only: [2, 1] });
    expect(toggle_run({ only: [2] }, 2)).toEqual({ only: [] });
  });

  it('goes through the address and back', () => {
    const series_comparison = { only: [12, 13], color_by: 'lr', with_reference: true };
    const changes = controls_changes({ ...controls_defaults(null, ''), series_comparison }, controls_defaults(null, ''));
    expect(changes).toEqual({ series_comparison });
    const search = `?controls=${encodeURIComponent(JSON.stringify(changes))}`;
    expect(clean_comparison_choice(controls_defaults(null, search).series_comparison)).toEqual(series_comparison);
  });
});

describe('SeriesComparison', () => {
  const files = {
    '/s/run-1/series.json': summary({ 'train/loss': curve(3, 2, 1), lr: curve(0.1, 0.1), 'final/acc': curve(0.9) }),
    '/s/run-2/series.json': summary({ 'train/loss': curve(5, 4, 3) }),
    '/s/ref-1/series.json': summary({ 'train/loss': curve(6, 5, 4) }),
    // run 3 logged nothing: no file
  };
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(async url => {
      const path = new URL(String(url?.url ?? url), 'http://localhost').pathname;
      return path in files ? new Response(files[path]) : new Response('not found', { status: 404 });
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  const outputs = { 1: run(1, 0.1, { reference_id: 11 }), 2: run(2, 0.01), 3: run(3, 0.001), 4: { ...run(4, 1), data: {} } };
  const new_batch = { outputs, filtered: { outputs: [1, 2, 3, 4] } };
  const ref_batch = { outputs: { 11: { id: 11, output_dir_url: '/s/ref-1' } } };
  const render = props => renderWithProviders(<SeriesComparison new_batch={new_batch} ref_batch={ref_batch} labels={{ reference: 'release 1.4' }} {...props}/>);
  const plot = async title => (await screen.findAllByTestId('plot')).find(p => p.dataset.title.startsWith(title));
  const names = element => element.dataset.traces.split(',').filter(Boolean).map(trace => trace.split('|')[0]);

  it('plots the runs that logged series together, one color each', async () => {
    render();
    expect(names(await plot('train/loss'))).toEqual(['lr=0.1', 'lr=0.01']);
    expect((await plot('train/loss')).dataset.traces).toContain(`lr=0.01|${RUN_COLORS[1]}|solid|1|5 4 3`);
    // a series only some runs logged says so
    expect((await plot('lr')).dataset.title).toBe('lr (1 of 2 runs)');
    expect(screen.getByText(/^2 runs, 2 series/)).toBeInTheDocument();
    // one value isn't a curve
    expect(screen.getByText('(1 more logged once, not plotted)')).toBeInTheDocument();
    expect(await plot('final/acc')).toBeUndefined();
    // only runs started from code are asked for their series
    expect(fetch.mock.calls.map(([url]) => String(url?.url ?? url)).some(url => url.includes('run-4'))).toBe(false);
  });

  it('hides and shows runs from the legend', async () => {
    render();
    await plot('train/loss');
    fireEvent.click(screen.getByRole('button', { name: 'Hide lr=0.1' }));
    expect(names(await plot('train/loss'))).toEqual(['lr=0.01']);
    // the only run hidden shows again from its own row
    fireEvent.click(screen.getByRole('button', { name: 'Show lr=0.1' }));
    expect(names(await plot('train/loss'))).toEqual(['lr=0.1', 'lr=0.01']);
    fireEvent.click(screen.getByRole('button', { name: 'Hide lr=0.1' }));
    expect(screen.getByText(/^1 of 2 runs, 2 series/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show only lr=0.1' }));
    expect(names(await plot('train/loss'))).toEqual(['lr=0.1']);
    fireEvent.click(screen.getByRole('button', { name: 'Hide all' }));
    expect(names(await plot('train/loss'))).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(names(await plot('train/loss'))).toEqual(['lr=0.1', 'lr=0.01']);
  });

  it('highlights the run under the pointer without drawing the plots again', async () => {
    render();
    await plot('train/loss');
    await settled();
    restyled.length = 0;
    const drawn_before = drawn;
    fireEvent.mouseEnter(screen.getByRole('button', { name: 'Hide lr=0.01' }).parentElement);
    await settled();
    // each drawn plot is restyled: in train/loss, the first run fades and the second gets thicker
    const [element, update] = restyled.find(([element]) => element.title === 'train/loss');
    expect(element.data.map(t => t.name)).toEqual(['lr=0.1', 'lr=0.01']);
    expect(update).toEqual({ opacity: [0.12, 1], 'line.width': [2, 3] });
    fireEvent.mouseLeave(screen.getByRole('button', { name: 'Hide lr=0.01' }).parentElement);
    await settled();
    expect(restyled.at(-1)[1].opacity.every(o => o === 1)).toBe(true);
    expect(drawn).toBe(drawn_before);
  });

  it('restyles each plot once when the pointer crosses several runs, for the last one', async () => {
    render();
    await plot('train/loss');
    await settled();
    restyled.length = 0;
    const row = name => screen.getByRole('button', { name }).parentElement;
    fireEvent.mouseEnter(row('Hide lr=0.1'));
    fireEvent.mouseLeave(row('Hide lr=0.1'));
    fireEvent.mouseEnter(row('Hide lr=0.01'));
    await settled();
    // Plotly takes tens of milliseconds for each: plots that restyle each other again and again freeze the page
    expect(restyled.map(([element]) => element.title).sort()).toEqual(['lr (1 of 2 runs)', 'train/loss']);
    expect(restyled.find(([element]) => element.title === 'train/loss')[1].opacity).toEqual([0.12, 1]);
  });

  it('keeps the highlight when the plots are drawn again meanwhile, like when a live run logs more', async () => {
    render();
    await plot('train/loss');
    const row = name => screen.getByRole('button', { name }).parentElement;
    const last_opacity = () => restyled.findLast(([element]) => element.title === 'train/loss')[0].data.map(t => t.opacity);
    fireEvent.mouseEnter(row('Hide lr=0.01'));
    await settled();
    restyled.length = 0;
    fireEvent.click(screen.getByLabelText('Log scale'));
    await settled();
    expect(last_opacity()).toEqual([0.12, 1]);
    // the run is hidden under the pointer: the others don't stay faded
    fireEvent.click(screen.getByRole('button', { name: 'Hide lr=0.01' }));
    await settled();
    expect(last_opacity()).toEqual([1]);
  });

  it("adds the reference's runs on demand, dashed", async () => {
    render();
    await plot('train/loss');
    fireEvent.click(screen.getByLabelText("With release 1.4's runs, dashed"));
    await screen.findByTestId('series-comparison');
    await vi.waitFor(async () => expect(names(await plot('train/loss'))).toEqual(['lr=0.1 (release 1.4)', 'lr=0.1', 'lr=0.01']));
  });

  it('colors runs by a parameter, and shows a group alone', async () => {
    render();
    await plot('train/loss');
    fireEvent.change(screen.getByLabelText('Color the runs by'), { target: { value: 'lr' } });
    const legend = screen.getByRole('group', { name: 'Runs' });
    expect(within(legend).getByText('lr = 0.01')).toBeInTheDocument();
    fireEvent.click(within(legend).getByRole('button', { name: 'Show only lr = 0.01' }));
    expect(names(await plot('train/loss'))).toEqual(['lr=0.01']);
  });

  it('shares its options with the runs\' cards', async () => {
    const onControlsChange = vi.fn();
    render({ controls: { series: { x: 'time' } }, onControlsChange });
    await plot('train/loss');
    fireEvent.click(screen.getByLabelText('Log scale'));
    expect(onControlsChange).toHaveBeenLastCalledWith({ series: { x: 'time', log: true } });
  });

  it('keeps the runs hidden, the color and the reference in the address: a reload shows the same', async () => {
    const onControlsChange = vi.fn();
    const { rerender } = render({ controls: {}, onControlsChange });
    await plot('train/loss');
    fireEvent.click(screen.getByRole('button', { name: 'Hide lr=0.1' }));
    expect(onControlsChange).toHaveBeenLastCalledWith({ series_comparison: { hidden: [1] } });
    fireEvent.click(screen.getByRole('button', { name: 'Show only lr=0.1' }));
    expect(onControlsChange).toHaveBeenLastCalledWith({ series_comparison: { only: [1] } });
    fireEvent.change(screen.getByLabelText('Color the runs by'), { target: { value: 'lr' } });
    expect(onControlsChange).toHaveBeenLastCalledWith({ series_comparison: { color_by: 'lr' } });
    fireEvent.click(screen.getByLabelText("With release 1.4's runs, dashed"));
    expect(onControlsChange).toHaveBeenLastCalledWith({ series_comparison: { with_reference: true } });
    // what the address says
    const controls = { series_comparison: { only: [2], color_by: 'lr', with_reference: true } };
    rerender(<SeriesComparison new_batch={new_batch} ref_batch={ref_batch} labels={{ reference: 'release 1.4' }} controls={controls} onControlsChange={onControlsChange}/>);
    expect(names(await plot('train/loss'))).toEqual(['lr=0.01']);
    expect(screen.getByLabelText('Color the runs by')).toHaveValue('lr');
    expect(screen.getByLabelText("With release 1.4's runs, dashed")).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Show lr=0.1' }));
    expect(onControlsChange).toHaveBeenLastCalledWith({ series_comparison: { only: [2, 1], color_by: 'lr', with_reference: true } });
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(onControlsChange).toHaveBeenLastCalledWith({ series_comparison: { color_by: 'lr', with_reference: true } });
  });

  it('shows nothing when every series was logged once', async () => {
    files['/s/run-5/series.json'] = summary({ acc: curve(0.9) });
    const { container } = render({ new_batch: { outputs: { 5: run(5, 0.1) }, filtered: { outputs: [5] } } });
    await vi.waitFor(() => expect(container.querySelector('[aria-label="Loading the runs\' series"]')).toBeNull());
    expect(screen.queryByTestId('series-comparison')).toBeNull();
  });

  it('shows nothing for batches without runs that logged series', async () => {
    const { container } = render({ new_batch: { outputs: { 3: outputs[3], 4: outputs[4] }, filtered: { outputs: [3, 4] } } });
    await vi.waitFor(() => expect(container.querySelector('[aria-label="Loading the runs\' series"]')).toBeNull());
    expect(screen.queryByTestId('series-comparison')).toBeNull();
  });
});
