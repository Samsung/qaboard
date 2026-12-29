// @ts-check
// The metrics to show where there isn't room for all of them: one order for every page. The server's emails and lists,
// and `qa mcp`, have the same rule: qaboard/key_metrics.py, tested on tests/fixtures/key-metrics.json.
// The project's owners choose them on its Quality page, else the code marks them (Metric(..., key=True)), else the metrics
// file lists them: with_key_metrics applies the first two. What isn't here: which of them decide whether a run regressed
// (attention_metrics in selectors/attention.js). Design: docs/rfcs/metrics.md
import { compositionKeys } from "./metricGroups";
import { guessed_direction } from "./metricDirections";
import { metric_info } from "./metricDefinitions";
import { is_number } from "../utils/types";

/** @import { MetricsSettings } from "../api/schema" */
/** @import { MetricInfo, Metrics } from "../api/types" */
/** @typedef {Record<string, MetricInfo>} Definitions */
/** @typedef {Partial<Metrics> | null | undefined} AnyMetrics */

// Every run has them: they say nothing about its results
export const automatic_metrics = new Set(['is_failed', 'compute_time']);

/** @type {(list: unknown) => string[]} */
const names = list => (Array.isArray(list) ? list : []).filter(key => typeof key === 'string' && !key.startsWith('.'));

// What the project lists: its default metric first, then its main metrics, else those of its summary
/** @type {(metrics: AnyMetrics) => string[]} */
const listed_metrics = metrics => [metrics?.main_metrics, metrics?.summary_metrics].map(names).find(list => list.length > 0) ?? [];
/** @type {(metrics: AnyMetrics) => string[]} */
export const chosen_metrics = metrics => {
  const listed = listed_metrics(metrics);
  return listed.length > 0 ? [...new Set([...names([/** @type {Partial<Metrics>} */ (metrics).default_metric]), ...listed])] : [];
};

// Those a run can miss, those with a goal, those that say which way is better, the other declared ones, and undeclared
// ones. Last, the many that groups have (the benchmarks of `qa upload`): not their totals, nor what these add up.
const tiers = { undeclared: 4, grouped: 5 };
/** @type {WeakMap<Definitions, Map<string, number>>} */
const tiers_cache = new WeakMap();
/** @type {(available_metrics: Definitions) => Map<string, number>} */
const tiers_of = available_metrics => {
  if (!tiers_cache.has(available_metrics)) {
    const composition = new Set(compositionKeys(available_metrics));
    tiers_cache.set(available_metrics, new Map(Object.entries(available_metrics).map(/** @returns {[string, number]} */ ([key, info]) => {
      if (info?.declared === false) return [key, tiers.undeclared];
      if (info?.group && !composition.has(key)) return [key, tiers.grouped];
      const has_direction = info?.smaller_is_better !== null;
      if (is_number(info?.target) && has_direction) return [key, info.target_passfail === true ? 0 : 1];
      return [key, has_direction ? 2 : 3];
    })));
  }
  return /** @type {Map<string, number>} */ (tiers_cache.get(available_metrics));
};

// What trainings log: validation, then training, then the rest, learning rates and the machine's load last
/** @param {string} key */
const interest = key => {
  if (/^(val|valid|validation|eval|test)[/_]/i.test(key)) return 0;
  if (/^(train|training)[/_]/i.test(key)) return 1;
  if (/^(system|sys|gpu|cpu)[/_]|(^|[/_])(lr|learning_rate|step|epoch)$/i.test(key)) return 3;
  return 2;
};
/** @type {(a: string, b: string) => number} */
const compare_names = (a, b) => a < b ? -1 : a > b ? 1 : 0;
/** @param {string} key */
const group = key => key.includes('/') ? key.slice(0, key.indexOf('/')) : '';

// Metrics in the order to pick them, whatever the project lists.
// changes: Map(key => how much it changed): among metrics as important, those that changed most come first
/** @type {Definitions} */
const no_metrics = {};
/** @type {(keys: string[], available_metrics: Definitions, changes?: Map<string, number>) => string[]} */
const ordered = (keys, available_metrics, changes) => {
  const tier = tiers_of(available_metrics);
  /** @param {string} key */
  const rank = key => tier.get(key) ?? tiers.undeclared;
  // among undeclared ones, those whose name says which way is better: evo's `rmse` before its `max` and `mean`
  /** @type {(key: string) => any} a boolean, subtracted as 0 or 1 */
  const unknown = key => rank(key) === tiers.undeclared && guessed_direction(key) === null;
  return [...keys].sort((a, b) => rank(a) - rank(b) || unknown(a) - unknown(b) || (changes?.get(b) ?? 0) - (changes?.get(a) ?? 0) || interest(a) - interest(b)
    || compare_names(group(a), group(b)) || compare_names(a, b));
};

// The project's owners say which way is better and how much change they tolerate: it wins over the code.
// A tolerance alone doesn't say which way is better: metric_info of metrics nobody declared says null
/** @type {(available_metrics: Definitions, definitions: MetricsSettings["definitions"]) => Definitions} */
const with_owners_definitions = (available_metrics, definitions) => {
  const owners = Object.entries(definitions ?? {}).filter(([, definition]) => definition?.smaller_is_better !== undefined || definition?.tolerance !== undefined);
  if (owners.length === 0) return available_metrics;
  return { ...available_metrics, ...Object.fromEntries(owners.map(([key, { smaller_is_better, tolerance }]) =>
    [key, {
      ...metric_info(available_metrics, key),
      ...(smaller_is_better === undefined ? {} : { smaller_is_better, direction_guessed: undefined }),
      ...(tolerance === undefined ? {} : { tolerance }),
      declared: true,
    }])) };
};

