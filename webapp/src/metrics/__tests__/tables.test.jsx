/**
 * Tests for the tables and summaries of metrics.
 * Run with: cd webapp && npm test -- tables
 */
import { cleanup, screen, fireEvent, within } from '@testing-library/react';
import { Classes, Colors } from '@blueprintjs/core';

import { TableCompare, TableKpi } from '../tables';
import { MetricsSummary } from '../summary/MetricsSummary';
import { MetricsTags } from '../MetricTag';
import { metrics_fill_defaults, with_undeclared_metrics } from '../metricDefinitions';
import { renderWithProviders } from '../../test-utils';
import { shown_sides } from '../../comparison/sides';
import { side_color } from '../../design/sideColors';

const metric = (key, extra) => ({ key, label: key, short_label: key, scale: 1, suffix: '', smaller_is_better: true, ...extra });
const available_metrics = { loss: metric('loss'), status: metric('status'), time: metric('time', { suffix: 's' }) };

const output = (id, metrics, extra) => ({ id, test_input_path: `${id}.jpg`, configurations: [], extra_parameters: {}, metrics, ...extra });
const ref_batch = Object.freeze({ outputs: { r1: output('r1', { loss: 2, status: 'ok' }) }, filtered: { outputs: ['r1'] } });
const new_batch = Object.freeze({
  outputs: {
    a: output('a', { loss: 1, status: 'ok', time: 3 }, { reference_id: 'r1' }),
    b: output('b', { loss: 2, status: 'failed', time: 4 }, { reference_id: 'r1' }),
    c: output('c', { loss: 5 }, { is_pending: true }),
  },
  filtered: { outputs: ['a', 'b', 'c'] },
  used_metrics: new Set(['loss', 'status', 'time']),
  metrics_with_refs: new Set(['loss', 'status']),
  sorted_extra_parameters: [],
  data: {},
});


// Like the docs' screenshot: the runs left by a filter, photos, which have no edge overshoot (only the slanted edge chart has one)
const kpi_metrics = metrics_fill_defaults({
  psnr: { label: 'PSNR', target: 30, smaller_is_better: false },
  overshoot: { label: 'Edge overshoot', target: 0.05 },
  runtime: { label: 'Runtime', suffix: ' s' },
});
const photo = (id, metrics, extra = {}) => ({
  id, metrics, test_input_path: 'photos/facade.png', configurations: ['low-light'], extra_parameters: {}, platform: 'linux', ...extra,
});
const photos = () => ({
  new_batch: {
    outputs: { 1: photo(1, { psnr: 26.7, runtime: 1.44 }, { reference_id: 2 }) },
    filtered: { outputs: [1] },
    used_metrics: new Set(['psnr', 'overshoot', 'runtime']),
    metrics_with_refs: new Set(['psnr', 'runtime']),
  },
  ref_batch: { outputs: { 2: photo(2, { psnr: 26.2, runtime: 1.23 }) } },
});


describe('TableCompare', () => {
  it('compares the metrics of outputs with their reference', () => {
    renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={ref_batch} metrics={[]} available_metrics={available_metrics}/>);
    expect(screen.getByText('2 runs')).toBeInTheDocument();
    // only metrics with references
    expect(screen.queryByText('time')).not.toBeInTheDocument();
    const [row_a, row_b] = screen.getAllByRole('row').slice(3);
    expect(row_a).toHaveTextContent('-1 (-50%)');
    // equal values
    expect(row_a).toHaveTextContent('=');
    expect(row_b).toHaveTextContent('failed');
  });

  it("says when the reference run got other annotations, and doesn't compare their scores", () => {
    const used = label => ({ data: { annotations: [{ id: 'a', labels: [label] }], annotations_used: { version: 1, digest: label, count: 1 } } });
    const { new_batch, ref_batch } = photos();
    const batches = (now, then) => ({
      new_batch: { ...new_batch, outputs: { 1: { ...new_batch.outputs[1], ...used(now) } } }, ref_batch: { outputs: { 2: { ...ref_batch.outputs[2], ...used(then) } } },
    });
    for (const Table of [TableCompare, TableKpi]) {
      renderWithProviders(<Table {...batches('van', 'car')} metrics={['psnr']} available_metrics={kpi_metrics}/>);
      expect(screen.getByText('Annotations changed')).toBeInTheDocument();
      cleanup();
      renderWithProviders(<Table {...batches('van', 'van')} metrics={['psnr']} available_metrics={kpi_metrics}/>);
      expect(screen.queryByText('Annotations changed')).not.toBeInTheDocument();
      cleanup();
    }
  });

  it('shows small changes with enough precision, and colors them', () => {
    const { new_batch, ref_batch } = photos();
    renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={{ outputs: { 2: { ...ref_batch.outputs[2], metrics: { psnr: 26.8 } } } }} metrics={['psnr']} available_metrics={kpi_metrics}/>);
    const cell = screen.getAllByRole('row')[3].querySelector('td');
    // not "-0%"
    expect(cell).toHaveTextContent('-0.1 (-0.37%)');
    renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={{ outputs: { 2: { ...ref_batch.outputs[2], metrics: { psnr: 25.4 } } } }} metrics={['psnr']} available_metrics={kpi_metrics}/>);
    // +5% PSNR is clearly better: green, not yellow
    const better = screen.getAllByRole('row').at(-1).querySelector('td');
    expect(better).toHaveTextContent('1.3 (5%)');
    const [r, g] = better.style.getPropertyValue('--heat').match(/\d+/g).map(Number);
    expect(g - r).toBeGreaterThan(40);
  });

  it('names the columns and tooltips after what we compare', () => {
    const { unmount } = renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={ref_batch} metrics={['loss']} available_metrics={available_metrics}/>);
    expect(screen.getByText('new − reference')).toBeInTheDocument();
    expect(screen.getAllByRole('row')[3].querySelector('td')).toHaveAttribute('title', 'new: 1\nreference: 2');
    unmount();
    renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={ref_batch} metrics={['loss']} available_metrics={available_metrics} labels={['ISP v2', 'v1.4']}/>);
    expect(screen.getByText('ISP v2 − v1.4')).toBeInTheDocument();
    expect(screen.getAllByRole('row')[3].querySelector('td')).toHaveAttribute('title', 'ISP v2: 1\nv1.4: 2');
  });

  it("shows metrics that were not declared, colored by how much they change", () => {
    const { new_batch, ref_batch } = photos();
    // runtime is not in the definitions: we don't know which way is better
    const { runtime: _runtime, ...without_runtime } = kpi_metrics;
    const ref = { outputs: { 2: { ...ref_batch.outputs[2], metrics: { runtime: 1.2 } } } };
    renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={ref} metrics={['runtime']} available_metrics={without_runtime}/>);
    // "?": which way is better
    expect(screen.getByRole('columnheader', { name: /^runtime\s*\?$/ })).toBeInTheDocument();
    const cell = screen.getAllByRole('row')[3].querySelector('td');
    expect(cell).toHaveTextContent('0.24 (20%)');
    // a neutral blue, neither green nor red
    const [r, g, b] = cell.style.getPropertyValue('--heat').match(/\d+/g).map(Number);
    expect(b).toBeGreaterThan(r);
    expect(b).toBeGreaterThan(g);
  });

  it('says when no run matches the filter', () => {
    renderWithProviders(<TableCompare new_batch={{ ...new_batch, filtered: { outputs: [] } }} ref_batch={ref_batch} metrics={[]} available_metrics={available_metrics}/>);
    expect(screen.getByText('No finished run matches the filter.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Clear the filter' })).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('says when the reference has no matching runs', () => {
    const without_refs = { ...new_batch, metrics_with_refs: new Set() };
    renderWithProviders(<TableCompare new_batch={without_refs} ref_batch={ref_batch} metrics={[]} available_metrics={available_metrics}/>);
    expect(screen.getByText('No metric to compare')).toBeInTheDocument();
    expect(screen.getByText(/Pick another reference/)).toBeInTheDocument();
  });
});


