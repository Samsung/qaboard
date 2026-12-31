/**
 * The numbers of the Summary and Metrics diff views, on the fixture shared with the backend's tests:
 * GET /api/v1/commit/<sha>/compare (used by `qa gate`) must give the same, see backend/tests/test_compare.py.
 * Run with: cd webapp && npm test -- compare
 */
import { screen, within } from '@testing-library/react';
import { renderWithProviders as render } from '../../test-utils';

import { metrics_fill_defaults, metric_info, with_undeclared_metrics } from '../../metrics/metricDefinitions';
import { normalize_commit } from '../../api/normalize';
import { compute_batches } from '../../selectors/batches';
import { rules_from_query } from '../../matching/rules';
import { summary_outputs, metric_values, compared_values, summary_stats, diff_cell, change_direction, reads_as_percent, pass_rate, metric_changes } from '../compare';
import { TableCompare } from '../../metrics/tables';
import fixture from '../../../../tests/fixtures/metrics-compare.json';


// The batches as the commit page has them (api/normalize.js and selectors/batches.js), runs sorted by id
const load = () => {
  const commit = side => normalize_commit({ batches: { default: { outputs: structuredClone(fixture[side].outputs) } } });
  // the rules the page has without any in the URL: the default matching, the backend's
  const selected = { selected_batch_new: 'default', selected_batch_ref: 'default', filter_batch_new: '', filter_batch_ref: '', sort_by: 'id', sort_order: 1, rules: rules_from_query({}) };
  const { new_batch, ref_batch } = compute_batches({ new_commit: commit('new'), ref_commit: commit('ref'), selected, metrics: {} });
  const available_metrics = metrics_fill_defaults(structuredClone(fixture.available_metrics));
  return { new_batch, ref_batch, available_metrics };
};

// JSON has no Infinity or NaN: the API returns null
const finite = x => (x === null || x === undefined || !Number.isFinite(x)) ? null : x;
const expectClose = (actual, expected) => {
  if (expected === null)
    expect(finite(actual)).toBeNull();
  else
    expect(actual).toBeCloseTo(expected, 12);
};


