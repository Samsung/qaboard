/**
 * The Tuning analysis view of batches that weren't tuned automatically: a grid, values tried by hand, or nothing yet.
 * Run with: cd webapp && npm test -- TuningAnalysis
 */
import { screen, fireEvent, within, act } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import TuningAnalysis from '../TuningAnalysis';
import TuningBanner from '../TuningBanner';
import { parse } from '../optimize_config';
import { history } from '../../../router';
import { renderWithProviders } from '../../../test-utils';
import { usePrefsStore } from '../../../stores/prefs';

const plots = [];
vi.mock('../../Plot', () => ({ default: ({ data, layout }) => { plots.push({ data, layout }); return <div data-testid="plot"/>; } }));
const parallel = [];
vi.mock('../ParallelCoordinatesPlot', () => ({ default: props => {
  parallel.push(props);
  return <button type="button" aria-label="Filter" data-testid="parallel" onClick={() => props.onSelectionChange([props.rows[0].id])}/>;
} }));

let next_id = 1;
const run = (input, params, metrics, extra = {}) => ({ id: next_id++, test_input_path: input, configurations: ['base'], params, metrics, ...extra });
// 4 strengths on 3 images: the noise drops with the strength, the sharpness too; chart.png prefers a low strength
const grid = (metrics = true) => [0.5, 1, 2, 4].flatMap(strength => ['chart.png', 'night.png', 'face.png'].map(input => run(
  input, { denoise: { strength } },
  metrics ? { noise: 10 / strength + (input === 'chart.png' ? strength * 4 : 0), sharpness: 1 - strength / 10 } : {},
)));
const as_batch = (outputs, label = 'tune-denoise') => ({
  label, data: {},
  outputs: Object.fromEntries(outputs.map(o => [o.id, o])),
  filtered: { outputs: outputs.map(o => String(o.id)) },
});
const available_metrics = {
  noise: { key: 'noise', label: 'Noise', short_label: 'noise', scale: 1, suffix: '', smaller_is_better: true },
  sharpness: { key: 'sharpness', label: 'Sharpness', short_label: 'sharp', scale: 1, suffix: '', smaller_is_better: null },
};

const show = (batch, props = {}) => renderWithProviders(<HistoryRouter history={history}>
  <TuningAnalysis batch={batch} project="isp/denoise" commit_id="c0ffee" selected_metrics={['noise']} available_metrics={available_metrics} {...props}/>
</HistoryRouter>, { siteConfig: {} });

