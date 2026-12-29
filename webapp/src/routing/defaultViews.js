// @ts-check
// The view a commit page opens on when qaboard.yaml doesn't choose one (outputs.default_tab_details): the most useful
// with what the project set up. Visualizations when it has some, else the metrics' summary when runs have metrics,
// else the files the runs created. When every run failed, their logs.
import { config_visualizations } from "../viewers/controls";
import { started_from_code } from "../viewers/runView";
import { automatic_metrics } from "../metrics/keyMetrics";
import { normalize_views } from "./views";

export { metrics_views, is_metrics_view } from "./views";
/** @import { Run } from "../api/types" */
/** @typedef {{ has_visualizations: boolean, has_metrics: boolean, all_failed: boolean, ready: boolean }} BatchFacts */

// Whether runs have metrics about their results, not only those every run has
/** @param {Iterable<string> | null | undefined} used_metrics */
export const has_result_metrics = used_metrics => [...(used_metrics ?? [])]
  .some(key => !automatic_metrics.has(key) && !key.startsWith('.'));

// What the runs of a batch say about the default view.
// `ready`: they say enough to choose for good: they all finished, or one succeeded. Until then, the choice can change.
/**
 * @param {{ config_outputs?: any, outputs?: Record<string, Run> }} batch  config_outputs: `outputs` in qaboard.yaml
 * @returns {BatchFacts}
 */
export const batch_facts = ({ config_outputs, outputs }) => {
  const runs = Object.values(outputs ?? {}).filter(o => o && o.output_type !== 'optim_iteration');
  const finished = runs.filter(o => !o.is_pending && !o.is_running);
  const succeeded = finished.filter(o => !o.is_failed);
  const used_metrics = new Set(succeeded.flatMap(o => Object.keys(o.metrics ?? {})));
  return {
    // runs started from code (qaboard.start_run()) show what they logged without any visualization in qaboard.yaml
    has_visualizations: config_visualizations(config_outputs).length > 0 || runs.some(started_from_code),
    has_metrics: has_result_metrics(used_metrics),
    all_failed: finished.length > 0 && finished.length === runs.length && succeeded.length === 0,
    ready: runs.length > 0 && (succeeded.length > 0 || finished.length === runs.length),
  };
};

/** @param {Omit<BatchFacts, "ready">} facts */
export const automatic_default_view = ({ has_visualizations, has_metrics, all_failed }) => {
  if (all_failed) return 'logs';
  if (has_visualizations) return 'visualizations';
  if (has_metrics) return 'summary';
  return 'output-files';
};

// qaboard.yaml's choice, e.g. `default_tab_details: visualizations` (or an older id: output_list) or a list of views,
// else, or when it names no view, the automatic one
/** @type {(configured: unknown, automatic_view: string) => string[]} */
export const default_views_of = (configured, automatic_view) => normalize_views(configured) ?? [automatic_view];
