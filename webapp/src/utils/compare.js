// @ts-check
// The numbers of the commit page's Summary and Metrics diff views.
// The backend computes the same for GET /api/v1/commit/<sha>/compare, that `qa gate` uses (backend/backend/compare.py):
// both are tested against tests/fixtures/metrics-compare.json. Change one, change the other.
import { median } from "./numbers";
import { has_tolerance, within_tolerance } from "./tolerance";
import { compared_run } from "./annotationsChange";
import { is_number } from "./types";

/** @import { MetricDefinition } from "../api/schema" */
/** @import { Change, ComparedRun, Run } from "../api/types" */
/** @typedef {"average" | "median" | "geomean" | "sum"} Aggregation */
/** @typedef {MetricDefinition & { key: string }} NamedMetric */
/**
 * What we need of a batch: filtered.outputs has the ids of the runs its filter keeps
 * @template {Run} [R=Run]
 * @typedef {{ outputs: Record<string, R>, filtered?: { outputs: string[] } }} FilteredRuns
 */
/** @typedef {{ outputs_new: ComparedRun[], outputs_ref: Run[], refs: Array<Run | undefined>, added_up: ComparedRun[], failed_new: ComparedRun[], failed_ref: Run[] }} SummaryOutputs */
/**
 * delta, delta_relative: null too when a side has no value
 * @typedef {{ aggregation: Aggregation, new_value: number | null, ref_value: number | null, delta: number | null, delta_relative: number | null, tolerated?: boolean, new_pc_good: number | null, ref_pc_good: number | null }} SummaryStats
 */


// Metric values that are numbers: not strings like badges, nor missing values, nor booleans like is_failed

// Whether two runs have the same value: also for rich metrics, objects like {text: "ok", icon: "tick"}
/** @type {(a: unknown, b: unknown) => boolean} */
export const is_same_value = (a, b) => a === b || JSON.stringify(a) === JSON.stringify(b);

/** @type {(outputs: Iterable<Pick<Run, "metrics">>, key: string) => number[]} */
export const metric_values = (outputs, key) => {
  // a loop: pages read them for each metric of thousands of runs, each time a filter changes
  const values = [];
  for (const { metrics } of outputs) if (is_number(metrics?.[key])) values.push(metrics[key]);
  return values;
};


// The finished runs of a batch its filter keeps, without the iterations of an optimization
/** @type {<R extends Run>(batch: FilteredRuns<R> | null | undefined) => R[]} */
export const finished_runs = batch => (batch?.filtered?.outputs ?? [])
  .map(id => /** @type {NonNullable<typeof batch>} */ (batch).outputs[id])
  .filter(o => !o.is_pending && o.output_type !== "optim_iteration");

// The runs the Summary aggregates: the finished runs, and the reference runs they are matched with (`reference_id`, see
// src/matching/match.js), like the Metrics diff. refs: for each new run, its own, or undefined (also when it's about another area,
// or when the annotations they used changed: compared_run). added_up: the new runs that totals count, without those. outputs_ref: those, each once.
// The numbers are over them input by input: compared_values.
// Runs that failed are left out, on both sides, unless count_failed: their metrics are what they sent before. failed_new,
// failed_ref: those runs, each once, counted or not.
// People can count all the reference's runs instead: `counts_all` in src/comparison/summary.js.
// The quality gate compares the same pairs, by default with medians: aggregates over matched runs, qaboard/gate/checks.py.
/** @type {(new_batch: FilteredRuns<ComparedRun>, ref_batch: Pick<FilteredRuns, "outputs">, options?: { count_failed?: boolean }) => SummaryOutputs} */
export const summary_outputs = (new_batch, ref_batch, { count_failed = false } = {}) => {
  const finished = finished_runs(new_batch);
  /** @type {(o: ComparedRun) => Run | undefined} */
  const reference_of = o => {
    const run = ref_batch.outputs[/** @type {number} */ (o.reference_id)];
    return run && !run.is_pending ? run : undefined;
  };
  /** @param {Run} o */
  const counts = o => count_failed || !o.is_failed;
  const outputs_new = finished.filter(counts);
  const refs = outputs_new.map(o => compared_run(o, reference_of(o))).map(o => o && counts(o) ? o : undefined);
  return {
    outputs_new, outputs_ref: /** @type {Run[]} */ ([...new Set(refs)].filter(Boolean)), refs,
    added_up: outputs_new.filter(o => !reference_of(o) || compared_run(o, reference_of(o))),
    failed_new: finished.filter(o => o.is_failed),
    failed_ref: /** @type {Run[]} */ ([...new Set(finished.map(reference_of))].filter(o => o?.is_failed)),
  };
};