describe('TableKpi', () => {
  it('shows the selected metrics', () => {
    renderWithProviders(<TableKpi new_batch={new_batch} ref_batch={ref_batch} metrics={['time', 'loss']} available_metrics={available_metrics}/>);
    const headers = screen.getAllByRole('columnheader').slice(1, 3);
    expect(headers.map(th => th.querySelector('.metric-label').textContent)).toEqual(['time', 'loss']);
    // 3 rows of headers, 2 finished runs
    expect(screen.getAllByRole('row')).toHaveLength(5);
  });

  it('has a header cell over each column, also for metrics without references', () => {
    const { container } = renderWithProviders(<TableKpi {...photos()} metrics={['psnr', 'overshoot', 'runtime']} available_metrics={kpi_metrics} />);
    const [, labels] = container.querySelectorAll('thead tr');
    const row = container.querySelector('tbody tr');
    expect(labels.children).toHaveLength(row.children.length);
    // new and reference over PSNR and Runtime, the new values alone over the overshoot (for screen readers only)
    expect([...labels.children].slice(1).map(th => th.textContent)).toEqual(['new', 'reference', 'new', 'new', 'reference']);
    expect(labels.children[0].textContent).toBe('1 run');
  });

  it('names the columns after what we compare', () => {
    const same = photos();
    same.ref_batch.outputs[2].metrics.runtime = 1.44;
    const { container } = renderWithProviders(<TableKpi {...same} metrics={['psnr', 'runtime']} available_metrics={kpi_metrics} labels={['ISP v2', 'v1.4']}/>);
    const [, labels] = container.querySelectorAll('thead tr');
    expect([...labels.children].slice(1).map(th => th.textContent)).toEqual(['ISP v2', 'v1.4', 'ISP v2', 'v1.4']);
    // the reference's runtime is the new one's
    expect(screen.getByTitle('Same as ISP v2')).toHaveTextContent('=');
  });

  it('shades metrics without a target by how they rank among the runs', () => {
    const runs = {
      outputs: {
        a: output('a', { runtime: 1, psnr: 35 }),
        b: output('b', { runtime: 2, psnr: 20 }),
        c: output('c', { runtime: 3 }),
      },
      filtered: { outputs: ['a', 'b', 'c'] },
      used_metrics: new Set(['runtime', 'psnr']),
      metrics_with_refs: new Set(),
    };
    const { container } = renderWithProviders(<TableKpi new_batch={runs} ref_batch={{ outputs: {} }} metrics={['runtime', 'psnr']} available_metrics={kpi_metrics}/>);
    const cells = [...container.querySelectorAll('tbody tr')].map(row => row.querySelectorAll('td'));
    const strength = td => Number(td.style.getPropertyValue('--heat-strength'));
    expect(cells.map(([runtime]) => strength(runtime))).toEqual([0, 0.5, 1]);
    // PSNR has a target: green when it's met, red when it's not
    const [, psnr_a] = cells[0];
    const [r, g] = psnr_a.style.getPropertyValue('--heat').match(/\d+/g).map(Number);
    expect(g).toBeGreaterThan(r);
  });

  it('shows at most 20 columns of metrics that were not declared, unless users pick them', () => {
    const keys = Array.from({ length: 30 }, (_, i) => `m${String(i).padStart(2, '0')}`);
    const runs = {
      outputs: { a: output('a', { loss: 1, ...Object.fromEntries(keys.map(k => [k, 1])) }) },
      filtered: { outputs: ['a'] },
      used_metrics: new Set(['loss', ...keys]),
      metrics_with_refs: new Set(),
    };
    const all = with_undeclared_metrics(available_metrics, runs.used_metrics);
    const headers = container => container.querySelectorAll('thead tr:first-child th').length - 1;
    const { container, unmount } = renderWithProviders(<TableKpi new_batch={runs} ref_batch={{ outputs: {} }} metrics={[]} available_metrics={all}/>);
    // the declared metric, and 19 others
    expect(headers(container)).toBe(20);
    expect(screen.getByText('20 of 31 metrics. Pick others above.')).toBeInTheDocument();
    unmount();
    const picked = renderWithProviders(<TableKpi new_batch={runs} ref_batch={{ outputs: {} }} metrics={keys} available_metrics={all}/>);
    expect(headers(picked.container)).toBe(30);
    expect(screen.queryByText(/Pick others above/)).not.toBeInTheDocument();
  });

  it('says under each metric which way is better, and its target or unit, without a stray space', () => {
    const { container } = renderWithProviders(<TableKpi {...photos()} metrics={['psnr', 'overshoot', 'runtime']} available_metrics={kpi_metrics} />);
    const [headers] = container.querySelectorAll('thead tr');
    const details = [...headers.children].slice(1).map(th => th.querySelector('.metric-details').textContent);
    expect(details).toEqual(['≥ 30', '≤ 0.05', '↓ s']);
  });
});


