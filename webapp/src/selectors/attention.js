// @ts-check
// What changed in each run vs its reference run, and so which runs need a look first: the page's default order, its
// sections, the marks of its rail, the edges of its tiles. The one place that decides it; design: docs/design/exploring-runs.md
// Pure functions. Numbers come from diff_cell, like the Metrics diff's.
import { change_direction, diff_cell } from "../utils/compare";
import { automatic_metrics } from "../metrics/keyMetrics";
import { missed_of } from "../metrics/missed";
import { metric_info } from "../metrics/metricDefinitions";
import { is_number } from "../utils/types";
import { compared_run } from "../utils/annotationsChange";

/** @import { AttentionKind, Attention, ComparedRun, MetricChange, MetricInfo, Metrics, NoRun, Run } from "../api/types" */
/** @typedef {NonNullable<Attention["reasons"]>[number]} Reason */
/** @typedef {{ smaller_is_better?: boolean | null, target?: number | null } | undefined} Direction */

// From what needs a look to what can be skipped. `folded`: starts folded on the page. `run_label`: for one run.
/** @type {Record<AttentionKind, { label: string, run_label?: string, folded?: boolean }>} */
export const attention_kinds = {
  failed: { label: 'Failed' },
  // they work, and aren't good enough: with or without a reference (src/metrics/missed.js)
  missed: { label: 'Miss their targets', run_label: 'Misses its targets' },
  regressed: { label: 'Regressed' },
  // metrics that don't say which way is better
  changed: { label: 'Changed' },
  improved: { label: 'Improved' },
  // its area was redrawn since the reference ran, or it's another one: the numbers are about two crops
  area: { label: 'Not the same area' },
  // someone changed the annotations since the reference ran, or it got others: the numbers are against two ground truths
  annotations: { label: 'Not the same annotations' },
  // no matching run in the reference: a new test, another configuration...
  unmatched: { label: 'Without a reference run' },
  // they have a reference run, but no metric in common: nothing says whether they changed
  uncompared: { label: 'No metrics to compare' },
  pending: { label: 'Waiting or running' },
  // within the metrics' tolerance, or tiny. Not "within noise": we don't measure it (docs/quality-ledger-plan.md)
  small: { label: 'Small changes', folded: true },
  // their metrics, not their files: we only know the files of the cards that loaded theirs
  same: { label: 'Same metrics', folded: true },
};
export const attention_order = /** @type {AttentionKind[]} */ (Object.keys(attention_kinds));
/** @type {Record<string, number>} */
const rank = Object.fromEntries(attention_order.map((kind, index) => [kind, index]));

// Relative changes up to this are "small", for metrics without a tolerance: the project knows better. Low on purpose, small changes start folded: 0.2% of a 40 dB PSNR is 0.08 dB,
// but 1% would hide a loss of 0.4 dB.
export const small_change = 0.002;

// The metrics that decide: those the project summarizes its results with, else its main ones, its default one, all of
// them, or what the runs have when it declares none. Runtimes listed only among the main metrics don't make every run a regression.
/** @type {(metrics: Partial<Metrics> | null | undefined, used_metrics?: Set<string>) => string[]} */
export const attention_metrics = (metrics, used_metrics) => {
  const { summary_metrics, main_metrics, default_metric, available_metrics } = metrics ?? {};
  // undeclared metrics count when nothing is declared: runs that log values say when they change
  const undeclared = [...(used_metrics ?? [])].filter(key => key !== 'is_failed' && !key.startsWith('.')).sort();
  const candidates = [summary_metrics, main_metrics, default_metric && [default_metric], Object.keys(available_metrics ?? {}), undeclared];
  for (const keys of candidates) {
    const usable = (Array.isArray(keys) ? keys : []).filter(key => !automatic_metrics.has(key) && (!used_metrics || used_metrics.has(key)));
    if (usable.length > 0) return usable;
  }
  return [];
};