describe('the Summary', () => {
  it.each([['summary', false], ['summary_with_failed', true]])('gives the numbers of the fixture: %s', (expected_summary, count_failed) => {
    const { new_batch, ref_batch, available_metrics } = load();
    const summary = summary_outputs(new_batch, ref_batch, { count_failed });
    const { outputs_new, outputs_ref } = summary;
    expect(summary.failed_new.map(o => o.id)).toEqual([104]);
    Object.entries(fixture.expected[expected_summary]).forEach(([key, expected]) => {
      const new_values = metric_values(outputs_new, key);
      const ref_values = metric_values(outputs_ref, key);
      expect(new_values.length).toBe(expected.new.count);
      expect(ref_values.length).toBe(expected.ref.matched);
      const compared = compared_values(summary, available_metrics[key]);
      expect(compared.new_values.length).toBe(expected.compared);
      const averages = summary_stats(compared.new_values, compared.ref_values, available_metrics[key]);
      expectClose(averages.new_value, expected.new.value);
      expectClose(averages.ref_value, expected.ref.value);
      const stats = summary_stats(new_values, ref_values, { ...available_metrics[key], aggregation: 'median' });
      expectClose(stats.new_value, expected.new.median);
      expectClose(stats.new_pc_good, expected.new.pass_rate);
      expectClose(stats.ref_pc_good, expected.ref.pass_rate);
    });
  });

  it("leaves out runs whose reference failed, unless failed runs count", () => {
    const batch = outputs => ({ outputs: Object.fromEntries(outputs.map(o => [o.id, o])), filtered: { outputs: outputs.map(o => o.id) } });
    const new_batch = batch([{ id: 1, reference_id: 11, metrics: { m: 1 } }, { id: 2, reference_id: 12, metrics: { m: 2 } }]);
    const ref_batch = batch([{ id: 11, is_failed: true, metrics: { m: 9 } }, { id: 12, metrics: { m: 4 } }]);
    const summary = summary_outputs(new_batch, ref_batch);
    expect(compared_values(summary, { key: 'm' })).toEqual({ new_values: [2], ref_values: [4] });
    expect(summary.failed_ref.map(o => o.id)).toEqual([11]);
    expect(compared_values(summary_outputs(new_batch, ref_batch, { count_failed: true }), { key: 'm' })).toEqual({ new_values: [1, 2], ref_values: [9, 4] });
  });

  it('only counts the reference runs matched, each once', () => {
    const run = (id, reference_id) => ({ id, reference_id });
    const batch = outputs => ({ outputs: Object.fromEntries(outputs.map(o => [o.id, o])), filtered: { outputs: outputs.map(o => o.id) } });
    // a sweep on one input, a run without a reference, and reference runs that match nothing or aren't finished
    const { outputs_new, outputs_ref } = summary_outputs(batch([run(1, 11), run(2, 11), run(3), run(4, 13)]), batch([{ id: 11 }, { id: 12 }, { id: 13, is_pending: true }]));
    expect(outputs_new).toHaveLength(4);
    expect(outputs_ref.map(o => o.id)).toEqual([11]);
  });

  it('aggregates metrics as their definition says, else by their average', () => {
    fixture.expected.aggregations.forEach(({ aggregation, new: new_values, ref: ref_values, used, new_value, ref_value }) => {
      const stats = summary_stats(new_values, ref_values, { aggregation });
      expect(stats.aggregation).toBe(used);
      expectClose(stats.new_value, new_value);
      expectClose(stats.ref_value, ref_value);
    });
  });

  it("compares a sweep input by input: the reference's run counts as often as it's matched", () => {
    const { inputs_new, inputs_ref, values, ...sides } = fixture.expected.sweep;
    const batch = runs => ({ outputs: Object.fromEntries(runs.map(run => [run.id, run])), filtered: { outputs: runs.map(run => run.id) } });
    const reference_of = input => inputs_ref.includes(input) ? `ref-${input}` : undefined;
    const new_batch = batch(inputs_new.map((input, i) => ({ id: i, reference_id: reference_of(input), metrics: { m: sides.new[i] } })));
    const ref_batch = batch(inputs_ref.map((input, i) => ({ id: `ref-${input}`, metrics: { m: sides.ref[i] } })));
    for (const [aggregation, expected] of Object.entries(values)) {
      const metric = { key: 'm', aggregation };
      const { new_values, ref_values } = compared_values(summary_outputs(new_batch, ref_batch), metric);
      const { new_value, ref_value } = summary_stats(new_values, ref_values, metric);
      expectClose(new_value, expected.new);
      expectClose(ref_value, expected.ref);
    }
    // nobody has a reference: the numbers are over all the new runs
    expect(compared_values(summary_outputs(new_batch, batch([])), { key: 'm' })).toEqual({ new_values: sides.new, ref_values: [] });
  });

  it('leaves out areas redrawn since the reference ran: their numbers are about two areas', () => {
    const { boxes_ref, new: new_values, ref: ref_values, average, sum } = fixture.expected.redrawn;
    const batch = runs => ({ outputs: Object.fromEntries(runs.map(run => [run.id, run])), filtered: { outputs: runs.map(run => run.id) } });
    const [x, y, w, h] = boxes_ref[1];
    const new_batch = batch(new_values.map((m, i) => ({ id: i, reference_id: `ref-${i}`, reference_mismatch: i === 1 ? { region: { x, y, w, h, redrawn: true } } : null, metrics: { m } })));
    const ref_batch = batch(ref_values.map((m, i) => ({ id: `ref-${i}`, metrics: { m } })));
    for (const [aggregation, expected] of Object.entries({ average, sum })) {
      const metric = { key: 'm', aggregation };
      const { new_values, ref_values } = compared_values(summary_outputs(new_batch, ref_batch), metric);
      expect({ new: summary_stats(new_values, ref_values, metric).new_value, ref: summary_stats(new_values, ref_values, metric).ref_value }).toEqual(expected);
    }
  });

  it('leaves out the runs whose annotations changed since the reference ran', () => {
    const { labels_new, labels_ref, new: new_values, ref: ref_values, average, sum } = fixture.expected.relabeled;
    const batch = runs => ({ outputs: Object.fromEntries(runs.map(run => [run.id, run])), filtered: { outputs: runs.map(run => run.id) } });
    const used = (label, i) => ({ data: { annotations: [{ id: `annotation-${i}`, labels: [label] }], annotations_used: { version: 1, digest: label, count: 1 } } });
    const new_batch = batch(new_values.map((m, i) => ({ id: i, reference_id: `ref-${i}`, reference_mismatch: null, metrics: { m }, ...used(labels_new[i], i) })));
    const ref_batch = batch(ref_values.map((m, i) => ({ id: `ref-${i}`, metrics: { m }, ...used(labels_ref[i], i) })));
    for (const [aggregation, expected] of Object.entries({ average, sum })) {
      const metric = { key: 'm', aggregation };
      const { new_values, ref_values } = compared_values(summary_outputs(new_batch, ref_batch), metric);
      expect({ new: summary_stats(new_values, ref_values, metric).new_value, ref: summary_stats(new_values, ref_values, metric).ref_value }).toEqual(expected);
    }
  });

  it('shows the change relative to the magnitude of the reference', () => {
    // a metric that is negative: going from -2 to -1 is +50%, not -50%
    expect(summary_stats([-1], [-2], { smaller_is_better: true }).delta_relative).toBe(0.5);
  });

  it('has no relative change from a reference of 0, like the backend', () => {
    // the Summary showed "NaN%" for metrics that stay at 0 (failed tests...)
    expect(summary_stats([0, 0], [0], { smaller_is_better: true }).delta_relative).toBe(0);
    expect(summary_stats([3], [0], { smaller_is_better: true }).delta_relative).toBe(null);
  });
});


