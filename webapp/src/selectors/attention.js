// What changed in each run vs its reference run, and so which runs need a look first: the page's default order, its
// sections, the marks of its rail, the edges of its tiles. The one place that decides it; design: docs/design/exploring-runs.md
// Pure functions. Numbers come from diff_cell, like the Metrics diff's.
import { diff_cell, is_number } from "../utils/compare";
import { automatic_metrics } from "../defaultViews";

// From what needs a look to what can be skipped. `folded`: starts folded on the page.
export const attention_kinds = {
  failed: { label: 'Failed' },
  regressed: { label: 'Regressed' },
  // metrics that don't say which way is better
  changed: { label: 'Changed' },
  improved: { label: 'Improved' },
  // no matching run in the reference: a new test, another configuration...
  unmatched: { label: 'Without a reference run' },
  // they have a reference run, but no metric in common: nothing says whether they changed
  uncompared: { label: 'No metrics to compare' },
  pending: { label: 'Waiting or running' },
  // not "within noise": QA-Board doesn't know the metrics' noise (docs/quality-ledger-plan.md)
  small: { label: 'Small changes', folded: true },
  // their metrics, not their files: we only know the files of the cards that loaded theirs
  same: { label: 'Same metrics', folded: true },
};
export const attention_order = Object.keys(attention_kinds);
const rank = Object.fromEntries(attention_order.map((kind, index) => [kind, index]));

// Relative changes up to this are "small". Low on purpose, small changes start folded: 0.2% of a 40 dB PSNR is 0.08 dB,
// but 1% would hide a loss of 0.4 dB.
export const small_change = 0.002;

// The metrics that decide: those the project summarizes its results with, else its main ones, its default one, all of
// them, or what the runs have when it declares none. Runtimes listed only among the main metrics don't make every run a regression.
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

const has_direction = info => info?.smaller_is_better === true || info?.smaller_is_better === false;
export const misses_target = (value, info) => is_number(value) && is_number(info?.target) && has_direction(info)
  && (info.smaller_is_better ? value > info.target : value < info.target);

// How a metric changed: { key, delta, delta_relative, size, direction }. null without both values.
// size: of the relative change; from 0 any change is larger than all others. direction: 'worse', 'better', or null.
export const metric_change = (key, value, ref_value, info) => {
  if (!is_number(value) || !is_number(ref_value)) return null;
  const { delta, delta_relative } = diff_cell(value, ref_value);
  const size = delta_relative === null ? Infinity : Math.abs(delta_relative);
  const direction = delta === 0 || !has_direction(info) ? null : (delta < 0) === info.smaller_is_better ? 'better' : 'worse';
  return { key, delta, delta_relative, size, direction };
};

const largest = changes => changes.reduce((max, change) => !max || change.size > max.size ? change : max, null);

/**
 * { kind, change, others, missed, like_reference, fixed }
 * - kind: a key of attention_kinds.
 * - change: the change that decided (metric_change), or null. The largest regression when there is one: a run whose
 *   PSNR improves and whose halos get worse needs a look.
 * - others: how many other metrics changed the same way.
 * - missed: the key of a target it misses and its reference run met, or null: it's a regression, however small.
 * - like_reference: it failed, and so did its reference run: nothing new.
 * - fixed: it works, and its reference run failed.
 * keys: attention_metrics(). available_metrics: their definitions (smaller_is_better, target).
 */
export const attention_of = (output, output_ref, keys, available_metrics = {}) => {
  const result = (kind, rest) => ({ kind, change: null, others: 0, missed: null, like_reference: false, fixed: false, ...rest });
  if (output.is_failed) return result('failed', { like_reference: !!output_ref?.is_failed });
  if (output.is_pending || output.is_running) return result('pending');
  if (!output_ref || output_ref.id === undefined) return result('unmatched');
  // it works again
  if (output_ref.is_failed) return result('improved', { fixed: true });
  if (output_ref.is_pending || output_ref.is_running) return result('uncompared');

  const changes = keys
    .map(key => metric_change(key, output.metrics?.[key], output_ref.metrics?.[key], available_metrics[key]))
    .filter(change => change !== null);
  // nothing to compare: we can't say that it's the same
  if (changes.length === 0) return result('uncompared');

  const missed = changes.filter(({ key }) => misses_target(output.metrics[key], available_metrics[key])
    && !misses_target(output_ref.metrics[key], available_metrics[key]));
  if (missed.length > 0) {
    const change = largest(missed);
    return result('regressed', { change, missed: change.key, others: changes.filter(c => c.direction === 'worse' && c.size > small_change && c !== change).length });
  }
  const notable = changes.filter(({ size }) => size > small_change);
  for (const [kind, direction] of [['regressed', 'worse'], ['changed', null], ['improved', 'better']]) {
    const matching = notable.filter(change => change.direction === direction);
    if (matching.length > 0) return result(kind, { change: largest(matching), others: matching.length - 1 });
  }
  const change = largest(changes);
  return change.size > 0 ? result('small', { change }) : result('same');
};

// Most urgent first: by kind, then new failures and targets newly missed, then the size of the change.
// 0 for ties: callers break them by name.
export const compare_attention = (a, b) => {
  if (a.kind !== b.kind) return rank[a.kind] - rank[b.kind];
  if (a.like_reference !== b.like_reference) return a.like_reference ? 1 : -1;
  if (!!a.missed !== !!b.missed) return a.missed ? -1 : 1;
  const [size_a, size_b] = [a.change?.size ?? 0, b.change?.size ?? 0];
  return size_a === size_b ? 0 : size_b - size_a;
};

// While a batch runs, its order holds still (see useComparison): whether some of these runs aren't finished, and how
// many would move since the order was `settled`. Both: { [id]: attention_of }
export const has_unfinished = attention => Object.values(attention).some(({ kind }) => kind === 'pending');
export const nb_moved = (settled, attention) => !settled ? 0
  : Object.keys(attention).filter(id => settled[id] && settled[id].kind !== attention[id].kind).length;