/** @param {Direction} info @returns {info is NonNullable<Direction> & { smaller_is_better: boolean }} */
const has_direction = info => info?.smaller_is_better === true || info?.smaller_is_better === false;
/** @type {(value: unknown, info: Direction) => boolean} */
export const misses_target = (value, info) => is_number(value) && is_number(info?.target) && has_direction(info)
  && (info.smaller_is_better ? value > info.target : value < info.target);

// How a metric changed: { key, delta, delta_relative, size, direction, notable, tolerated }. null without both values.
// size: of the relative change; from 0 any change is larger than all others. direction: 'worse', 'better', or null.
// notable: more than a small change. tolerated: within the metric's tolerance, undefined without one.
/** @type {(key: string, value: unknown, ref_value: unknown, info: MetricInfo | undefined) => MetricChange | null} */
export const metric_change = (key, value, ref_value, info) => {
  if (!is_number(value) || !is_number(ref_value)) return null;
  const change = diff_cell(value, ref_value, info);
  const { delta, delta_relative } = change;
  const size = delta_relative === null ? Infinity : Math.abs(delta_relative);
  const direction = delta === 0 || !has_direction(info) ? null : (delta < 0) === info.smaller_is_better ? 'better' : 'worse';
  return {
    ...change, key, size, direction,
    notable: change_direction(change, info ?? {}, small_change) !== 'same',
  };
};

/** @type {(output: Run, output_ref: Run, keys: string[], available_metrics: Record<string, MetricInfo>) => MetricChange[]} */
const changes_of = (output, output_ref, keys, available_metrics) => keys
  .map(key => metric_change(key, output.metrics?.[key], output_ref.metrics?.[key], metric_info(available_metrics, key)))
  .filter(change => change !== null);

/** @param {MetricChange[]} changes */
const largest_first = changes => changes.toSorted((a, b) => a.size === b.size ? 0 : b.size - a.size);
/** @type {(changes: MetricChange[]) => MetricChange | null} */
const largest = changes => changes.reduce((max, change) => !max || change.size > max.size ? change : max, /** @type {MetricChange | null} */ (null));

// Whether the reference run misses the same: from its metrics for a target (maybe nothing was saved with it, when it's
// older or its target was other), else the same reason
/** @type {(output_ref: Run, reason: Reason) => boolean} */
const reference_misses = (output_ref, reason) => 'metric' in reason
  ? misses_target(output_ref.metrics?.[/** @type {string} */ (reason.metric)], reason)
  : missed_of(output_ref).some(other => other.reason === reason.reason);

// The change says if it gets worse, or closer to its targets: not a reason to look at it, so only what gets worse orders them
/**
 * @param {(kind: AttentionKind, rest?: Partial<Attention>) => Attention} result
 * @param {{ reasons: Reason[], output: Run, output_ref?: Run | NoRun, keys: string[], available_metrics: Record<string, MetricInfo> }} context
 * @returns {Attention}
 */
const missed_result = (result, { reasons, output, output_ref, keys, available_metrics }) => {
  if (!output_ref || output_ref.id === undefined || output_ref.is_pending || output_ref.is_running) return result('missed', { reasons });
  if (output_ref.is_failed) return result('missed', { reasons, fixed: true });
  const known = reasons.filter(reason => reference_misses(output_ref, reason));
  const changes = changes_of(output, output_ref, keys, available_metrics).filter(({ notable }) => notable);
  const change = largest(changes.filter(c => c.direction === 'worse')) ?? largest(changes.filter(c => c.direction === 'better'));
  return result('missed', {
    reasons: [...reasons.filter(reason => !known.includes(reason)), ...known],
    like_reference: known.length === reasons.length,
    change,
  });
};