describe('TuningAnalysis', () => {
  beforeEach(() => {
    plots.length = 0;
    parallel.length = 0;
    usePrefsStore.setState({ tuning: {} });
    history.replace('/isp/denoise/commit/c0ffee?selected_views=optimization');
  });

  it('says which parameters are best, and what to do next', () => {
    show(as_batch(grid()));
    expect(screen.getByRole('heading', { name: /4 parameter sets compared/ })).toBeInTheDocument();
    expect(within(screen.getByTestId('tile-best')).getByText('7.67')).toBeInTheDocument();
    expect(within(screen.getByTestId('best-parameters')).getByText('2')).toBeInTheDocument();
    // the other images prefer a stronger denoising
    expect(screen.getByTestId('tile-wins')).toHaveTextContent('1 of 3 tests');
    expect(screen.getByTestId('insight-tests_disagree')).toHaveTextContent('night.png');
    expect(screen.getByTestId('test-by-test')).toBeInTheDocument();
    expect(screen.getByTestId('insight-automate')).toBeInTheDocument();
    // the parallel coordinates: the metrics, then the parameters, colored by the metric compared
    const { columns, rows, colorBy, marks } = parallel.at(-1);
    expect(columns.map(c => [c.key, c.group, c.better])).toEqual([
      ['metric:noise', 'Metrics', 'lower'], ['metric:sharpness', 'Metrics', undefined], ['param:denoise.strength', 'Parameters', undefined],
    ]);
    expect(rows).toHaveLength(4);
    expect(colorBy).toBe('metric:noise');
    expect(Object.values(marks)).toEqual([{ label: 'Best' }]);
  });

  it('runs the best parameters, and sets up a search from the ranges tried', () => {
    show(as_batch(grid()));
    fireEvent.click(screen.getByTestId('run-best'));
    let form = usePrefsStore.getState().tuning['isp/denoise'];
    expect(JSON.parse(form.parameter_search)).toEqual({ denoise: [{ strength: 2 }] });
    expect(form.experiment_name).toBe('tune-denoise-best');

    fireEvent.click(screen.getByTestId('search-automatically'));
    form = usePrefsStore.getState().tuning['isp/denoise'];
    expect(form.search_type).toBe('optimize');
    expect(parse(form.parameter_search_auto).config).toEqual({
      evaluations: 20,
      objective: { noise: 'min' },
      search_space: [{ Real: { name: 'denoise.strength', low: 0.5, high: 4 } }],
    });
    expect(new URLSearchParams(history.location.search).get('selected_views')).toBe('tuning');
  });

  it("runs the best parameters without the settings of the test they ran on", () => {
    const outputs = ['a.png', 'b.png'].flatMap((input, i) => [1, 2, 4].map(strength => {
      const annotation = { id: `${input}-0`, label: 'car' };
      return run(input, { roi: [i, i, 8, 8], crop_x: i + 1, annotation, denoise: { strength } }, { noise: 10 / strength }, { configurations: ['base', { annotation }] });
    }));
    show(as_batch(outputs));
    fireEvent.click(screen.getByTestId('run-best'));
    expect(JSON.parse(usePrefsStore.getState().tuning['isp/denoise'].parameter_search)).toEqual({ denoise: [{ strength: 4 }] });
    // the same from the table of parameter sets
    usePrefsStore.setState({ tuning: {} });
    fireEvent.click(within(screen.getByTestId('sets-table')).getAllByRole('button', { name: /Run/ })[0]);
    expect(usePrefsStore.getState().tuning['isp/denoise'].parameter_search).not.toMatch(/roi|crop|annotation/);
  });

  it('opens each test with sliders, at the best parameters', () => {
    show(as_batch(grid()));
    fireEvent.click(screen.getByRole('button', { name: 'See each test with sliders' }));
    const qs = new URLSearchParams(history.location.search);
    expect(qs.get('selected_views')).toBe('visualizations');
    expect(qs.get('by_parameters')).toBe('1');
    expect(JSON.parse(qs.get('parameters'))).toEqual({ 'denoise.strength': 2 });
  });

  it("asks which way is better when the project doesn't say", async () => {
    history.replace('/isp/denoise/commit/c0ffee?selected_views=optimization&selected_metric=sharpness');
    show(as_batch(grid()));
    expect(screen.getByTestId('tuning-goal')).toHaveTextContent('Is a higher or a lower Sharpness better?');
    expect(screen.queryByTestId('tile-best')).toBeNull();
    await act(async () => fireEvent.click(within(screen.getByTestId('tuning-goal')).getByRole('button', { name: 'Higher is better' })));
    expect(new URLSearchParams(history.location.search).get('goal')).toBe('max');
    expect(within(screen.getByTestId('tile-best')).getByText('0.95')).toBeInTheDocument();
  });

  it("follows the parallel coordinates' filters in the table", async () => {
    show(as_batch(grid()));
    expect(within(screen.getByTestId('sets-table')).getAllByRole('row')).toHaveLength(5);
    await act(async () => fireEvent.click(screen.getByTestId('parallel')));
    expect(within(screen.getByTestId('sets-table')).getAllByRole('row')).toHaveLength(2);
    expect(screen.getByTestId('sets-selection')).toHaveTextContent('1 kept');
  });

  it('gives a script to score the runs when they have no metrics', () => {
    show(as_batch(grid(false)));
    expect(screen.getByTestId('tuning-no-metrics')).toHaveTextContent('The runs have no metrics yet');
    expect(screen.getByTestId('metrics-script')).toHaveTextContent('run.log_metrics');
    expect(screen.getByTestId('metrics-script')).toHaveTextContent('/isp/denoise/commit/c0ffee?batch=tune-denoise');
  });

  it("says how to start when nothing was tuned, and points to the commit's tunings", async () => {
    const batch = as_batch([run('a.png', { x: 1 }, { noise: 1 }), run('b.png', { x: 1 }, { noise: 2 })], 'default');
    const commit = { batches: { default: batch, 'tune-denoise': as_batch(grid()) } };
    show(batch, { commit });
    expect(screen.getByTestId('tuning-get-started')).toHaveTextContent('use the same parameters');
    expect(screen.getByTestId('tuning-get-started')).toHaveTextContent('the runs have 1 metric');
    await act(async () => fireEvent.click(within(screen.getByTestId('other-tunings')).getByRole('button', { name: /tune-denoise/ })));
    expect(new URLSearchParams(history.location.search).get('batch')).toBe('tune-denoise');
    await act(async () => fireEvent.click(screen.getByTestId('start-automated')));
    expect(usePrefsStore.getState().tuning['isp/denoise'].search_type).toBe('optimize');
    expect(new URLSearchParams(history.location.search).get('selected_views')).toBe('tuning');
  });

  it("says when the runs differ only by what they run on", () => {
    show(as_batch([run('a.png', { crop: [0, 0, 8, 8] }, { noise: 1 }), run('a.png', { crop: [8, 0, 8, 8] }, { noise: 2 })]));
    expect(screen.getByTestId('tuning-get-started')).toHaveTextContent('differ only by what they run on');
    expect(screen.getByTestId('tuning-inputs')).toHaveTextContent('crop is part of the test, not a parameter to compare');
  });

  it('says when the runs differ only by the annotation they are about', () => {
    const on = id => ({ configurations: ['base', { annotation: { id } }] });
    show(as_batch([run('a.png', { annotation: { id: 1 } }, { noise: 1 }, on(1)), run('a.png', { annotation: { id: 2 } }, { noise: 2 }, on(2))]));
    expect(screen.getByTestId('tuning-inputs')).toHaveTextContent('annotation.id is part of the test, not a parameter to compare: they say which annotation each run is about');
  });

  it('never charts what the runs run on as parameters: regions, crops, the annotation of the test', () => {
    // each input has its own regions (a list, and its crop's corner as a number), and an annotation: only the strength was tuned
    const regions = { 'a.png': [[0, 0, 8, 8], [8, 0, 8, 8]], 'b.png': [[0, 4, 16, 16], [4, 4, 16, 16]] };
    const outputs = Object.entries(regions).flatMap(([input, rois]) => rois.flatMap((roi, r) => [1, 2, 4].map(strength => run(
      input, { roi, crop_x: roi[0] + 1, annotation: { id: `${input}-${r}`, label: r ? 'car' : 'person' }, strength }, { noise: 10 / strength + roi[0] },
      { configurations: ['base', { annotation: { id: `${input}-${r}`, label: r ? 'car' : 'person' } }] },
    ))));
    show(as_batch(outputs));
    expect(screen.getByRole('heading', { name: /3 parameter sets compared/ })).toBeInTheDocument();
    const { columns } = parallel.at(-1);
    expect(columns.filter(c => c.group === 'Parameters').map(c => c.key)).toEqual(['param:strength']);
    const headers = within(screen.getByTestId('sets-table')).getAllByRole('columnheader').map(h => h.textContent);
    expect(headers.filter(h => /roi|crop|annotation/.test(h))).toEqual([]);
    expect(within(screen.getByTestId('best-parameters')).queryByText(/roi|crop|annotation/)).toBeNull();
    expect(plots.flatMap(p => [p.layout?.xaxis?.title?.text, p.layout?.yaxis?.title?.text]).filter(t => /roi|crop|annotation/.test(t ?? ''))).toEqual([]);
  });

  it('shows long values by what tells them apart, the same in the table, the plots and the parallel coordinates', () => {
    const lut = k => `/mnt/luts/camera-A/2026-11/night/lut_v${k}/table.cube`;
    show(as_batch([1, 2, 3].flatMap(k => ['chart.png', 'night.png'].map(input => run(input, { lut: lut(k) }, { noise: k + (input === 'chart.png' ? 0 : 1), sharpness: 0.5 }))), 'tune-lut'));
    const table = within(screen.getByTestId('best-parameters'));
    expect(table.getByRole('cell', { name: '…/lut_v1/…' })).toHaveAttribute('title', lut(1));
    expect(table.getByText('…/lut_v3/…')).toBeInTheDocument();
    const { layout, data } = plots.find(p => p.layout.xaxis?.type === 'category');
    expect(layout.xaxis).toMatchObject({ tickvals: [lut(1), lut(2), lut(3)], ticktext: ['…/lut_v1/…', '…/lut_v2/…', '…/lut_v3/…'] });
    // the whole value in the hover
    expect(data[0].x).toContain(lut(2));
    const column = parallel.at(-1).columns.find(c => c.key === 'param:lut');
    expect(column.categoryLabels).toEqual({ [lut(1)]: '…/lut_v1/…', [lut(2)]: '…/lut_v2/…', [lut(3)]: '…/lut_v3/…' });
  });

  it('says when the filter hides what was tried', () => {
    const batch = as_batch(grid());
    show({ ...batch, filtered: { outputs: batch.filtered.outputs.slice(0, 3) } });
    expect(screen.getByTestId('tuning-get-started')).toHaveTextContent('The filter leaves a single parameter set');
  });
});