describe('TableKpi with several references shown', () => {
  // new, develop (the reference compared, the base), and another reference with a run for 1 only
  const batches = () => ({
    new_batch: {
      outputs: {
        1: photo(1, { psnr: 32.6, runtime: 1.2 }, { reference_id: 11 }),
        2: photo(2, { psnr: 26, runtime: 1.5 }, { reference_id: 12, test_input_path: 'photos/night.png' }),
      },
      filtered: { outputs: [1, 2] },
      used_metrics: new Set(['psnr', 'runtime']),
      metrics_with_refs: new Set(['psnr', 'runtime']),
    },
    ref_batch: { outputs: { 11: photo(11, { psnr: 31.4, runtime: 1.2 }), 12: photo(12, { psnr: 27, runtime: 1.4 }) } },
  });
  const sides = base => shown_sides({
    new_side: { label: 'new', color: side_color(0) },
    reference: { label: 'develop', color: side_color(1) },
    together: [{ key: 'reference-2', index: 1, label: 'v2.3', color: side_color(2), find: output => ({ output: output.id === 1 ? photo(21, { psnr: 30.6, runtime: 1.1 }) : undefined, mismatch: null }) }],
    base,
  });
  const show = (base = 'reference') => renderWithProviders(<TableKpi {...batches()} sides={sides(base)} metrics={['psnr', 'runtime']} available_metrics={kpi_metrics}/>);
  const cells = row => [...row.querySelectorAll('td')];

  it('has a column per result for each metric, in their order, the base tinted', () => {
    show();
    const [metric_headers, side_headers, summary] = screen.getAllByRole('row');
    expect(within(metric_headers).getAllByRole('columnheader').slice(1).map(th => th.colSpan)).toEqual([3, 3]);
    expect(within(side_headers).getAllByRole('columnheader').slice(1).map(th => th.textContent)).toEqual(['new', 'develop', 'v2.3', 'new', 'develop', 'v2.3']);
    expect(within(side_headers).getAllByRole('columnheader').slice(1).map(th => th.classList.contains('side-base'))).toEqual([false, true, false, false, true, false]);
    // a summary per result: v2.3 has one run
    expect(cells(summary)).toHaveLength(6);
    expect(cells(summary)[2]).toHaveAttribute('title', expect.stringContaining('PSNR (v2.3): 1 run'));
  });

  it("says each cell's change vs the base, and the best value of each run in bold", () => {
    show();
    const [row_1, row_2] = screen.getAllByRole('row').slice(3);
    expect(cells(row_1).map(td => td.textContent)).toEqual(['32.6+4%', '31.4', '30.6-3%', '1.20=', '1.20', '1.10-8%']);
    expect(cells(row_1).map(td => td.classList.contains('best'))).toEqual([true, false, false, false, false, true]);
    expect(cells(row_1).map(td => td.classList.contains('side-base'))).toEqual([false, true, false, false, true, false]);
    expect(cells(row_1)[0].querySelector('.delta')).toHaveClass('better');
    expect(cells(row_1)[2].querySelector('.delta')).toHaveClass('worse');
    // lower is better for the runtime
    expect(cells(row_1)[5].querySelector('.delta')).toHaveClass('better');
    // a result without a run for this input: empty cells
    expect(cells(row_2).map(td => td.textContent)).toEqual(['26.0-4%', '27.0', '–', '1.50+7%', '1.40', '–']);
    expect(cells(row_2).map(td => td.classList.contains('best'))).toEqual([false, true, false, false, true, false]);
  });

  it('compares with new when it is the base', () => {
    show('new');
    const [row_1] = screen.getAllByRole('row').slice(3);
    expect(cells(row_1).slice(0, 3).map(td => td.textContent)).toEqual(['32.6', '31.4-4%', '30.6-6%']);
    expect(cells(row_1)[0]).toHaveClass('side-base');
  });

  it('with one reference shown, it is the table of two results', () => {
    const { new_batch, ref_batch } = batches();
    renderWithProviders(<TableKpi new_batch={new_batch} ref_batch={ref_batch} sides={sides().slice(0, 2)} metrics={['psnr']} available_metrics={kpi_metrics}/>);
    const [row_1] = screen.getAllByRole('row').slice(3);
    expect(cells(row_1).map(td => td.textContent)).toEqual(['32.6', '31.4']);
    expect(row_1.querySelector('.side-cell')).toBeNull();
  });

  describe('in the Summary', () => {
    const kpi_summary = { available_metrics: kpi_metrics, summary_metrics: ['psnr', 'runtime'] };
    const summary = (sides_, props) => renderWithProviders(<MetricsSummary {...batches()} metrics={kpi_summary} sides={sides_} {...props}/>, { siteConfig: {} });
    const row_of = name => screen.getByRole('rowheader', { name: new RegExp(name) }).closest('tr');

    it('has a row per result and a column per metric, with changes vs the baseline and the best in bold', () => {
      summary(sides());
      expect(screen.getAllByRole('rowheader').map(th => th.textContent)).toEqual(['new', 'develop', 'v2.3']);
      expect(row_of('develop')).toHaveClass('is-base');
      const [runs, psnr, runtime] = cells(row_of('new'));
      expect(runs).toHaveTextContent(/^2$/);
      expect(psnr).toHaveClass('is-best');
      expect(psnr.querySelector('.value')).toHaveTextContent('29.3');
      // its runs aren't all better: 26 vs 27
      expect(psnr).toHaveTextContent('1 run worse');
      expect(runtime.querySelector('.delta')).toHaveClass('worse');
    });

    it("says that a result misses runs, and doesn't call it better or the best", () => {
      summary(sides());
      const [runs, psnr, runtime] = cells(row_of('v2.3'));
      expect(runs).toHaveTextContent('1of 2');
      expect(psnr.querySelector('.delta')).toHaveClass('changed');
      // the lowest, over the only run it has
      expect(runtime).not.toHaveClass('is-best');
    });

    it('waits for the runs of a result, and says when it has none', () => {
      const [on_new, develop, third] = sides();
      summary([on_new, develop, { ...third, loading: true, find: () => ({ output: undefined, mismatch: null }) }, { ...third, key: 'reference-3', label: 'v2.2', find: () => ({ output: undefined, mismatch: null }) }]);
      expect(row_of('v2.3')).toHaveTextContent('Loading the runs');
      expect(row_of('v2.2')).toHaveTextContent('No finished run matches those of new');
      cleanup();
      // nor does it say that nothing matches in what we could not load
      summary([on_new, { ...develop, loading: true }, { ...third, error: true, find: () => ({ output: undefined, mismatch: null }) }], { ref_batch: undefined });
      expect(row_of('develop')).toHaveTextContent('Loading the runs');
      expect(row_of('v2.3')).toHaveTextContent('Could not load its runs');
    });

    it('names the metrics not shown that got worse, and where', () => {
      summary(sides(), { metrics: { ...kpi_summary, summary_metrics: ['psnr'] } });
      expect(screen.getByText(/Not shown, but changed/)).toHaveTextContent('1 of 2 runs worse in new');
    });
  });
});