/**
 * { kind, change, others, missed, like_reference, fixed }
 * - kind: a key of attention_kinds.
 * - change: the change that decided (metric_change), or null. The largest regression when there is one: a run whose
 *   PSNR improves and whose halos get worse needs a look.
 * - others: the other changes the same way, the largest first.
 * - missed: the key of a target it misses and its reference run met, or null: it's a regression, however small, unless
 *   the project tolerates it.
 *   Only for goals: runs that miss a pass/fail target are `missed` runs.
 * - reasons: of `missed` runs, what they miss (missed_of), what their reference run didn't miss first.
 * - like_reference: it failed or misses its targets, and so did its reference run, for the same reasons: nothing new.
 * - fixed: it works, and its reference run failed.
 * keys: attention_metrics(). available_metrics: their definitions (smaller_is_better, target).
 * @type {(output: Run & Partial<Pick<ComparedRun, "reference_mismatch">>, output_ref: Run | NoRun | undefined, keys: string[], available_metrics?: Record<string, MetricInfo>) => Attention}
 */
export const attention_of = (output, output_ref, keys, available_metrics = {}) => {
  /** @type {(kind: AttentionKind, rest?: Partial<Attention>) => Attention} */
  const result = (kind, rest) => ({ kind, change: null, others: [], missed: null, reasons: null, like_reference: false, fixed: false, ...rest });
  if (output.is_failed) return result('failed', { like_reference: !!output_ref?.is_failed });
  if (output.is_pending || output.is_running) return result('pending');
  const reasons = missed_of(output);
  if (reasons.length > 0) return missed_result(result, { reasons, output, output_ref: compared_run(output, output_ref), keys, available_metrics });
  if (!output_ref || output_ref.id === undefined) return result('unmatched');
  if (!compared_run(output, output_ref)) return result(output.reference_mismatch?.region ? 'area' : 'annotations');
  // it works again
  if (output_ref.is_failed) return result('improved', { fixed: true });
  if (output_ref.is_pending || output_ref.is_running) return result('uncompared');

  const changes = changes_of(output, output_ref, keys, available_metrics);
  // nothing to compare: we can't say that it's the same
  if (changes.length === 0) return result('uncompared');

  const missed = changes.filter(({ key, tolerated }) => !tolerated && misses_target(output.metrics[key], available_metrics[key])
    && !misses_target(output_ref.metrics[key], available_metrics[key]));
  if (missed.length > 0) {
    const change = /** @type {MetricChange} */ (largest(missed));
    return result('regressed', { change, missed: change.key, others: largest_first(changes.filter(c => c.direction === 'worse' && c.notable && c !== change)) });
  }
  const notable = changes.filter(change => change.notable);
  for (const [kind, direction] of /** @type {Array<[AttentionKind, MetricChange["direction"]]>} */ ([['regressed', 'worse'], ['changed', null], ['improved', 'better']])) {
    const matching = notable.filter(change => change.direction === direction);
    if (matching.length > 0) {
      const [change, ...others] = largest_first(matching);
      return result(kind, { change, others });
    }
  }
  const change = /** @type {MetricChange} */ (largest(changes));
  return change.size > 0 ? result('small', { change }) : result('same');
};

/** @param {Attention} attention */
const urgency = ({ kind, change }) => !change || (kind === 'missed' && change.direction !== 'worse') ? 0 : change.size;

// Most urgent first: by kind, then new failures and targets newly missed, then the size of the change.
// 0 for ties: callers break them by name.
/** @type {(a: Attention, b: Attention) => number} */
export const compare_attention = (a, b) => {
  if (a.kind !== b.kind) return rank[a.kind] - rank[b.kind];
  if (a.like_reference !== b.like_reference) return a.like_reference ? 1 : -1;
  if (!!a.missed !== !!b.missed) return a.missed ? -1 : 1;
  const [size_a, size_b] = [urgency(a), urgency(b)];
  return size_a === size_b ? 0 : size_b - size_a;
};

// While a batch runs, its order holds still (see useComparison): whether some of these runs aren't finished, and how
// many would move since the order was `settled`. Both: { [id]: attention_of }
/** @type {(attention: Record<string, Attention>) => boolean} */
export const has_unfinished = attention => Object.values(attention).some(({ kind }) => kind === 'pending');
/** @type {(settled: Record<string, Attention> | undefined, attention: Record<string, Attention>) => number} */
export const nb_moved = (settled, attention) => !settled ? 0
  : Object.keys(attention).filter(id => settled[id] && settled[id].kind !== attention[id].kind).length;