describe('TuningBanner', () => {
  it('points to the analysis from the results of a batch that tried several parameters', async () => {
    history.replace('/isp/denoise/commit/c0ffee');
    const { rerender } = renderWithProviders(<HistoryRouter history={history}><TuningBanner batch={as_batch(grid())}/></HistoryRouter>);
    expect(screen.getByTestId('tuning-banner')).toHaveTextContent('This batch tried 4 parameter sets of denoise.strength on 3 tests.');
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'See which is best' })));
    expect(new URLSearchParams(history.location.search).get('selected_views')).toBe('tuning-analysis');
    rerender(<HistoryRouter history={history}><TuningBanner batch={as_batch([run('a.png', { x: 1 }, {})])}/></HistoryRouter>);
    expect(screen.queryByTestId('tuning-banner')).toBeNull();
  });

  it('opens each test with sliders, from any view of the results', async () => {
    const qs = () => new URLSearchParams(history.location.search);
    history.replace('/isp/denoise/commit/c0ffee?selected_views=summary');
    const { rerender } = renderWithProviders(<HistoryRouter history={history}><TuningBanner batch={as_batch(grid())}/></HistoryRouter>);
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'See each test with sliders' })));
    expect(qs().get('selected_views')).toBe('visualizations');
    expect(qs().get('by_parameters')).toBe('1');
    // already there
    rerender(<HistoryRouter history={history}><TuningBanner batch={as_batch(grid())} on_cards/></HistoryRouter>);
    expect(screen.queryByTestId('by-parameters')).toBeNull();
    // on the Visualizations' cards of each run
    history.replace('/isp/denoise/commit/c0ffee?selected_views=visualizations');
    rerender(<HistoryRouter history={history}><TuningBanner batch={as_batch(grid())} on_cards/></HistoryRouter>);
    await act(async () => fireEvent.click(screen.getByTestId('by-parameters')));
    expect(qs().get('by_parameters')).toBe('1');
    // each input ran with its own exposure: no test to move a slider on
    history.replace('/isp/denoise/commit/c0ffee?selected_views=summary');
    rerender(<HistoryRouter history={history}><TuningBanner batch={as_batch([run('a.png', { exposure: 1 }, {}), run('b.png', { exposure: 2 }, {})])}/></HistoryRouter>);
    expect(screen.getByTestId('tuning-banner')).toBeInTheDocument();
    expect(screen.queryByTestId('by-parameters')).toBeNull();
  });
});