// The values of a metric that the Summary's numbers are over: { new_values, ref_values }. Input by input, each new run and the
// reference run it's matched with. When a sweep has more runs on some inputs, the reference's count as often: if each run
// equals its reference, nothing changed. New runs without one are left out, unless none has one.
// Totals are over all the runs, each once: counts of tests add up. Without those whose reference run isn't compared, on neither side.
// Like compared_values in backend/backend/compare.py.
/** @type {(summary: Pick<SummaryOutputs, "outputs_new" | "outputs_ref" | "refs"> & { added_up?: ComparedRun[] }, metric: NamedMetric) => { new_values: number[], ref_values: number[] }} */
export const compared_values = ({ outputs_new, outputs_ref, refs, added_up = outputs_new }, metric) => {
  const { key } = metric;
  if (summary_aggregation(metric) === 'sum') {
    const ref_values = metric_values(outputs_ref, key);
    return { new_values: metric_values(ref_values.length > 0 ? added_up : outputs_new, key), ref_values };
  }
  const new_values = /** @type {number[]} */ ([]), ref_values = /** @type {number[]} */ ([]);
  outputs_new.forEach((output, i) => {
    const value = output.metrics?.[key], ref_value = refs[i]?.metrics?.[key];
    if (!is_number(value) || !is_number(ref_value)) return;
    new_values.push(value);
    ref_values.push(ref_value);
  });
  return new_values.length > 0 ? { new_values, ref_values } : { new_values: metric_values(outputs_new, key), ref_values };
};


// The share of runs that meet the metric's target, null without a target, or when we don't know which way is better
/** @type {(values: number[], metric: MetricDefinition) => number | null} */
export const pass_rate = (values, metric) => {
  if (!is_number(metric.target) || values.length === 0)
    return null;
  if (metric.smaller_is_better === null || metric.smaller_is_better === undefined)
    return null;
  const passed = metric.smaller_is_better ? values.filter(x => x <= /** @type {number} */ (metric.target)) : values.filter(x => x >= /** @type {number} */ (metric.target));
  return passed.length / values.length;
};

// Whether a value misses the metric's target. Never without a target, or when we don't know which way is better.
// Values and targets are both in the metric's own unit, before its `scale`
/** @type {(value: unknown, metric: MetricDefinition) => boolean} */
export const misses_target = (value, metric) => is_number(value) && pass_rate([value], metric) === 0;


// A change between two values: a run's and its reference run's, or the Summary's two numbers. All the views use it.
// delta_relative: like the backend's (relative_change in backend/backend/compare.py). Relative to the reference's magnitude,
// so that its sign says if the metric went up or down, also for negative values (dB, slack, energies). null from a reference
// of 0 with a change: a relative change from 0 means nothing. 0 from 0 to 0. Nothing is added to the reference to avoid
// dividing by 0: metrics can be tiny (a bit error rate of 1e-6), and their changes would look small.
// tolerated: whether it's within the metric's tolerance. Only with its definition, `metric`, and if it has one.
/** @type {(metric_new: number, metric_ref: number, metric?: MetricDefinition | null) => Change} */
export const diff_cell = (metric_new, metric_ref, metric) => {
  const delta = metric_new - metric_ref;
  return {
    delta,
    delta_relative: metric_ref === 0 ? (delta === 0 ? 0 : null) : delta / Math.abs(metric_ref),
    ...(has_tolerance(metric) ? { tolerated: within_tolerance(metric_new, metric_ref, metric) } : {}),
  };
};

// Near a reference of 0, percentages are huge and say nothing ("+520,481%" from 0.0003 to 1.5): past this change (1000%),
// views show the two values, or the change itself, as they do from 0
const max_relative = 10;
// Metrics whose definition says `change: absolute` (dB, temperatures, energies) never do: "+4.7 dB", not "+12%"
/** @type {(metric?: MetricDefinition | null) => boolean} */
export const is_absolute = metric => metric?.change === 'absolute';
/** @type {(delta_relative: number | null | undefined, metric?: MetricDefinition | null) => boolean} */
export const reads_as_percent = (delta_relative, metric) => !is_absolute(metric) && is_number(delta_relative) && Math.abs(delta_relative) <= max_relative;

