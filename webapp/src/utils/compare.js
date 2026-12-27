// The numbers of the commit page's Summary and Metrics diff views.
// The backend computes the same for GET /api/v1/commit/<sha>/compare, that `qa gate` uses (backend/backend/compare.py):
// both are tested against tests/fixtures/metrics-compare.json. Change one, change the other.
import { median } from "../utils";
import { has_tolerance, within_tolerance } from "./tolerance";


// Metric values that are numbers: not strings like badges, nor missing values, nor booleans like is_failed
export const is_number = x => typeof x === 'number' && Number.isFinite(x);

// Whether two runs have the same value: also for rich metrics, objects like {text: "ok", icon: "tick"}
export const is_same_value = (a, b) => a === b || JSON.stringify(a) === JSON.stringify(b);

export const metric_values = (outputs, key) => {
  // a loop: pages read them for each metric of thousands of runs, each time a filter changes
  const values = [];
  for (const { metrics } of outputs) if (is_number(metrics?.[key])) values.push(metrics[key]);
  return values;
};


// The finished runs of a batch its filter keeps, without the iterations of an optimization
export const finished_runs = batch => (batch?.filtered?.outputs ?? [])
  .map(id => batch.outputs[id])
  .filter(o => !o.is_pending && o.output_type !== "optim_iteration");

// The runs the Summary aggregates: the finished runs, and the reference runs they are matched with (`reference_id`, see
// src/matching/match.js), like the Metrics diff. refs: for each new run, its own, or undefined. outputs_ref: those, each once.
// The numbers are over them input by input: compared_values.
// Runs that failed are left out, on both sides, unless count_failed: their metrics are what they sent before. failed_new,
// failed_ref: those runs, each once, counted or not.
// People can count all the reference's runs instead: `counts_all` in src/comparison/summary.js.
// The quality gate's medians are over all the reference's runs on the same inputs: `median` in backend/backend/compare.py.
export const summary_outputs = (new_batch, ref_batch, { count_failed = false } = {}) => {
  const finished = finished_runs(new_batch);
  const reference_of = o => {
    const run = ref_batch.outputs[o.reference_id];
    return run && !run.is_pending ? run : undefined;
  };
  const counts = o => count_failed || !o.is_failed;
  const outputs_new = finished.filter(counts);
  const refs = outputs_new.map(reference_of).map(o => o && counts(o) ? o : undefined);
  return {
    outputs_new, outputs_ref: [...new Set(refs)].filter(Boolean), refs,
    failed_new: finished.filter(o => o.is_failed),
    failed_ref: [...new Set(finished.map(reference_of))].filter(o => o?.is_failed),
  };
};

// The values of a metric that the Summary's numbers are over: { new_values, ref_values }. Input by input, each new run and the
// reference run it's matched with. When a sweep has more runs on some inputs, the reference's count as often: if each run
// equals its reference, nothing changed. New runs without one are left out, unless none has one.
// Totals are over all the runs, each once: counts of tests add up.
// Like compared_values in backend/backend/compare.py.
export const compared_values = ({ outputs_new, outputs_ref, refs }, metric) => {
  const { key } = metric;
  if (summary_aggregation(metric) === 'sum') return { new_values: metric_values(outputs_new, key), ref_values: metric_values(outputs_ref, key) };
  const new_values = [], ref_values = [];
  outputs_new.forEach((output, i) => {
    const value = output.metrics?.[key], ref_value = refs[i]?.metrics?.[key];
    if (!is_number(value) || !is_number(ref_value)) return;
    new_values.push(value);
    ref_values.push(ref_value);
  });
  return new_values.length > 0 ? { new_values, ref_values } : { new_values: metric_values(outputs_new, key), ref_values };
};


// The parameters that differ between these runs (the Summary warns that it aggregates them together), e.g. a tuning
// sweep's. Parameters all the runs share, like the model's name, don't count. Only for the web app.
export const mixed_parameters = outputs => {
  const values = {};
  const collect = (params, prefix) => Object.entries(params ?? {}).forEach(([key, value]) => {
    const key_ = prefix ? `${prefix}.${key}` : key;
    if (value !== null && typeof value === "object") collect(value, key_);
    else (values[key_] ??= new Set()).add(JSON.stringify(value));
  });
  outputs.forEach(o => collect(o.params, ''));
  return Object.keys(values).filter(k => values[k].size > 1 || outputs.some(o => !has_key(o.params, k)));
};