describe('the Metrics diff', () => {
  it('matches each run with the reference run of the fixture', () => {
    const { new_batch } = load();
    const rows = new_batch.filtered.outputs
      .map(id => new_batch.outputs[id])
      .filter(o => !o.is_pending && o.output_type !== 'optim_iteration');
    expect(rows.map(o => String(o.id))).toEqual(Object.keys(fixture.expected.diff));
    rows.forEach(output => {
      const expected = fixture.expected.diff[output.id];
      expect(output.reference_id ?? null).toBe(expected.reference_id);
      expect(output.reference_mismatch).toEqual(expected.reference_mismatch);
    });
  });

  it('gives the changes of the fixture', () => {
    const { new_batch, ref_batch } = load();
    Object.entries(fixture.expected.diff).forEach(([id, expected]) => {
      const output = new_batch.outputs[id];
      const output_ref = ref_batch.outputs[output.reference_id] || {};
      // like ColumnsMetricImprovement: a cell shows a change when both runs have a value
      const cells = Object.keys(fixture.available_metrics).filter(key => {
        const [metric_new, metric_ref] = [output.metrics?.[key], output_ref.metrics?.[key]];
        return metric_new !== undefined && metric_new !== null && metric_ref !== undefined && metric_ref !== null;
      });
      expect(cells.sort()).toEqual(Object.keys(expected.metrics).sort());
      cells.forEach(key => {
        const { delta, delta_relative } = diff_cell(output.metrics[key], output_ref.metrics[key]);
        expectClose(delta, expected.metrics[key].delta);
        expectClose(delta_relative, expected.metrics[key].delta_relative);
      });
    });
  });

  it('has no relative change from a reference of 0, like the Summary', () => {
    expect(diff_cell(2, 0)).toEqual({ delta: 2, delta_relative: null });
    expect(diff_cell(-1, 0)).toEqual({ delta: -1, delta_relative: null });
    expect(diff_cell(0, 0)).toEqual({ delta: 0, delta_relative: 0 });
    expect(diff_cell(3, 2).delta_relative).toBe(0.5);
  });

  it('says which way a change goes, also for negative values', () => {
    const slack = { smaller_is_better: false };
    expect(change_direction(diff_cell(7.1, -4.1), slack)).toBe('better');
    expect(change_direction(diff_cell(-20, -18), slack)).toBe('worse');
    expect(change_direction(diff_cell(-20, -18), { smaller_is_better: true })).toBe('better');
    expect(change_direction(diff_cell(-20, -18), { smaller_is_better: null })).toBe('changed');
    expect(change_direction(diff_cell(2, 0), slack)).toBe('better');
    // up to 1% is the same, except for pass/fail metrics
    expect(change_direction(diff_cell(100.5, 100), slack)).toBe('same');
    expect(change_direction(diff_cell(100.5, 100), { ...slack, target_passfail: true })).toBe('better');
    expect(change_direction(diff_cell(1, 1), { ...slack, target_passfail: true })).toBe('same');
  });

  it('gives no percentage near a reference of 0', () => {
    expect([diff_cell(3, 2), diff_cell(-10, -1), diff_cell(1.5, 0.0003), diff_cell(1, 0)].map(c => reads_as_percent(c.delta_relative)))
      .toEqual([true, true, false, false]);
  });

  it("doesn't hide the changes of tiny metrics", () => {
    // a bit error rate that doubles, a solver's residual that halves
    expect(diff_cell(2e-6, 1e-6).delta_relative).toBeCloseTo(1, 12);
    expect(diff_cell(2.5e-12, 5e-12).delta_relative).toBeCloseTo(-0.5, 12);
  });

  it('shows those changes', () => {
    const { new_batch, ref_batch, available_metrics } = load();
    render(<TableCompare new_batch={new_batch} ref_batch={ref_batch} available_metrics={available_metrics} metrics={['psnr', 'latency_p99']} />);
    // the header has 3 rows (the last summarizes the columns), then come runs 101, 102, 103...
    const cells = screen.getAllByRole('row').slice(3).map(row => within(row).queryAllByRole('cell').map(cell => cell.textContent));
    // run 101: PSNR 31 vs 30, latency 10 vs 9
    expect(cells[0]).toEqual(['1 (3%)', '1 (11%)']);
    // run 103 has the same PSNR as its reference
    expect(cells[2]).toEqual(['=', '1 (10%)']);
    // run 109 has no reference run: dashes
    expect(cells[6]).toEqual(['–', '–']);
  });
});