describe('MetricsSummary', () => {
  // a reference run on the same input as the new run "a"
  const ref_a = Object.freeze({ outputs: { r1: output('r1', { loss: 2, status: 'ok' }, { test_input_path: 'a.jpg' }) }, filtered: { outputs: ['r1'] } });

  it('says when there are no metrics to summarize, or no finished runs', () => {
    const strings = { ...new_batch, used_metrics: new Set(['status']) };
    const { unmount } = renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: [] }} new_batch={strings} ref_batch={ref_batch}/>, { siteConfig: {} });
    expect(screen.getByText('No metrics to summarize')).toBeInTheDocument();
    unmount();
    const pending = { ...new_batch, filtered: { outputs: ['c'] } };
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: ['loss'] }} new_batch={pending} ref_batch={ref_batch}/>, { siteConfig: {} });
    expect(screen.getByText('No finished run to summarize yet')).toBeInTheDocument();
  });

  it('leaves failed runs out of its numbers, until people count them', () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    const failing = { ...new_batch, outputs: { ...new_batch.outputs, b: { ...new_batch.outputs.b, is_failed: true } } };
    const onCountFailed = vi.fn();
    const summary = props => renderWithProviders(<MetricsSummary metrics={metrics} new_batch={failing} ref_batch={ref_a} onCountFailed={onCountFailed} {...props}/>);
    const { container, unmount } = summary();
    expect(container).toHaveTextContent('1 failed run of new left out');
    fireEvent.click(screen.getByLabelText('Count failed runs'));
    expect(onCountFailed).toHaveBeenCalledWith(true);
    unmount();
    const counted = 'Includes 1 failed run of new';
    const { container: asked, unmount: unmount_asked } = summary({ count_failed: true });
    expect(asked).toHaveTextContent(counted);
    unmount_asked();
    // the project's owners count them: people can still leave them out
    const owners = { ...metrics, count_failed_runs: true };
    const { container: by_owners, unmount: unmount_owners } = summary({ metrics: owners });
    expect(by_owners).toHaveTextContent(counted);
    unmount_owners();
    const { container: left_out, unmount: unmount_left_out } = summary({ metrics: owners, count_failed: false });
    expect(left_out).toHaveTextContent('1 failed run of new left out');
    unmount_left_out();
    // a reference that failed isn't "without a match"
    const failed_ref = { ...ref_a, outputs: Object.fromEntries(Object.entries(ref_a.outputs).map(([id, run], i) => [id, i === 0 ? { ...run, is_failed: true } : run])) };
    const { container: with_ref, unmount: unmount_ref } = summary({ new_batch, ref_batch: failed_ref, onCountsAll: () => {} });
    expect(with_ref).toHaveTextContent('1 failed run of reference left out');
    expect(with_ref).not.toHaveTextContent(/without a match|\d runs? of/);
    unmount_ref();
    // the rows stay when people count them, though the failed run's loss moved more than the time
    const crashed = { ...failing, outputs: { ...failing.outputs, b: { ...failing.outputs.b, metrics: { loss: 1000, time: 1 } } } };
    const rows = count_failed => {
      const { unmount } = summary({ metrics: { available_metrics, summary_metrics: [] }, new_batch: crashed, count_failed });
      const names = screen.getAllByRole('rowheader').map(row => row.textContent);
      unmount();
      return names;
    };
    expect(rows(false).length).toBeGreaterThan(1);
    expect(rows(true)).toEqual(rows(false));
    // nothing but failed runs: it says so, and can count them
    const all_failed = { ...new_batch, outputs: Object.fromEntries(Object.entries(new_batch.outputs).map(([id, run]) => [id, { ...run, is_failed: true }])) };
    const { container: none, unmount: unmount_none } = summary({ new_batch: all_failed });
    expect(none).toHaveTextContent('All the finished runs failed');
    expect(screen.getByLabelText('Count failed runs')).not.toBeChecked();
    unmount_none();
    // one that sent no metric before it failed can't be in the numbers
    const silent = { ...new_batch, outputs: { ...new_batch.outputs, b: { ...new_batch.outputs.b, is_failed: true, metrics: {} } } };
    expect(renderWithProviders(<MetricsSummary metrics={metrics} new_batch={silent} ref_batch={ref_a}/>).container).not.toHaveTextContent('failed run');
  });

  it('names the reference after what we compare, in its color', () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    // the summary compares runs on the same inputs
    const ref_batch = { outputs: { r1: output('a', { loss: 2 }) }, filtered: { outputs: ['r1'] } };
    const { unmount } = renderWithProviders(<MetricsSummary metrics={metrics} new_batch={new_batch} ref_batch={ref_batch}/>);
    expect(screen.getByRole('columnheader', { name: 'reference average' })).toBeInTheDocument();
    unmount();
    const labels = { new: 'ISP v2', reference: 'v1.4', colors: { new: { css: 'var(--qa-side-0)', hex: '#2d72d2' }, reference: { css: 'var(--qa-side-2)', hex: '#cf0494' } } };
    renderWithProviders(<MetricsSummary metrics={metrics} new_batch={new_batch} ref_batch={ref_batch} labels={labels}/>);
    expect(screen.getByRole('columnheader', { name: 'ISP v2 average' }).querySelector('[aria-hidden]')).toHaveStyle({ background: 'var(--qa-side-0)' });
    const header = screen.getByRole('columnheader', { name: 'v1.4 average' });
    expect(header.querySelector('[aria-hidden]')).toHaveStyle({ background: 'var(--qa-side-2)' });
    // the averages, then how new changed, next to its value
    expect([...screen.getAllByRole('row')[1].querySelectorAll('td')].slice(0, 3).map(td => td.textContent)).toEqual(['1.5', '-25%', '2']);
  });

  it("compares input by input, over the runs with a value on both sides", () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    const run = (id, loss, more) => output(id, { loss }, more);
    const batch = runs => ({ used_metrics: new Set(['loss']), outputs: Object.fromEntries(runs.map(r => [r.id, r])), filtered: { outputs: runs.map(r => r.id) } });
    // 3 runs on r1, 1 on r2, and one without a reference
    const sweep = batch([...['a', 'b', 'c'].map(id => run(id, 4, { reference_id: 'r1' })), run('d', 1, { reference_id: 'r2' }), run('e', 100)]);
    const reference = batch([run('r1', 4), run('r2', 1)]);
    const cells = () => [...screen.getAllByRole('row')[1].querySelectorAll('td')].slice(0, 3).map(td => td.textContent);
    const onAggregation = vi.fn();
    const summary = props => renderWithProviders(<MetricsSummary metrics={metrics} new_batch={sweep} ref_batch={reference} onCountsAll={() => {}} onAggregation={onAggregation} {...props}/>);
    const { unmount } = summary();
    expect(cells()).toEqual(['3.25', '0%', '3.25']);
    expect(screen.getByText('1 run of new left out')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'How to combine the runs' }), { target: { value: 'geomean' } });
    expect(onAggregation).toHaveBeenCalledWith('geomean');
    unmount();
    const { unmount: unmount_geomean } = summary({ aggregation: 'geomean' });
    expect(screen.getByRole('columnheader', { name: 'new geometric mean' })).toBeInTheDocument();
    expect(cells()).toEqual(['2.83', '0%', '2.83']);
    unmount_geomean();
    const { unmount: unmount_all } = summary({ counts_all: true });
    expect(cells()[0]).toBe('22.6');
    unmount_all();
    // values that aren't all above 0
    summary({ aggregation: 'geomean', new_batch: batch([run('a', 0, { reference_id: 'r1' })]) });
    expect(cells()).toEqual(['–', '', '4']);
  });

  it("says once which runs aren't compared, as their annotations changed", () => {
    const used = label => ({ data: { annotations: [{ id: 'a', labels: [label] }], annotations_used: { version: 1, digest: label, count: 1 } } });
    const runs = (...outputs) => ({ used_metrics: new Set(['loss']), outputs: Object.fromEntries(outputs.map(r => [r.id, r])), filtered: { outputs: outputs.map(r => r.id) } });
    const now = runs(output('a', { loss: 1 }, { reference_id: 'r1' }), output('b', { loss: 50 }, { reference_id: 'r2', ...used('van') }));
    const then = runs(output('r1', { loss: 2 }), output('r2', { loss: 10 }, used('car')));
    const averages = () => [...screen.getAllByRole('row')[1].querySelectorAll('td')].slice(0, 3).map(td => td.textContent);
    const summary = props => renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: ['loss'] }} new_batch={now} ref_batch={then} onCountsAll={() => {}} {...props}/>);
    const { unmount } = summary();
    expect(averages()).toEqual(['1', '-50%', '2']);
    expect(screen.getByText('1 run not compared: annotations changed')).toBeInTheDocument();
    expect(screen.queryByText(/left out/)).toBeNull();
    expect(screen.getByRole('radio', { name: 'All runs' })).toBeInTheDocument();
    unmount();
    summary({ counts_all: true });
    expect(screen.queryByText(/not compared/)).toBeNull();
    expect(screen.getByText(/^Includes 2 runs without a match/)).toBeInTheDocument();
  });

  it("says which of the reference's runs it leaves out, and can count them", () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    const with_extra = { outputs: { ...ref_a.outputs, r2: output('r2', { loss: 6 }, { test_input_path: 'z.jpg' }) }, filtered: { outputs: ['r1', 'r2'] } };
    const reference_average = () => screen.getAllByRole('row')[1].querySelectorAll('td')[2].textContent;
    const onCountsAll = vi.fn();
    const summary = props => renderWithProviders(<MetricsSummary metrics={metrics} new_batch={new_batch} ref_batch={with_extra} onCountsAll={onCountsAll} {...props}/>);
    const { unmount } = summary();
    expect(reference_average()).toBe('2');
    expect(screen.getByText('1 run of reference left out')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: 'All runs' }));
    expect(onCountsAll).toHaveBeenCalledWith(true);
    unmount();
    const { unmount: unmount_all } = summary({ counts_all: true });
    expect(reference_average()).toBe('4');
    expect(screen.getByText('Includes 1 run of reference without a match')).toBeInTheDocument();
    unmount_all();
    // nothing to choose when all of them are matched
    const { unmount: unmount_matched } = summary({ ref_batch: ref_a });
    expect(screen.queryByRole('radio', { name: 'All runs' })).toBeNull();
    unmount_matched();
    // the page says it when none is matched, unless people count them: they can go back
    const none = { outputs: { r2: with_extra.outputs.r2 }, filtered: { outputs: ['r2'] } };
    const { unmount: unmount_none } = summary({ ref_batch: none, unrelated_reference: true });
    expect(screen.queryByText(/left out/)).toBeNull();
    unmount_none();
    summary({ ref_batch: none, unrelated_reference: true, counts_all: true });
    expect(screen.getByRole('radio', { name: 'Matched runs' })).toBeInTheDocument();
  });

  it('says how many parameter sets its numbers are over, and offers to compare them', () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    const tuned = (values, extra) => {
      const outputs = Object.fromEntries(values.map((params, i) => [`t${i}`, output(`t${i}`, { loss: i }, { params, ...extra })]));
      return { ...new_batch, outputs, filtered: { outputs: Object.keys(outputs) } };
    };
    const onCompareSets = vi.fn();
    const text = (batch, props) => {
      const { container, unmount } = renderWithProviders(<MetricsSummary metrics={metrics} new_batch={batch} ref_batch={ref_batch} {...props}/>);
      const said = container.textContent.match(/Average over \d+ parameter sets(Compare them)?/)?.[0];
      if (props?.onCompareSets) fireEvent.click(screen.getByRole('button', { name: 'Compare them' }));
      unmount();
      return said;
    };
    expect(text(tuned([{ lr: 1 }, { lr: 2 }, { lr: 2 }]))).toBe('Average over 2 parameter sets');
    expect(text(tuned([{ lr: 1 }, { lr: 2 }]), { onCompareSets })).toBe('Average over 2 parameter setsCompare them');
    expect(onCompareSets).toHaveBeenCalledTimes(1);
    // the same parameters, or runs started from code: trying others is their point
    expect(text(tuned([{ lr: 1 }, { lr: 1 }]))).toBeUndefined();
    expect(text(tuned([{ lr: 1 }, { lr: 2 }], { data: { sdk: {} } }))).toBeUndefined();
  });

  it("shows the first metrics, then those that changed the most, when projects don't choose", async () => {
    // loss changed, time has no reference, status is not a number
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: [] }} new_batch={new_batch} ref_batch={ref_a}/>, { siteConfig: {} });
    expect(screen.getAllByRole('rowheader').map(th => th.textContent)).toEqual(['loss', 'time']);
    // why, only for those who ask
    expect(screen.queryByText(/metrics to look at first/)).toBeNull();
    fireEvent.mouseEnter(screen.getByRole('button', { name: 'Why these metrics?' }));
    expect(await screen.findByText(/the 2 metrics to look at first: .* those that changed the most/)).toBeInTheDocument();
  });

  it("shows the project's main metrics when it doesn't say what to summarize", () => {
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, main_metrics: ['time', 'missing'] }} new_batch={new_batch} ref_batch={ref_a}/>, { siteConfig: {} });
    expect(screen.getAllByRole('rowheader').map(th => th.textContent)).toEqual(['time']);
    expect(screen.queryByRole('button', { name: 'Why these metrics?' })).toBeNull();
  });

  it('keeps the metrics users pick while runs finish, and when nothing is configured', () => {
    const { rerender } = renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: [] }} new_batch={new_batch} ref_batch={ref_a}/>, { siteConfig: {} });
    fireEvent.click(screen.getAllByLabelText('Remove tag')[0]);
    expect(screen.queryByRole('rowheader', { name: 'loss' })).not.toBeInTheDocument();
    // a refetch: new runs, with other changes
    const refetched = { ...new_batch, outputs: { ...new_batch.outputs, b: { ...new_batch.outputs.b, metrics: { loss: 9, time: 1 } } } };
    rerender(<MetricsSummary metrics={{ available_metrics, summary_metrics: [] }} new_batch={refetched} ref_batch={ref_a}/>);
    expect(screen.queryByRole('rowheader', { name: 'loss' })).not.toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'time' })).toBeInTheDocument();
  });

  it('shows nothing when users clear the selection', () => {
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: [] }} selected_metrics={[]} new_batch={new_batch} ref_batch={ref_a}/>, { siteConfig: {} });
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByText('No metrics to summarize')).not.toBeInTheDocument();
  });

  it("helps declare the metrics that don't say which way is better", async () => {
    const metrics = { available_metrics: { ...available_metrics, loss: metric('loss', { smaller_is_better: null }) }, summary_metrics: ['loss'] };
    renderWithProviders(<MetricsSummary metrics={metrics} new_batch={new_batch} ref_batch={ref_a}/>, { siteConfig: {} });
    const mark = screen.getByRole('button', { name: 'loss: higher or lower is better?' });
    expect(mark).toHaveTextContent('?');
    fireEvent.mouseEnter(mark);
    expect(await screen.findByRole('link', { name: 'Declare it' })).toHaveAttribute('href', expect.stringContaining('#declaring-metrics'));
    // the change is neutral: neither green nor red
    expect(screen.getByText('-25%').closest(`.${Classes.TAG}`)).not.toHaveClass(Classes.INTENT_SUCCESS);
    expect(screen.getByText('-25%').closest(`.${Classes.TAG}`)).not.toHaveClass(Classes.INTENT_DANGER);
  });

  it('gives the difference when the reference is 0, where a relative change means nothing', () => {
    const ref_zero = { outputs: { r1: output('r1', { loss: 0 }, { test_input_path: 'a.jpg' }) }, filtered: { outputs: ['r1'] } };
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: ['loss'] }} new_batch={new_batch} ref_batch={ref_zero}/>);
    expect([...screen.getAllByRole('row')[1].querySelectorAll('td')].slice(0, 3).map(td => td.textContent)).toEqual(['1.5', '+1.5', '0']);
  });

  it('draws box plots of the new and reference runs, with their numbers on hover', () => {
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: ['loss'] }} new_batch={new_batch} ref_batch={ref_a}/>);
    const plot = screen.getByRole('img', { name: 'Box plots of loss' });
    expect([...plot.querySelectorAll('title')].map(title => title.textContent)).toEqual([
      'new: 2 runs\nmedian 1.5, mean 1.5\nquartiles 1 to 2\nwhiskers 1 to 2',
      'reference: 1 run\nmedian 2, mean 2\nquartiles 2 to 2\nwhiskers 2 to 2',
    ]);
    expect(plot.querySelectorAll('circle')).toHaveLength(3);
  });

  it('shades the range where runs miss the target in red, where they meet it in green', () => {
    const zones = loss => {
      const metrics = { available_metrics: { ...available_metrics, loss: metric('loss', loss) }, summary_metrics: ['loss'] };
      const { unmount } = renderWithProviders(<MetricsSummary metrics={metrics} new_batch={new_batch} ref_batch={ref_a}/>);
      const fills = [...screen.getByRole('img', { name: 'Box plots of loss' }).querySelectorAll('rect[fill]')].map(rect => rect.getAttribute('fill'));
      unmount();
      return fills;
    };
    expect(zones({ target: 1.5 })).toEqual([Colors.RED5, Colors.GREEN2]);
    // higher is better, and all the runs meet the target
    expect(zones({ target: 0.5, smaller_is_better: false })).toEqual([Colors.GREEN2]);
  });

  it('labels the axis with distinct round values, on the axis, also when the values are close', () => {
    const ticks = (values, loss) => {
      const ids = values.map((_, i) => `o${i}`);
      const batch = { ...new_batch, outputs: Object.fromEntries(values.map((value, i) => [ids[i], output(ids[i], { loss: value })])), filtered: { outputs: ids } };
      const metrics = { available_metrics: { ...available_metrics, loss: metric('loss', loss) }, summary_metrics: ['loss'] };
      const { unmount } = renderWithProviders(<MetricsSummary metrics={metrics} new_batch={batch} ref_batch={null}/>);
      const labels = [...screen.getByRole('img', { name: 'Box plots of loss' }).querySelectorAll('text.tick')];
      const ticks = labels.map(label => [label.textContent, Number(label.getAttribute('x'))]);
      unmount();
      return ticks;
    };
    // on a log scale there's no round value between them: the single one was drawn far outside the plot
    const close = ticks([35.12, 35.125, 35.13], {});
    expect(close.map(([label]) => label)).toEqual(['35.12', '35.125', '35.13']);
    expect(close.every(([, x]) => x >= 20 && x <= 340)).toBe(true);
    // they were rounded: 1000, 1010, 1010
    expect(ticks([1000, 1004, 1010], { plot_scale: 'linear' }).map(([label]) => label)).toEqual(['1,000', '1,005', '1,010']);
  });

  it('says which metrics not shown changed, and shows them on demand', () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    // time got worse in a run, loss is shown
    const ref = { outputs: { r1: output('r1', { loss: 2, time: 3 }, { test_input_path: 'a.jpg' }) }, filtered: { outputs: ['r1'] } };
    const batch = { ...new_batch, metrics_with_refs: new Set(['loss', 'time']) };
    renderWithProviders(<MetricsSummary metrics={metrics} new_batch={batch} ref_batch={ref}/>, { siteConfig: {} });
    expect(screen.getByText(/Not shown, but changed/)).toHaveTextContent('Not shown, but changed: time, 1 of 2 runs worse Show it');
    fireEvent.click(screen.getByRole('button', { name: 'Show it' }));
    expect(screen.getByRole('rowheader', { name: 'time' })).toBeInTheDocument();
    expect(screen.queryByText(/Not shown, but changed/)).not.toBeInTheDocument();
  });

  it('says nothing of the metrics not shown when they did not change', () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    const ref = { outputs: { r1: output('r1', { loss: 2, time: 3 }, { test_input_path: 'a.jpg' }) }, filtered: { outputs: ['r1'] } };
    const batch = { ...new_batch, outputs: { a: output('a', { loss: 1, time: 3 }, { reference_id: 'r1' }) }, filtered: { outputs: ['a'] }, metrics_with_refs: new Set(['loss', 'time']) };
    renderWithProviders(<MetricsSummary metrics={metrics} new_batch={batch} ref_batch={ref}/>, { siteConfig: {} });
    expect(screen.getByRole('rowheader', { name: 'loss' })).toBeInTheDocument();
    expect(screen.queryByText(/Not shown, but changed/)).not.toBeInTheDocument();
  });

  it('shows the summary metrics, until users choose others', () => {
    const metrics = { available_metrics, summary_metrics: ['loss'] };
    const { rerender } = renderWithProviders(<MetricsSummary metrics={metrics} new_batch={new_batch} ref_batch={ref_batch}/>);
    expect(screen.getByRole('rowheader', { name: 'loss' })).toBeInTheDocument();
    expect(screen.queryByRole('rowheader', { name: 'time' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('Remove tag'));
    expect(screen.queryByRole('rowheader', { name: 'loss' })).not.toBeInTheDocument();
    // re-rendering with the same metrics keeps the user's choice
    rerender(<MetricsSummary metrics={{ ...metrics }} new_batch={new_batch} ref_batch={ref_batch}/>);
    expect(screen.queryByRole('rowheader', { name: 'loss' })).not.toBeInTheDocument();
    // new defaults replace it
    rerender(<MetricsSummary metrics={{ available_metrics, summary_metrics: ['time'] }} new_batch={new_batch} ref_batch={ref_batch}/>);
    expect(screen.getByRole('rowheader', { name: 'time' })).toBeInTheDocument();
  });

  it('says quietly when the runs meet the target, in red how many miss it, and the reference', () => {
    const status = loss => {
      const metrics = { available_metrics: { ...available_metrics, loss: metric('loss', loss) }, summary_metrics: ['loss'] };
      const { container, unmount } = renderWithProviders(<MetricsSummary metrics={metrics} new_batch={new_batch} ref_batch={ref_a}/>);
      const cell = container.querySelector('td.target');
      const result = [cell.textContent, !!cell.querySelector('.misses')];
      unmount();
      return result;
    };
    // new: 1 and 2, the reference: 2
    expect(status({ target: 2 })).toEqual(['All 2 meet ≤ 2', false]);
    expect(status({ target: 1.5 })).toEqual(['1 of 2 miss ≤ 1.5reference: misses', true]);
    expect(status({ target: 0.5 })).toEqual(['All 2 miss ≤ 0.5reference: misses', true]);
    // the reference misses, new doesn't
    expect(status({ target: 1.5, smaller_is_better: false, suffix: 's' })).toEqual(['1 of 2 miss ≥ 1.5sreference: meets', true]);
  });

  it('has no reference columns without a reference, and no target column without targets', () => {
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: ['loss', 'time'] }} new_batch={new_batch} ref_batch={null}/>);
    expect(screen.getAllByRole('columnheader').map(th => th.textContent)).toEqual(['Metric', 'new average', 'Runs']);
    expect(screen.getAllByRole('img', { name: /^Box plots of/ })[0].querySelectorAll('g[style] title')).toHaveLength(1);
  });

  it('breaks the runs down by tag, a lane each', () => {
    const tagged = (id, loss, tags) => output(id, { loss }, { test_input_metadata: { tags } });
    const batch = { ...new_batch, outputs: { a: tagged('a', 1, ['day']), b: tagged('b', 2, ['day', 'night']) }, filtered: { outputs: ['a', 'b'] } };
    renderWithProviders(<MetricsSummary breakdown_by_tag metrics={{ available_metrics, summary_metrics: ['loss'] }} new_batch={batch} ref_batch={ref_a}/>);
    expect(screen.getAllByRole('columnheader').map(th => th.textContent)).toEqual(['Metric', 'new average', 'Runs by tag']);
    const plot = screen.getByRole('img', { name: 'Box plots of loss' });
    expect([...plot.querySelectorAll('title')].map(title => title.textContent.split('\n')[0])).toEqual(['@day: 2 runs', '@night: 1 run']);
    expect(within(plot).getByText('@night')).toBeInTheDocument();
  });
});


