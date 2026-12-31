// @ts-check
// How runs are sorted on the commit page: by their name, batch, database, status, configuration, id, storage,
// a metric, how much a metric changed vs the reference run (`change:<metric>`), or a tuning parameter. Ties are broken by name, then id, so the order is always the same.
// By default what needs a look comes first (`attention`, see attention.js), when runs can be compared or some failed.
// Text sorts A to Z by default, metrics worst first, other numbers largest first: `sort_order` (1: ascending,
// -1: descending) is only in the URL when users chose it.
import { get as _get } from "es-toolkit/compat";

import { runName, is_pipeline } from "../utils/runName";
import { configurationSummary } from "../configurations/tokens";
import { diff_cell, is_absolute } from "../utils/compare";
import { compared_run } from "../utils/annotationsChange";
import { misses_targets } from "../metrics/missed";
import { compare_attention } from "./attention";
/** @import { Attention, ComparedRun, MetricInfo, Run, RunRef } from "../api/types" */
/** @typedef {Record<string, MetricInfo>} Definitions */
/** @typedef {(output: ComparedRun, output_ref: Run | undefined, metric: string) => number | undefined} Spread */


// e.g. frame_2 before frame_10, case-insensitive
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

// failed first when ascending, then those that miss their targets: they're what users look for
/** @param {Run} output */
const status_rank = output => output.is_failed ? 0 : misses_targets(output) ? 1 : output.is_running ? 2 : output.is_pending ? 3 : 4;

// What we sort by, besides metrics and tuning parameters. Metrics win over them: a project may have a "status" metric.
/** @type {Record<string, { label: string, value?: (output: Run, id: string) => any, text?: boolean }>} */
export const run_sort_keys = {
  attention: { label: 'What changed' },
  test_input_path: { label: 'Name', value: output => runName(output), text: true },
  'data.batch': { label: 'Batch', value: output => output.data?.batch, text: true },
  test_input_database: { label: 'Database', value: output => output.test_input_database, text: true },
  status: { label: 'Status', value: status_rank },
  configuration: { label: 'Configuration', value: output => configurationSummary(output) || undefined, text: true },
  // integer ids are in creation order; public ids aren't (servers that hide integer ids send only them): their date is
  id: { label: 'Run id', value: (output, id) => { const n = Number(output.id ?? id); return Number.isFinite(n) ? n : Date.parse(output.created_date) || undefined; } },
  'data.storage': { label: 'Storage', value: output => output.data?.storage },
};

// Sorting by how much a metric changed vs the runs' reference runs: `change:psnr`
const change_prefix = 'change:';
/** @param {string} metric */
export const change_key = metric => `${change_prefix}${metric}`;
// the metric of a change key, else null
/** @type {(sort_by: string | undefined) => string | null} */
export const changed_metric = sort_by => typeof sort_by === 'string' && sort_by.startsWith(change_prefix) ? sort_by.slice(change_prefix.length) : null;
// How much a run's metric changed vs its reference run's: the size of the relative change the Metrics diff shows,
// whichever way; from 0, any change is larger than all others (Infinity). In the metric's unit for those whose changes
// are (`metric`: its definition). Nothing without both values.
/** @type {(value: unknown, ref_value: unknown, metric?: MetricInfo) => number | undefined} */
export const change_size = (value, ref_value, metric) => {
  if (typeof value !== 'number' || typeof ref_value !== 'number' || !Number.isFinite(value) || !Number.isFinite(ref_value)) return undefined;
  const { delta, delta_relative } = diff_cell(value, ref_value);
  if (is_absolute(metric)) return Math.abs(delta);
  return delta_relative === null ? Infinity : Math.abs(delta_relative);
};

// e.g. "Name", "PSNR", "Change of PSNR"
/** @type {(sort_by: string, available_metrics?: Definitions) => string} */
export const sort_label = (sort_by, available_metrics = {}) => {
  const metric = changed_metric(sort_by);
  if (metric !== null) return `Change of ${available_metrics[metric]?.label ?? metric}`;
  return run_sort_keys[sort_by]?.label ?? available_metrics[sort_by]?.label ?? sort_by;
};

// whether a metric says which way is better. Runs' own keys win nothing here: only metrics have a definition
/** @type {(sort_by: string, available_metrics?: Definitions) => boolean | null | undefined} */
const direction_of = (sort_by, available_metrics) => available_metrics?.[sort_by]?.smaller_is_better;

// [ascending, descending]
/** @type {(sort_by: string, available_metrics?: Definitions) => [string, string]} */
export const order_labels = (sort_by, available_metrics) => {
  if (sort_by === 'attention') return ['Needs a look first', 'Needs a look last'];
  if (changed_metric(sort_by) !== null) return ['Smallest change first', 'Largest change first'];
  if (sort_by === 'status') return ['Failed first', 'Succeeded first'];
  if (sort_by === 'id') return ['Oldest first', 'Newest first'];
  if (sort_by === 'data.storage') return ['Smallest first', 'Largest first'];
  if (run_sort_keys[sort_by]?.text) return ['A to Z', 'Z to A'];
  const smaller_is_better = direction_of(sort_by, available_metrics);
  if (smaller_is_better === true) return ['Lowest (best) first', 'Highest (worst) first'];
  if (smaller_is_better === false) return ['Lowest (worst) first', 'Highest (best) first'];
  return ['Lowest first', 'Highest first'];
};