describe('metrics that were not declared', () => {
  it('have neutral definitions', () => {
    const available_metrics = metrics_fill_defaults({ psnr: { smaller_is_better: false }, frames: { smaller_is_better: null } });
    expect(metric_info(available_metrics, 'psnr')).toBe(available_metrics.psnr);
    expect(available_metrics.frames.smaller_is_better).toBeNull();
    const latency = metric_info(available_metrics, 'latency');
    expect(latency).toMatchObject({ key: 'latency', label: 'latency', scale: 1, suffix: '', smaller_is_better: null, declared: false });
    // the same object: memoized components don't re-render
    expect(metric_info({}, 'latency')).toBe(latency);
  });

  it('come after the declared metrics', () => {
    const available_metrics = metrics_fill_defaults({ psnr: {} });
    const all = with_undeclared_metrics(available_metrics, new Set(['zoom', 'psnr', 'is_failed', 'alpha']));
    expect(Object.keys(all)).toEqual(['psnr', 'alpha', 'zoom']);
    expect(with_undeclared_metrics(available_metrics, new Set(['psnr']))).toBe(available_metrics);
  });

  it('have no pass rate: we don\'t know which way is better', () => {
    expect(pass_rate([1, 2], { target: 1.5, smaller_is_better: null })).toBeNull();
    expect(pass_rate([1, 2], { target: '1.5', smaller_is_better: true })).toBeNull();
    expect(pass_rate([1, 2], { target: 1.5, smaller_is_better: true })).toBe(0.5);
  });

  it('are summarized by how much they changed vs the reference', () => {
    const outputs = values => values.map(metrics => ({ metrics }));
    // each new run with the reference run at its place, else the first
    const changes_of = (news, refs, ...args) => {
      const outputs_ref = outputs(refs);
      return metric_changes({ outputs_new: outputs(news), outputs_ref, refs: news.map((_, i) => outputs_ref[i] ?? outputs_ref[0]) }, ...args);
    };
    const refs = [{ a: 2, b: 10, c: 5 }];
    const by_change = changes => [...changes].sort((a, b) => b[1] - a[1]).map(([key]) => key);
    // a: -50%, b: +10%, c: 0%, d is not a number, e has no values
    const changes = changes_of([{ a: 1, b: 10, c: 5, d: 'x' }, { a: 1, b: 12, c: 5 }], refs, ['c', 'e', 'b', 'a', 'd']);
    expect(by_change(changes)).toEqual(['a', 'b', 'c']);
    expect(changes.get('c')).toBe(0);
    // without values in the reference
    expect([...changes_of([{ e: 1 }], refs, ['e', 'a'])]).toEqual([['e', -1]]);
    // of the number the Summary shows: the total goes from 2 to 3, the median doesn't change
    expect(changes_of([{ n: 1 }, { n: 1 }, { n: 1 }], [{ n: 1 }, { n: 1 }], ['n'], { n: { aggregation: 'sum' } }).get('n')).toBeCloseTo(1 / 3);
    // a reference at 0 doesn't make the change infinite: 0 → 1 (1) is ranked with 1 → 4 (0.75) and 10 → 20 (0.5)
    expect(by_change(changes_of([{ x: 1, y: 4, z: 20 }], [{ x: 0, y: 1, z: 10 }], ['z', 'y', 'x']))).toEqual(['x', 'y', 'z']);
  });
});
