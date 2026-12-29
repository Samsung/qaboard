/**
 * The chart of a metric over commits (Trends page): its x axis, its tests' legend, and the commit a point previews.
 * Run with: cd webapp && npm test -- CommitsEvolution
 */
import { act, fireEvent, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import CommitsEvolution from '../CommitsEvolution';
import { renderWithProviders } from '../../test-utils';

// the chart's props, to hover and click its points
const plot = vi.hoisted(() => ({ props: null }));
vi.mock('../../components/Plot', () => ({ default: props => { plot.props = props; return <div data-testid="plot"/>; } }));
vi.mock('../../viewers/OutputCard', () => ({ OutputCard: ({ output_new, output_ref }) => <div data-testid="output-card">{output_new.id} vs {output_ref?.id ?? 'nothing'}</div> }));
// the point of a commit on a line
const point = (curve, commit_id) => ({ points: [{ curveNumber: curve, pointNumber: plot.props.data[curve].customdata.findIndex((_, i) => plot.props.data[curve].text[i].startsWith(commit_id.slice(0, 7))) }] });

const output = (id, test_input_path, psnr) => ({
  id, test_input_path, configurations: ['base'], configurations_str: '["base"]', is_pending: false, is_failed: false, metrics: { psnr },
});
const commit = (id, date, tests, base = 0) => ({
  id, message: id, authored_datetime: date,
  batches: { default: { label: 'default', outputs: Object.fromEntries(Array.from({ length: tests }, (_, i) => [i, output(base + i, `input-${i}.jpg`, 40 + i)])) } },
});
const project_data = { data: { qatools_metrics: { available_metrics: { psnr: { key: 'psnr', label: 'PSNR', suffix: ' dB', scale: 1, target: 41 } }, main_metrics: ['psnr'] } } };

const commits = tests => [commit('cccccccc3', '2026-12-09T10:00:00Z', tests, 200), commit('bbbbbbbb2', '2026-12-08T10:00:00Z', tests, 100), commit('aaaaaaaa1', '2026-12-07T10:00:00Z', tests, 1)];
const renderChart = (tests, onSelect, url = '/p/trends') => renderWithProviders(
  <MemoryRouter initialEntries={[url]}>
    <CommitsEvolution
      project="p"
      project_data={project_data}
      commits={commits(tests)}
      onSelect={onSelect}
      shown_batches={['default']}
      per_output_granularity
      default_breakdown_per_test={true}
    />
  </MemoryRouter>,
  { siteConfig: {} },
);

describe('a metric over commits, a line per test', () => {
  it('names the lines, the highest first, and the others on demand', async () => {
    renderChart(11);
    const legend = await screen.findByRole('list', { name: 'Tests' });
    const items = () => [...legend.querySelectorAll('li')].map(li => li.textContent);
    expect(items()[0]).toBe('input-10.jpg (base)');
    expect(items()).toHaveLength(9);
    fireEvent.click(screen.getByRole('button', { name: '3 more' }));
    expect(items()).toContain('input-0.jpg (base)');
  });

  it('says what hovering and clicking a point do', async () => {
    renderChart(2);
    expect(await screen.findByText(/Hover a point to see that test's visualizations/)).toBeInTheDocument();
  });

  it('names the metric of the link, also one the project does not list', async () => {
    renderChart(1, undefined, '/p/trends?selected_metric=ssim');
    expect(await screen.findByRole('combobox', { name: 'Metric' })).toHaveDisplayValue('ssim');
  });

  it('puts the commits in order, labeled by day', async () => {
    renderChart(1);
    await screen.findByTestId('plot');
    expect(plot.props.data[0].x).toEqual([2, 1, 0]);
    expect(plot.props.layout.xaxis.ticktext).toEqual(['Dec 7', 'Dec 8', 'Dec 9']);
  });

  it('shows the hovered commit compared with the one before, then with the one clicked', async () => {
    const onSelect = vi.fn();
    renderChart(2, onSelect);
    await screen.findByTestId('plot');
    act(() => plot.props.onHover(point(0, 'cccccccc3')));
    expect(screen.getByText('cccccc3', { exact: false })).toBeInTheDocument();
    expect(screen.getByText('compared with')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open this commit \(compared with bbbbbbb\)/ })).toHaveAttribute('href', '/p/commit/cccccccc3?reference=bbbbbbbb2');
    expect(screen.getByTestId('output-card')).toHaveTextContent('200 vs 100');
    // the oldest has nothing before it
    act(() => plot.props.onHover(point(0, 'aaaaaaaa1')));
    expect(screen.getByText(/nothing before it to compare with/)).toBeInTheDocument();
    // a click: the others are compared with that commit, until people stop it
    act(() => plot.props.onClick(point(0, 'aaaaaaaa1')));
    expect(onSelect).toHaveBeenLastCalledWith({ new_commit_id: 'aaaaaaaa1', ref_commit_id: 'aaaaaaaa1' });
    act(() => plot.props.onHover(point(0, 'cccccccc3')));
    expect(screen.getByTestId('output-card')).toHaveTextContent('200 vs 1');
    fireEvent.click(screen.getByRole('button', { name: 'Stop comparing with aaaaaaa' }));
    act(() => plot.props.onHover(point(0, 'cccccccc3')));
    expect(screen.getByTestId('output-card')).toHaveTextContent('200 vs 100');
  });
});

describe("a branch's chart: a metric over its commits, aggregated", () => {
  const available_metrics = { p99: { key: 'p99', label: 'p99 latency', suffix: ' ms', scale: 1000, smaller_is_better: true } };
  // in seconds, oldest first
  const renderBranch = (values, definition = {}, search = '', batch = {}) => renderWithProviders(
    <MemoryRouter initialEntries={[`/p/commits/main${search}`]}>
      <CommitsEvolution
        project="p"
        project_data={{ data: { qatools_metrics: { available_metrics: { p99: { ...available_metrics.p99, ...definition } }, main_metrics: ['p99'] } } }}
        commits={values.map((p99, i) => ({
          id: `${i}`.padStart(9, 'c'), message: `commit ${i}`, authored_datetime: new Date(Date.UTC(2026, 10, 1 + i)).toISOString(),
          batches: { default: { label: 'default', outputs: {}, aggregated_metrics: { p99_median: p99, p99_average: p99 }, ...batch } },
        })).reverse()}
        shown_batches={['default']}
      />
    </MemoryRouter>,
    { siteConfig: {} },
  );
  const steady = Array.from({ length: 30 }, (_, i) => 0.003 + (i % 5) * 0.0004);
  const yaxis = () => plot.props.layout.yaxis;

  it('shows values in their unit', async () => {
    renderBranch([0.004, 0.005]);
    await screen.findByTestId('plot');
    expect(plot.props.data[0].y).toEqual([5, 4]);
    expect(yaxis()).toMatchObject({ ticksuffix: ' ms', type: 'linear' });
    expect(yaxis().range).toBeUndefined();
  });

  it('shows a target of 0', async () => {
    renderBranch([0.004, 0.005], { target: 0 }, '?relative=false');
    await screen.findByTestId('plot');
    expect(JSON.stringify(plot.props.layout.shapes)).toContain('"y0":0');
  });

  it("shows the target: relative, on by default, is about the tests' lines, which don't have it", async () => {
    const { unmount } = renderBranch([0.004, 0.005], { target: 0.003 });
    await screen.findByTestId('plot');
    expect(plot.props.layout.shapes).toEqual([expect.objectContaining({ y0: 3, y1: 3 })]);
    unmount();
    // a line per test
    const tests = renderChart(1);
    await screen.findByTestId('plot');
    expect(plot.props.layout.shapes).toEqual([expect.objectContaining({ y0: 41 })]);
    tests.unmount();
    renderChart(1, undefined, '/p/trends?relative=true');
    await screen.findByTestId('plot');
    expect(plot.props.data[0].y).toEqual([100, 100, 100]);
    expect(plot.props.layout.shapes).toEqual([]);
  });

  it("doesn't flatten the values for a target far from them: it says where it is", async () => {
    // plotly's range has room for the shapes
    const { unmount } = renderBranch([1.18, 1.24, 1.2], { target: 0.01 });
    expect(await screen.findByText('The target, 10 ms, is off the chart')).toBeInTheDocument();
    expect(plot.props.layout.shapes).toEqual([]);
    unmount();
    // the first commits' extreme values don't make room for it
    const early = renderBranch([1.24, 0.9, ...steady], { target: 1 });
    expect(await screen.findByText('The target, 1,000 ms, is off the chart')).toBeInTheDocument();
    expect(yaxis().range[1]).toBeCloseTo(4.76);
    // unless they are shown
    fireEvent.click(screen.getByRole('button', { name: 'Show them' }));
    expect(plot.props.layout.shapes).toEqual([expect.objectContaining({ y0: 1000 })]);
    early.unmount();
    // values that don't change have nothing to flatten
    renderBranch([1.2, 1.2], { target: 0.01 });
    await screen.findByTestId('plot');
    expect(plot.props.layout.shapes).toEqual([expect.objectContaining({ y0: 10 })]);
  });

  it("keeps the first commits' extreme values out of its scale, says so, and shows them on demand", async () => {
    renderBranch([1.24, 0.9, ...steady]);
    expect(await screen.findByText(/2 of the first commits are off the chart, up to 1,240 ms/)).toBeInTheDocument();
    expect(yaxis().range[1]).toBeCloseTo(4.76);
    fireEvent.click(screen.getByRole('button', { name: 'Show them' }));
    expect(yaxis().range).toBeUndefined();
    fireEvent.click(screen.getByRole('button', { name: 'Zoom on the others' }));
    expect(yaxis().range[1]).toBeCloseTo(4.76);
  });

  it('says when the server left the metric out, not that no commit has it', async () => {
    renderBranch([0.004, 0.005], {}, '', { aggregated_metrics: { loss_average: 1 }, metrics_not_aggregated: ['p99'] });
    expect(await screen.findByText(/QA-Board only sums up the project's first metrics here/)).toBeInTheDocument();
    expect(screen.queryByText(/No commit in this range has/)).not.toBeInTheDocument();
    expect(screen.queryByTestId('plot')).not.toBeInTheDocument();
  });

  it('shows a recent spike in full', async () => {
    renderBranch([...steady, 1.24, 0.004]);
    await screen.findByTestId('plot');
    expect(yaxis().range).toBeUndefined();
    expect(screen.queryByText(/off the chart/)).not.toBeInTheDocument();
  });
});