const has_key = (params, key) => {
  let value = params;
  for (const part of key.split('.')) {
    if (value === null || typeof value !== "object" || !(part in value)) return false;
    value = value[part];
  }
  return true;
};

// The share of runs that meet the metric's target, null without a target, or when we don't know which way is better
export const pass_rate = (values, metric) => {
  if (!is_number(metric.target) || values.length === 0)
    return null;
  if (metric.smaller_is_better === null || metric.smaller_is_better === undefined)
    return null;
  const passed = metric.smaller_is_better ? values.filter(x => x <= metric.target) : values.filter(x => x >= metric.target);
  return passed.length / values.length;
};

// Whether a value misses the metric's target. Never without a target, or when we don't know which way is better.
// Values and targets are both in the metric's own unit, before its `scale`
export const misses_target = (value, metric) => is_number(value) && pass_rate([value], metric) === 0;


// A change between two values: a run's and its reference run's, or the Summary's two numbers. All the views use it.
// delta_relative: like the backend's (relative_change in backend/backend/compare.py). Relative to the reference's magnitude,
// so that its sign says if the metric went up or down, also for negative values (dB, slack, energies). null from a reference
// of 0 with a change: a relative change from 0 means nothing. 0 from 0 to 0. Nothing is added to the reference to avoid
// dividing by 0: metrics can be tiny (a bit error rate of 1e-6), and their changes would look small.
// tolerated: whether it's within the metric's tolerance. Only with its definition, `metric`, and if it has one.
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
export const is_absolute = metric => metric?.change === 'absolute';
export const reads_as_percent = (delta_relative, metric) => !is_absolute(metric) && is_number(delta_relative) && Math.abs(delta_relative) <= max_relative;

// Which way a change goes: 'better' | 'worse' | 'same' | 'changed' (we don't know which way is better).
// Too small to matter is the 'same': within the metric's tolerance (diff_cell needs its definition), else up to `threshold`,
// 1% except for pass/fail metrics. From 0 a change has no relative size: any change counts.
export const change_direction = ({ delta, delta_relative, tolerated }, metric, threshold = metric.target_passfail ? 0 : 0.01) => {
  const size = delta_relative ?? Math.sign(delta);
  if (size === 0 || (tolerated ?? Math.abs(size) <= threshold)) return 'same';
  if (metric.smaller_is_better === null || metric.smaller_is_better === undefined) return 'changed';
  return (size < 0) === metric.smaller_is_better ? 'better' : 'worse';
};


// How a metric's values over the runs make one number, on every page: the `aggregation` of its definition, else the average.
// Like aggregation_of in qaboard/metrics.py. Not the quality gate's default, the median: its rules have their own `aggregate`.
export const summary_aggregation = metric => Object.hasOwn(aggregations, metric?.aggregation ?? '') ? metric.aggregation : 'average';
const sum = values => values.reduce((total, value) => total + value, 0);
// The geometric mean: the average of ratios. It has no meaning with zeros or negative values: null
export const geomean = values => values.length > 0 && values.every(value => value > 0) ? Math.exp(sum(values.map(Math.log)) / values.length) : null;
const aggregations = {
  median,
  average: values => values.length > 0 ? sum(values) / values.length : null,
  sum: values => values.length > 0 ? sum(values) : null,
  geomean,
};
export const AGGREGATIONS = ['average', 'median', 'geomean', 'sum'];
// In words, for people
export const aggregation_name = aggregation => aggregation === 'geomean' ? 'geometric mean' : aggregation;

// The Summary's numbers for a metric: each side's value over its runs, their change, and the share of runs that meet the target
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
// Map(key => change), -1 without reference values, only for metrics with values. Orders those the Summary picks (keyMetrics.js).
// summary: summary_outputs(), metrics: their definitions
export const metric_changes = (summary, keys, metrics = {}) => {
  const changes = new Map();
  for (const key of keys) {
    const { new_values, ref_values } = compared_values(summary, { ...metrics[key], key });
    if (new_values.length === 0) continue;
    const { new_value, ref_value, delta } = ref_values.length > 0 ? summary_stats(new_values, ref_values, metrics[key] ?? {}) : {};
    // relative to the larger of both: also when the reference is 0
    changes.set(key, ref_values.length === 0 ? -1 : !delta ? 0 : Math.abs(delta) / Math.max(Math.abs(new_value), Math.abs(ref_value)));
  }
  return changes;
};