describe('MetricsTags', () => {
  it("shows the run's first metrics, declared or not, when projects don't choose", () => {
    const metrics_new = { is_failed: false, zoom: 2, loss: 1, alpha: 3, compute_time: 4 };
    const { container, unmount } = renderWithProviders(<MetricsTags metrics_new={metrics_new} available_metrics={available_metrics}/>);
    const labels = () => [...container.querySelectorAll(`.${Classes.COMPOUND_TAG_LEFT}`)].map(tag => tag.textContent);
    expect(labels()).toEqual(['loss', 'alpha', 'zoom']);
    unmount();
    renderWithProviders(<MetricsTags metrics_new={metrics_new} available_metrics={available_metrics} selected_metrics={['zoom', 'missing']}/>);
    expect(screen.getByText('zoom')).toBeInTheDocument();
    expect(screen.queryByText('loss')).not.toBeInTheDocument();
  });

  it('gives no room to metrics without a value, nor to is_failed when projects declare it', () => {
    const declared = { is_failed: metric('is_failed'), ...available_metrics };
    const metrics_new = { is_failed: false, nothing: null, ...Object.fromEntries('abcdef'.split('').map(key => [key, 1])) };
    const { container } = renderWithProviders(<MetricsTags metrics_new={metrics_new} available_metrics={declared}/>);
    expect([...container.querySelectorAll(`.${Classes.COMPOUND_TAG_LEFT}`)].map(tag => tag.textContent)).toEqual([...'abcdef']);
  });

  it("says the reference's value of strings and badges that changed, not a percentage", () => {
    const tags = (value, value_ref) => {
      const { container, unmount } = renderWithProviders(<MetricsTags metrics_new={{ status: value }} metrics_ref={{ status: value_ref }} available_metrics={available_metrics}/>);
      const text = container.textContent;
      unmount();
      return text;
    };
    expect(tags('found', 'none')).toBe('statusfoundwas none');
    expect(tags('found', 'found')).toBe('statusfound');
    expect(tags({ text: 'v2', icon: 'tag' }, { text: 'v2', icon: 'tag' })).toBe('statusv2');
    expect(tags({ text: 'v2' }, { text: 'v1' })).toBe('statusv2was v1');
    expect(tags('found', 3)).toBe('statusfoundwas 3');
  });

  it('leaves out data that is no value to read, e.g. a metric per frame, and gives its room to others', () => {
    const tags = (metrics_new, metrics_ref) => {
      const { container, unmount } = renderWithProviders(<MetricsTags metrics_new={metrics_new} metrics_ref={metrics_ref} available_metrics={available_metrics}/>);
      const text = [...container.querySelectorAll(`.${Classes.COMPOUND_TAG}`)].map(tag => tag.textContent);
      unmount();
      return text;
    };
    const frames = pcmd => [{ frame_path_idx: 0, pcmd }];
    expect(tags({ frames: frames(0.1) }, { frames: frames(0.4) })).toEqual([]);
    expect(tags({ frames: [5], curve: [], per_class: { car: 1 } }, { frames: [4], curve: 1, per_class: { car: 2 } })).toEqual([]);
    const lists = Object.fromEntries('abcdef'.split('').map(key => [key, [1, 2]]));
    expect(tags({ ...lists, zoom: 2 }, {})).toEqual(['zoom2']);
    // the reference's too
    expect(tags({ zoom: 2 }, { zoom: [1, 2] })).toEqual(['zoom2']);
    // text is a value, also when it reads as a number
    expect(tags({ status: 'found', version: '12', none: '' }, {})).toEqual(['statusfound', 'version12']);
    expect(tags({ found: true }, {})).toEqual(['found1']);
  });

  it('colors the values that miss a target of 0', () => {
    const failed = { failed: metric('failed', { target: 0 }) };
    const { container } = renderWithProviders(<><MetricsTags metrics_new={{ failed: 3 }} available_metrics={failed}/><MetricsTags metrics_new={{ failed: 0 }} available_metrics={failed}/></>);
    expect([...container.querySelectorAll(`.${Classes.COMPOUND_TAG}`)].map(tag => tag.classList.contains(Classes.INTENT_DANGER))).toEqual([true, false]);
  });
});


