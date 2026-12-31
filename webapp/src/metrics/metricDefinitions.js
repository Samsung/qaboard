// @ts-check
// How metrics are defined: what the project declares, and defaults for the others
import { guessed_direction } from "./metricDirections";

/** @import { MetricInfo } from "../api/types" */

// Whether smaller values of a metric are better: true or false, null when we don't know.
// Metrics files leave it out when smaller is better. `null` says neither is (e.g. a count of frames).
// The backend does the same (smaller_is_better in backend/backend/compare.py).
/** @type {(m: Record<string, any>) => boolean | null} */
const parse_smaller_is_better = m => {
  const value = m.smaller_is_better;
  if (value === undefined) return true;
  if (value === null) return null;
  if (typeof value === "string") return value.toLowerCase() !== 'false';
  return !!value;
};

// Returns a new mapping of metrics, with defaults for label, scale, suffix...
// Metrics whose key starts with a dot are hidden.
/** @type {(available_metrics: Record<string, any> | null | undefined) => Record<string, MetricInfo>} */
export const metrics_fill_defaults = available_metrics => {
  /** @type {Record<string, MetricInfo>} */
  const filled = {};
  Object.entries(available_metrics || {}).forEach(([key, m]) => {
    if (key.startsWith('.'))
      return;
    m = m ?? {};
    filled[key] = {
      ...m,
      key,
      label: m.label || key,
      short_label: m.short_label || m.label || key,
      scale: m.scale || 1.0,
      suffix: m.suffix || '',
      smaller_is_better: parse_smaller_is_better(m),
      declared: true,
      // `key` is the metric's name here. In definitions it marks the metrics shown first: Metric(..., key=True)
      ...(m.key === true ? { is_key: true } : {}),
    };
  });
  return filled;
}

// Metrics that were not declared are shown as they are, in neutral colors: we don't know which way is better, unless their
// name says it (metrics/metricDirections.js). Then `direction_guessed` is true, and what shows the direction says it's a guess.
// The same object for the same key, so that memoized components don't re-render.
/** @type {Map<string, MetricInfo>} */
const undeclared_metrics = new Map();
/** @type {(key: string) => MetricInfo} */
const undeclared_metric = key => {
  if (!undeclared_metrics.has(key)) {
    const smaller_is_better = guessed_direction(key);
    undeclared_metrics.set(key, { key, label: key, short_label: key, scale: 1.0, suffix: '', smaller_is_better, declared: false, ...(smaller_is_better === null ? {} : { direction_guessed: true }) });
  }
  return /** @type {MetricInfo} */ (undeclared_metrics.get(key));
};

// A metric's definition, declared or not
/** @type {(available_metrics: Record<string, MetricInfo> | null | undefined, key: string) => MetricInfo} */
export const metric_info = (available_metrics, key) => available_metrics?.[key] ?? undeclared_metric(key);

// Run statuses, not metrics. Projects can declare them (`qa init` used to): views don't pick them by default even so.
// Also the steps' statuses that the pipelines projects run in their own run() return, `"step 2: {'batch': ...}": "SUCCESS"`:
// cards show them as steps (components/PipelineSteps.jsx)
const not_metrics = new Set(['is_failed']);
const pipeline_step_status = /^step \d+: [{[]/;
/** @type {(key: string) => boolean} */
export const is_run_status = key => not_metrics.has(key) || pipeline_step_status.test(key);

// The definitions of all the metrics runs have: the declared ones, then the others in alphabetical order
/** @type {(available_metrics: Record<string, MetricInfo> | undefined, used_metrics?: Iterable<string> | null) => Record<string, MetricInfo>} */
export const with_undeclared_metrics = (available_metrics = {}, used_metrics) => {
  const undeclared = [...(used_metrics ?? [])]
    .filter(key => available_metrics[key] === undefined && !is_run_status(key) && !key.startsWith('.'))
    .sort();
  if (undeclared.length === 0) return available_metrics;
  return { ...available_metrics, ...Object.fromEntries(undeclared.map(key => [key, undeclared_metric(key)])) };
};

// The metrics file's definitions, with those declared in code (`metrics_definitions` in the data of commits and
// projects), field by field: see backend/backend/metrics_definitions.py
/** @type {(qatools_metrics: Record<string, any> | null | undefined, definitions: Record<string, any> | null | undefined) => Record<string, any> | null | undefined} */
export const merge_metrics_definitions = (qatools_metrics, definitions) => {
  if (!definitions || Object.keys(definitions).length === 0) return qatools_metrics;
  const available_metrics = { ...qatools_metrics?.available_metrics };
  Object.entries(definitions).forEach(([key, definition]) => {
    available_metrics[key] = { ...available_metrics[key], ...definition };
  });
  return { ...qatools_metrics, available_metrics };
};