// What needs a look and failed runs first, text A to Z; metrics worst first when they say which way is better; other
// numbers (ids, storage...) largest first. available_metrics: the metrics' definitions
/** @type {(sort_by: string, available_metrics?: Definitions) => 1 | -1} */
export const default_sort_order = (sort_by, available_metrics) => {
  if (direction_of(sort_by, available_metrics) === false) return 1;
  return run_sort_keys[sort_by]?.text || sort_by === 'status' || sort_by === 'attention' ? 1 : -1;
};
/** @type {(sort_by: string, sort_order: number | string | undefined, available_metrics?: Definitions) => 1 | -1} */
export const effective_sort_order = (sort_by, sort_order, available_metrics) => {
  const order = Number(sort_order);
  return order === 1 || order === -1 ? order : default_sort_order(sort_by, available_metrics);
};

// Without a choice: what needs a look first, when it says something (`has_attention`: some runs have a reference run,
// or failed). Else the project's default metric. Else, when the runs come from several batches of qaboard.yaml, by
// batch, like their names (see components/runNames.jsx); else by name.
/** @type {(outputs: Run[], default_metric: string | null | undefined, has_attention?: boolean) => string} */
export const default_sort_by = (outputs, default_metric, has_attention = false) => {
  if (has_attention) return 'attention';
  if (default_metric) return default_metric;
  const batches = new Set();
  for (const output of outputs) {
    if (output?.data?.batch) batches.add(output.data.batch);
    if (batches.size > 1) return 'data.batch';
  }
  return 'test_input_path';
};

// ref_outputs: the reference's runs, by id: runs' `reference_id` says which they're compared with
// spread(output, output_ref, metric): with it, a change is how far apart the results shown are (src/comparison/sides.js)
/** @type {(output: ComparedRun, id: string, sort_by: string, ref_outputs?: Record<string, Run>, spread?: Spread, available_metrics?: Definitions) => any} */
export const sort_value = (output, id, sort_by, ref_outputs, spread, available_metrics) => {
  const changed = changed_metric(sort_by);
  if (changed !== null) {
    const output_ref = ref_outputs?.[/** @type {RunRef} */ (output.reference_id)];
    return spread ? spread(output, output_ref, changed) : change_size(output.metrics?.[changed], compared_run(output, output_ref)?.metrics?.[changed], available_metrics?.[changed]);
  }
  const metric = output.metrics?.[sort_by];
  if (metric !== undefined && metric !== null) return metric;
  const key = run_sort_keys[sort_by];
  // "attention" has none: a project's default metric can have its name
  if (key?.value) return key.value(output, id);
  return output.params?.[sort_by] ?? _get(output.params, sort_by) ?? _get(output, sort_by);
};

/** @param {unknown} value */
const missing = value => value === undefined || value === null || value === '' || (typeof value === 'number' && Number.isNaN(value));
/** @type {(a: any, b: any) => number} */
export const compare_values = (a, b) => typeof a === 'number' && typeof b === 'number'
  ? (a === b ? 0 : a - b)  // Infinity - Infinity is NaN
  : collator.compare(typeof a === 'object' ? JSON.stringify(a) : String(a), typeof b === 'object' ? JSON.stringify(b) : String(b));

// The ids, sorted. Runs without a value come last, whatever the order, e.g. runs without a reference run when sorting
// by a change. ref_outputs: the reference's runs, to sort by a change. spread: see sort_value.
// available_metrics: the metrics' definitions, for the default order.
/**
 * @type {(ids: string[], outputs: Record<string, ComparedRun>, sort_by: string, sort_order: number | string | undefined,
 *   ref_outputs?: Record<string, Run>, spread?: Spread, available_metrics?: Definitions) => string[]}
 */
export const sorted_ids = (ids, outputs, sort_by, sort_order, ref_outputs, spread, available_metrics) => {
  const order = effective_sort_order(sort_by, sort_order, available_metrics);
  const values = new Map(ids.map(id => [id, sort_value(outputs[id], id, sort_by, ref_outputs, spread, available_metrics)]));
  const names = new Map(ids.map(id => [id, runName(outputs[id])]));
  return [...ids].sort((ka, kb) => {
    const a = values.get(ka);
    const b = values.get(kb);
    if (missing(a) !== missing(b)) return missing(a) ? 1 : -1;
    const by_value = missing(a) ? 0 : order * compare_values(a, b);
    if (by_value !== 0) return by_value;
    return collator.compare(/** @type {string} */ (names.get(ka)), /** @type {string} */ (names.get(kb))) || compare_values(Number(ka), Number(kb));
  });
};

// Pipelines first, else in the same order: they started the other runs, and their results are about all of them. In each
// section, not before all sections: they have metrics of their own, and what they say may need a look less than other runs.
/** @type {(ids: string[], outputs: Record<string, Run>) => string[]} */
export const pipelines_first = (ids, outputs) => [...ids.filter(id => is_pipeline(outputs[id])), ...ids.filter(id => !is_pipeline(outputs[id]))];

// The ids, those that need a look first. `attention`: Map(id => attention_of). Ties: in the order of `ids`, which
// callers sort first by what they'd show without a reference (the default metric, the batch, the name).
/** @type {(ids: string[], attention: Map<string, Attention>, sort_order: number | string | undefined) => string[]} */
export const sorted_by_attention = (ids, attention, sort_order) => {
  const order = effective_sort_order('attention', sort_order);
  return [...ids].sort((a, b) => order * compare_attention(/** @type {Attention} */ (attention.get(a)), /** @type {Attention} */ (attention.get(b))));
};