describe('values that are not numbers in the Metrics diff', () => {
  const diff = (value, value_ref) => {
    const new_batch = { outputs: { a: output('a', { status: value }, { reference_id: 'r' }) }, filtered: { outputs: ['a'] }, used_metrics: new Set(['status']), metrics_with_refs: new Set(['status']) };
    const { container, unmount } = renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={{ outputs: { r: output('r', { status: value_ref }) } }} metrics={['status']} available_metrics={available_metrics} labels={['new', 'ref']}/>);
    // people can hide the runs that didn't change
    const text = container.querySelector('tbody td')?.textContent;
    unmount();
    return text;
  };
  it('says what changed', () => {
    expect(diff('ok', 'failed')).toBe('okfailed');
    expect(diff({ text: 'v2' }, { text: 'v1' })).toBe('v2v1');
    expect(diff('ok', 3)).toBe('ok3');
    // from 0, a change has no relative size
    expect(diff(true, false)).toBe('1 (from 0)');
  });
  it('knows that badges are equal', () => {
    expect(diff({ text: 'v2', icon: 'tag' }, { text: 'v2', icon: 'tag' })).toBe('=');
  });
});


describe('is_failed, when projects declare it', () => {
  const declared = { is_failed: metric('is_failed', { label: 'Crashed' }), ...available_metrics };
  const runs = { ...new_batch, outputs: { a: output('a', { is_failed: false, loss: 1 }) }, filtered: { outputs: ['a'] }, used_metrics: new Set(['is_failed', 'loss']) };
  it('is not a column of the Metrics table, unless people pick it', () => {
    const { unmount } = renderWithProviders(<TableKpi new_batch={runs} ref_batch={ref_batch} metrics={[]} available_metrics={declared}/>);
    expect(screen.getByText('loss')).toBeInTheDocument();
    expect(screen.queryByText(/is_failed|Crashed/)).not.toBeInTheDocument();
    unmount();
    renderWithProviders(<TableKpi new_batch={runs} ref_batch={ref_batch} metrics={['is_failed']} available_metrics={declared}/>);
    expect(screen.getByText('is_failed')).toBeInTheDocument();
  });
});


