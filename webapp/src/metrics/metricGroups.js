// @ts-check
import { format } from "../utils/numbers";
import { misses_target, summary_aggregation } from "../utils/compare";

/** @import { MetricDefinition } from "../api/schema" */
/** @import { MetricInfo } from "../api/types" */
/** @import { Aggregation } from "../utils/compare" */

// What the metrics' definitions say about how they group (`group`, `part_of`, `aggregation`: qaboard/metrics.py),
// for the app's requests: which metrics lists of commits ask the server to aggregate, and whether a project has
// groups that need its runs. The trends (src/trends/, loaded on demand) draw them.

// Totals, their parts, and what else adds up in their groups (the tests' time): totals first, then parts.
/** @param {Record<string, MetricDefinition>} [definitions] */
export function compositionKeys(definitions = {}) {
  const totals = new Set(Object.values(definitions).map(d => d?.part_of).filter(Boolean));
  const groups = new Set([...totals].map(key => definitions[/** @type {string} */ (key)]?.group).filter(Boolean));
  const keys = Object.keys(definitions).filter(key => totals.has(key) || totals.has(definitions[key]?.part_of)
    || (groups.has(definitions[key]?.group) && !!definitions[key]?.aggregation));
  /** @param {string} key */
  const rank = key => totals.has(key) ? 0 : definitions[key]?.part_of ? 1 : 2;
  return keys.sort((a, b) => rank(a) - rank(b));
}

// Whether some metrics are grouped outside of a total's group, like benchmarks: they can be thousands, the server
// doesn't aggregate them for lists
/** @param {Record<string, MetricDefinition>} [definitions] */
export function hasGroups(definitions = {}) {
  const totals = new Set(Object.values(definitions).map(d => d?.part_of).filter(Boolean));
  const total_groups = new Set([...totals].map(key => definitions[/** @type {string} */ (key)]?.group).filter(Boolean));
  return Object.entries(definitions).some(([key, d]) => !!d?.group && !d.part_of && !totals.has(key) && !total_groups.has(d.group));
}

// Whether some metrics say how they group: the trends can show something (else nothing is computed for them)
/** @type {(definitions?: Record<string, MetricDefinition> | null) => boolean} */
export const describesTrends = (definitions = {}) => Object.values(definitions ?? {}).some(d => !!d?.group || !!d?.part_of);
// A metric the trends show: the other views of the Trends page can leave it to them
/** @type {(definitions: Record<string, MetricDefinition> | null | undefined, key: string) => boolean} */
export const isGrouped = (definitions, key) => !!definitions?.[key]?.group || !!definitions?.[key]?.part_of;

// The one number lists of batches show for the default metric: the batch's total for metrics that add up
// (`aggregation: sum`, e.g. JUnit's test counts: "13 Tests"), the median over its runs for those that ask for it
// (`aggregation: median`, "44 dB median PSNR", or `geomean`), else their average ("43.1 dB avg PSNR").
// {value, aggregation, sum, prefix} or null, from a batch's `aggregated_metrics` ({key}_average, {key}_median, {key}_sum, {key}_geomean:
// _aggregate in backend/backend/models/Batch.py). `prefix` goes before the metric's name.
const headline_prefixes = { sum: '', median: 'median ', average: 'avg ', geomean: 'geomean ' };
/** @type {(info: Partial<MetricInfo> | null | undefined, aggregated?: Record<string, number | null> | null) => { value: number, aggregation: Aggregation, sum: boolean, prefix: string } | null} */
export const headlineAggregate = (info, aggregated = {}) => {
  const aggregation = summary_aggregation(info);
  const value = aggregated?.[`${info?.key}_${aggregation}`];
  return value === undefined || value === null ? null
    : { value, aggregation, sum: aggregation === 'sum', prefix: headline_prefixes[aggregation] };
};

// Whether a batch's average or median misses the metric's target, and the target in words for its tooltip: lists color
// the ones that miss it, like run cards (MetricTag in metrics/MetricTag.jsx). Not by how far they are: relative to
// the target, a dB under it hardly shows. Null when there's nothing to say: no target, or we don't know which way is
// better. Never for totals: targets are for a run's value.
/** @type {(info: Partial<MetricInfo> | null | undefined, value: number | null | undefined) => { misses: boolean, text: string } | null} */
export const aggregateTarget = (info, value) => {
  if (info?.aggregation === 'sum' || typeof value !== 'number' || typeof info?.target !== 'number') return null;
  if (typeof info.smaller_is_better !== 'boolean') return null;
  const target = `${format((info.scale ?? 1) * info.target, { precision: info.precision ?? 3 })}${info.suffix ?? ''}`;
  // averages of runs that are all at the target can be a rounding error away from it: (0.1 + 0.1 + 0.1) / 3 > 0.1
  const at_target = Math.abs(value - info.target) <= 1e-9 * Math.abs(info.target);
  const misses = !at_target && misses_target(value, info);
  return { misses, text: `${misses ? 'misses' : 'meets'} the target, ${info.smaller_is_better ? '≤' : '≥'} ${target}` };
};