// Those the code marks, in the automatic order: the server doesn't keep the code's
/** @type {(available_metrics: Definitions) => string[]} */
const marked_metrics = available_metrics => ordered(Object.keys(available_metrics).filter(key => available_metrics[key]?.is_key), available_metrics);

/** @type {(metrics: AnyMetrics, count_failed_runs: boolean) => AnyMetrics} */
const with_count_failed_runs = (metrics, count_failed_runs) => {
  if (count_failed_runs) return metrics?.count_failed_runs === true ? metrics : { ...metrics, count_failed_runs };
  if (metrics?.count_failed_runs === undefined) return metrics;
  const { count_failed_runs: _not_theirs, ...rest } = metrics;
  return rest;
};

/**
 * The metrics file with those declared in code (normalize_metrics in api/normalize.js), as the project's owners set it:
 * the metrics they chose, else those the code marks, replace all the file's lists, so that pages need no other rule.
 * - settings: { key: [metrics, in order], definitions: { metric: { smaller_is_better, tolerance } }, count_failed_runs }, the project's
 *   data.metrics_settings. Only the owners say whether failed runs count: a commit can't change what the gate counts.
 * - project_metrics: the project's, for the pages of a commit. Metrics that only the commit marks come after those the
 *   owners chose, in new_key_metrics: people see them before owners decide.
 * @type {<T extends AnyMetrics>(file: T, settings?: MetricsSettings | null, project_metrics?: AnyMetrics) => T}
 */
export const with_key_metrics = (file, settings, project_metrics) => {
  const metrics = with_count_failed_runs(file, settings?.count_failed_runs === true);
  const available_metrics = with_owners_definitions(metrics?.available_metrics ?? no_metrics, settings?.definitions);
  const chosen = names(settings?.key);
  const marked = marked_metrics(available_metrics);
  const new_key_metrics = chosen.length > 0 && project_metrics
    ? marked.filter(key => !chosen.includes(key) && !project_metrics.available_metrics?.[key]?.is_key) : [];
  const keys = chosen.length > 0 ? [...chosen, ...new_key_metrics] : marked;
  if (keys.length === 0) return /** @type {typeof file} */ (available_metrics === metrics?.available_metrics || (!metrics && available_metrics === no_metrics) ? metrics : { ...metrics, available_metrics });
  const { dashboard_metrics: _metrics, dashboard_evolution_metrics: _evolution, ...rest } = metrics ?? {};
  return /** @type {typeof file} */ ({ ...rest, available_metrics, default_metric: keys[0], main_metrics: keys, summary_metrics: keys, has_key_metrics: true, new_key_metrics });
};

/**
 * The metrics to show, the most important first. Places take the first ones they have room for, and show all those the
 * project chose (chosen_metrics) unless they only have room for a few.
 * - metrics: the metrics file with those declared in code: { default_metric, main_metrics, summary_metrics, available_metrics }
 * - used: Set of the metrics the runs have. Without it only declared metrics are known, and the many of groups are left out.
 * @type {(metrics: AnyMetrics, options?: { used?: Set<string>, changes?: Map<string, number> }) => string[]}
 */
export const key_metrics = (metrics, { used, changes } = {}) => {
  /** @param {string} key */
  const has = key => !used || used.has(key);
  const chosen = chosen_metrics(metrics).filter(has);
  // a default metric alone doesn't say which others matter
  if (listed_metrics(metrics).some(has)) return chosen;
  const available_metrics = metrics?.available_metrics ?? no_metrics;
  const first = names([metrics?.default_metric]).filter(has);
  const others = names([...new Set([...Object.keys(available_metrics), ...(used ?? [])])])
    .filter(key => !automatic_metrics.has(key) && !first.includes(key) && has(key)
      && (used || tiers_of(available_metrics).get(key) !== tiers.grouped));
  return [...first, ...ordered(others, available_metrics, changes)];
};

// All those the project chose, else the first `max`: where a few more don't matter, e.g. run cards
/** @type {(metrics: AnyMetrics, used: Set<string>, max: number) => string[]} */
export const shown_metric_keys = (metrics, used, max) => {
  const keys = key_metrics(metrics, { used });
  return listed_metrics(metrics).some(key => used.has(key)) ? keys : keys.slice(0, max);
};

// Those lists of commits ask the server to aggregate, and so those their rows and charts can show: all those the project
// chose, else a few, then its totals (the tests of `qa upload`).
const max_automatic = 6;
export const MAX_LIST_METRICS = 10;
// Kept per project: every row asks, and projects can have thousands of benchmarks
/** @type {WeakMap<Partial<Metrics>, string[]>} */
const list_cache = new WeakMap();
/** @type {(metrics: AnyMetrics) => string[]} */
export const list_metric_keys = metrics => {
  if (!metrics) return [];
  if (!list_cache.has(metrics)) {
    const chosen = chosen_metrics(metrics);
    list_cache.set(metrics, [...new Set([
      ...(chosen.length > 0 ? chosen : key_metrics(metrics).slice(0, max_automatic)),
      ...compositionKeys(metrics.available_metrics ?? {}).slice(0, MAX_LIST_METRICS),
    ])]);
  }
  return /** @type {string[]} */ (list_cache.get(metrics));
};

// The one number of a row of commits or batches: the first of those metrics that its runs have. Batches can have other
// metrics than the project's first (another `qa batch`, an older commit). aggregated: the batch's aggregated_metrics
/** @type {(metrics: AnyMetrics, aggregated: Record<string, number | null> | null | undefined) => string | undefined} */
export const headline_metric_key = (metrics, aggregated) => {
  const keys = list_metric_keys(metrics);
  return keys.find(key => is_number(aggregated?.[`${key}_average`])) ?? keys[0];
};