describe('legends', () => {
  it("explains the Metrics Table's colors: by target, else in blue by rank", () => {
    const metrics = { ...available_metrics, loss: metric('loss', { target: 1.5 }) };
    renderWithProviders(<TableKpi new_batch={new_batch} ref_batch={ref_batch} metrics={['loss', 'time']} available_metrics={metrics}/>);
    const legend = screen.getByLabelText('What the colors mean');
    expect(legend).toHaveTextContent('green beats it, yellow is close, red misses it');
    expect(legend).toHaveTextContent('Blue: no target or direction, darker for larger values');
    expect(legend).toHaveTextContent('“=”: the same as new');
  });

  it('says only what the Metrics Table shows', () => {
    const metrics = { ...available_metrics, loss: metric('loss', { target: 1.5, target_passfail: true }) };
    renderWithProviders(<TableKpi new_batch={new_batch} ref_batch={ref_batch} metrics={['loss']} available_metrics={metrics}/>);
    const legend = screen.getByLabelText('What the colors mean');
    expect(legend).toHaveTextContent('Green meets the target, red misses it');
    expect(legend).not.toHaveTextContent('Blue');
  });

  it("explains the Metrics Diff's colors", () => {
    renderWithProviders(<TableCompare new_batch={new_batch} ref_batch={ref_batch} metrics={['loss']} available_metrics={available_metrics}/>);
    const legend = screen.getByLabelText('What the colors mean');
    expect(legend).toHaveTextContent('Vs the matching reference run: green better, red worse');
    expect(legend).not.toHaveTextContent('Blue');
    expect(legend.querySelectorAll('.swatch.heat-cell')).toHaveLength(5);
  });
});