// Which way a change goes: 'better' | 'worse' | 'same' | 'changed' (we don't know which way is better).
// Too small to matter is the 'same': within the metric's tolerance (diff_cell needs its definition), else up to `threshold`,
// 1% except for pass/fail metrics. From 0 a change has no relative size: any change counts.
/** @type {(change: Change, metric: MetricDefinition, threshold?: number) => 'better' | 'worse' | 'same' | 'changed'} */
export const change_direction = ({ delta, delta_relative, tolerated }, metric, threshold = metric.target_passfail ? 0 : 0.01) => {
  const size = delta_relative ?? Math.sign(delta);
  if (size === 0 || (tolerated ?? Math.abs(size) <= threshold)) return 'same';
  if (metric.smaller_is_better === null || metric.smaller_is_better === undefined) return 'changed';
  return (size < 0) === metric.smaller_is_better ? 'better' : 'worse';
};


// How a metric's values over the runs make one number, on every page: the `aggregation` of its definition, else the average.
// Like aggregation_of in qaboard/metrics.py. Not the quality gate's default, the median: its rules have their own `aggregate`.
/** @type {(metric?: MetricDefinition | null) => Aggregation} */
export const summary_aggregation = metric => Object.hasOwn(aggregations, metric?.aggregation ?? '') ? /** @type {{ aggregation: Aggregation }} */ (metric).aggregation : 'average';
/** @param {number[]} values */
const sum = values => values.reduce((total, value) => total + value, 0);
// The geometric mean: the average of ratios. It has no meaning with zeros or negative values: null
/** @type {(values: number[]) => number | null} */
export const geomean = values => values.length > 0 && values.every(value => value > 0) ? Math.exp(sum(values.map(Math.log)) / values.length) : null;
/** @type {Record<Aggregation, (values: number[]) => number | null>} */
const aggregations = {
  median,
  average: values => values.length > 0 ? sum(values) / values.length : null,
  sum: values => values.length > 0 ? sum(values) : null,
  geomean,
};
export const AGGREGATIONS = ['average', 'median', 'geomean', 'sum'];
// In words, for people
/** @type {(aggregation: string) => string} */
export const aggregation_name = aggregation => aggregation === 'geomean' ? 'geometric mean' : aggregation;

// The Summary's numbers for a metric: each side's value over its runs, their change, and the share of runs that meet the target
/** @type {(new_values: number[], ref_values: number[], metric: MetricDefinition) => SummaryStats} */
export const summary_stats = (new_values, ref_values, metric) => {
  const aggregation = summary_aggregation(metric);
  const new_value = aggregations[aggregation](new_values);
  const ref_value = aggregations[aggregation](ref_values);
  return {
    aggregation,
    new_value,
    ref_value,
    ...(new_value === null || ref_value === null ? { delta: null, delta_relative: null } : diff_cell(new_value, ref_value, metric)),
    new_pc_good: pass_rate(new_values, metric),
    ref_pc_good: pass_rate(ref_values, metric),
  };
};


// How much the Summary's number of each metric changed vs the reference, relative to the larger one: from 0 to 2.
// Map(key => change), -1 without reference values, only for metrics with values. Orders those the Summary picks (metrics/keyMetrics.js).
// summary: summary_outputs(), metrics: their definitions
/** @type {(summary: Parameters<typeof compared_values>[0], keys: Iterable<string>, metrics?: Record<string, MetricDefinition>) => Map<string, number>} */
export const metric_changes = (summary, keys, metrics = {}) => {
  const changes = new Map();
  for (const key of keys) {
    const { new_values, ref_values } = compared_values(summary, { ...metrics[key], key });
    if (new_values.length === 0) continue;
    const { new_value, ref_value, delta } = ref_values.length > 0 ? summary_stats(new_values, ref_values, metrics[key] ?? {}) : /** @type {Partial<SummaryStats>} */ ({});
    // relative to the larger of both: also when the reference is 0
    changes.set(key, ref_values.length === 0 ? -1 : !delta ? 0 : Math.abs(delta) / Math.max(Math.abs(/** @type {number} */ (new_value)), Math.abs(/** @type {number} */ (ref_value))));
  }
  return changes;
};
