// @ts-check
import { full_date, dayLabels } from '../trends/dates';

/** @import { Commit, MetricInfo } from "../api/types" */
/** A line: the positions of commits, and their values
 * @typedef {Array<[number, number | null | undefined]>} Points */

// The y axis of the charts of a metric over commits (CommitsEvolution): its unit, unless the values are relative to
// the first commit (@100), which have none.
/** @type {(metric: MetricInfo | undefined, relative: boolean) => string} */
export const yAxisSuffix = (metric, relative) => (relative ? '' : (metric?.suffix || ''));

// Whether a commit's batch has every metric, aggregated: the branch chart leaves out the commits that don't, instead
// of drawing a gap
/** @type {(commit: Commit | null | undefined, batch_label: string, metrics: string[], aggregation: string) => boolean} */
export const hasAllMetrics = (commit, batch_label, metrics, aggregation) => {
  const batch = commit?.batches?.[batch_label];
  if (batch === undefined)
    return false;
  return metrics.every(metric => {
    const value = batch.aggregated_metrics?.[`${metric}_${aggregation}`];
    return value !== undefined && value !== null;
  });
};

// The sum of a metric over a batch's runs, e.g. the number of tests of a commit when each run is a suite of tests.
// Like the backend's `{metric}_sum` (backend/models/Batch.py): values that aren't numbers are left out, and without
// any number there is no sum.
/** @type {(values: any[]) => number | null} */
export const sum = values => {
  const numbers = values.filter(x => typeof x === 'number' && !isNaN(x));
  return numbers.length === 0 ? null : numbers.reduce((a, b) => a + b, 0);
};

// A true/false option of the charts from the URL's query (?relative=false), or its default when the URL doesn't say
/** @type {(params: URLSearchParams, name: string, fallback: unknown) => boolean} */
export const queryFlag = (params, name, fallback) => {
  const value = params.get(name);
  if (value === null)
    return !!fallback;
  return value.toLowerCase() === 'true';
};

// The x axis: commit after commit, oldest on the left, one step each, like the tests and benchmarks' charts
// (src/trends/): commits minutes apart and weeks apart are as far from each other. The commits, oldest first, and
// each one's position.
/** @template {Pick<Commit, "id" | "authored_datetime">} C @param {C[]} commits */
export const commitsInOrder = commits => {
  const sorted = [...commits].sort((a, b) => /** @type {any} */ (new Date(/** @type {string} */ (a.authored_datetime))) - /** @type {any} */ (new Date(/** @type {string} */ (b.authored_datetime))));
  return { sorted, position: new Map(sorted.map((commit, index) => [commit.id, index])) };
};

// At most `max` ticks, the latest commit's always, labeled by day (trends/dates.js). {tickvals, ticktext}
/** @param {Array<Pick<Commit, "id" | "authored_datetime">>} sorted */
export const commitTicks = (sorted, max = 10) => {
  const count = sorted.length;
  const every = Math.max(1, Math.ceil(count / max));
  const tickvals = [];
  for (let i = count - 1; i >= 0; i -= every) tickvals.unshift(i);
  return { tickvals, ticktext: dayLabels(tickvals.map(i => ({ id: sorted[i].id, date: sorted[i].authored_datetime }))) };
};

// What hovering a point says of its commit: "f23c2da · Dec 8 · sharpen: clamp the boost", escaped (Plotly reads
// some HTML in hover labels)
/** @param {Partial<Commit>} commit */
export const commitHoverText = commit => [
  (commit.id ?? '').slice(0, 7),
  full_date(commit.authored_datetime),
  (commit.message ?? '').split('\n')[0].slice(0, 80),
].filter(Boolean).join(' · ').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

// A test's name in the legend: its input, then its configuration, "chart.txt (base)"
/** @param {string} test_input_path @param {any} configurations */
export const testName = (test_input_path, configurations) => {
  const parts = (Array.isArray(configurations) ? configurations : (configurations ? [configurations] : []))
    .map(c => typeof c === 'string' ? c : JSON.stringify(c));
  return parts.length > 0 ? `${test_input_path} (${parts.join(' ')})` : `${test_input_path}`;
};

// Whether a target can be drawn without flattening the values: they keep a fifth of the height. The chart makes room for
// its line, and a target far from the values says less than how they move. When they're all the same, there is nothing to flatten.
// `range`: rangeWithoutEarlyOutliers' if any. is_log: what is far depends on the scale.
/**
 * @param {Points[]} series
 * @param {number} target
 * @param {{ range?: number[], is_log?: boolean }} [options]
 */
export const targetFits = (series, target, { range, is_log = false } = {}) => {
  if (is_log && target <= 0) return false;
  /** @type {(value: number) => number} */
  const scaled = value => is_log ? Math.log10(value) : value;
  let [min, max] = range ?? [Infinity, -Infinity];
  if (!range)
    for (const [, value] of series.flat())
      if (typeof value === 'number' && Number.isFinite(value) && (!is_log || value > 0)) {
        min = Math.min(min, scaled(value));
        max = Math.max(max, scaled(value));
      }
  const at = scaled(target);
  return !(max > min) || Math.max(max, at) - Math.min(min, at) <= 5 * (max - min);
};

// The range of the y axis, when the first commits have a few extreme values that would flatten all the others: a
// benchmark that took a second before it was fixed, then a few ms for years. {range, left_out}: how many commits have
// values outside of it, and the farthest one: the chart says so. null: every value fits, or is worth its room.
// Only the first commits: a jump later on, recent or not, is what people look for, and stays in full. That's why it's
// not a log scale either: it would shrink those jumps, and still flatten 3 to 5 ms next to a second.
// `series`: [[position, value]...] of each line, positions are the commits' (commitsInOrder). `always`: values that
// stay in the range, e.g. the target.
/** @param {Points[]} series @param {number[]} [always] */
export const rangeWithoutEarlyOutliers = (series, always = []) => {
  const points = /** @type {Array<[number, number]>} */ (series.flat().filter(([, value]) => typeof value === 'number' && Number.isFinite(value)));
  const positions = [...new Set(points.map(([position]) => position))].sort((a, b) => a - b);
  // with fewer commits, there is no telling what is usual
  if (positions.length < 8) return null;
  /** @type {(position: number) => number[]} */
  const extent_from = position => points.reduce(([min, max], [at, value]) => at < position ? [min, max] : [Math.min(min, value), Math.max(max, value)],
    [Math.min(...always), Math.max(...always)]);
  /** @type {(extent: number[]) => number} */
  const span = ([min, max]) => max - min;
  const max_start = Math.min(5, Math.max(2, Math.ceil(positions.length / 10)));
  let extent = extent_from(positions[0]);
  let found = false;
  for (let count = 1; count <= max_start; count++) {
    const rest = extent_from(positions[count]);
    // the others would have less than a fifth of the height. When they're all the same, a flat line says it all.
    if (span(rest) > 0 && span(extent) >= 5 * span(rest)) {
      extent = rest;
      found = true;
    }
  }
  if (!found) return null;
  const pad = 0.1 * span(extent);
  // like the other charts, no room under 0 for what can't be negative
  const [min, max] = extent;
  const [low, high] = [min >= 0 && min - pad < 0 ? 0 : min - pad, max + pad];
  const outside = points.filter(([, value]) => value < low || value > high);
  /** @type {(value: number) => number} */
  const distance = value => Math.max(low - value, value - high);
  return {
    range: [low, high],
    left_out: {
      commits: new Set(outside.map(([position]) => position)).size,
      value: outside.reduce((farthest, [, value]) => distance(value) > distance(farthest) ? value : farthest, outside[0][1]),
    },
  };
};
