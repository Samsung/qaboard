// @ts-check
// Turn API responses into what the app works with. Applied once, when the data is fetched:
// components and hooks never modify server data afterwards.
import { metrics_fill_defaults, merge_metrics_definitions } from "../metrics/metricDefinitions";
import { is_placeholder_commit, placeholder_title } from "../utils/commits";
import { area_labels, area_of } from "../utils/runArea";
import { default_project } from "../defaults";
import { with_key_metrics } from "../metrics/keyMetrics";


/** @import * as api from "./schema" */
/** @import { Batch, Commit, Metrics, Project, Run } from "./types" */
/** @typedef {Record<string, api.MetricDefinition>} Definitions */

// Lists of metric names in a metrics file. Dotted keys hide definitions, e.g. YAML anchors.
/** @type {(list: any[]) => string[]} */
const metric_names = list => list.filter(m => typeof m === 'string' && !m.startsWith('.'));
// Optional lists: what isn't a list (e.g. `dashboard_metrics: psnr`, or a mapping) is as if it wasn't there
const optional_lists = ['summary_metrics', 'dashboard_metrics', 'dashboard_evolution_metrics'];

// The metrics file's definitions, with those declared in code (`definitions`). main_metrics can list metrics
// that were not declared: components show them with neutral definitions (metric_info in metrics/metricDefinitions.js).
/** @type {(qatools_metrics: Record<string, any> | null | undefined, definitions?: Definitions | null) => Metrics | null | undefined} */
export const normalize_metrics = (qatools_metrics, definitions) => {
  // The commits of a list share their metrics file (with_configs in queries.js): they share what we make of it too
  if (!qatools_metrics || definitions) return compute_metrics(qatools_metrics, definitions);
  if (!normalized_files.has(qatools_metrics)) normalized_files.set(qatools_metrics, compute_metrics(qatools_metrics));
  return normalized_files.get(qatools_metrics);
};

/** @type {WeakMap<object, Metrics | null | undefined>} */
const normalized_files = new WeakMap();
/** @type {(qatools_metrics: Record<string, any> | null | undefined, definitions?: Definitions | null) => Metrics | null | undefined} */
const compute_metrics = (qatools_metrics, definitions) => {
  const merged = merge_metrics_definitions(qatools_metrics, definitions);
  if (!merged) return merged;
  const lists = Object.fromEntries(optional_lists
    .filter(key => merged[key] !== undefined)
    .map(key => [key, Array.isArray(merged[key]) ? metric_names(merged[key]) : undefined]));
  return with_key_metrics({
    ...merged,
    available_metrics: metrics_fill_defaults(merged.available_metrics),
    main_metrics: Array.isArray(merged.main_metrics) ? metric_names(merged.main_metrics) : [],
    ...lists,
  });
};

// Commits and projects keep the metrics declared in code next to the metrics file's, see backend/backend/metrics_definitions.py
/** @type {<T extends Record<string, any> | null | undefined>(data: T) => T} */
const normalize_data = data => (data?.qatools_metrics || data?.metrics_definitions)
  ? { ...data, qatools_metrics: normalize_metrics(data.qatools_metrics, data.metrics_definitions) }
  : data;


// Projects without a qaboard.yaml come with data: null
// data.metrics_settings: what the project's owners set about its metrics, on its Quality page. compute_config applies it to commits'.
/** @type {(project: Omit<api.ProjectSummary, "data"> & { id?: string, data?: Record<string, any> | null }) => Project} */
export const normalize_project = project => {
  const data = { ...default_project.data, ...normalize_data(project?.data) };
  return {
    ...project,
    data: data.metrics_settings ? { ...data, qatools_metrics: with_key_metrics(data.qatools_metrics, data.metrics_settings) } : data,
  };
};

/** @type {(projects: Record<string, api.ProjectSummary> | null | undefined) => Record<string, Project>} */
export const normalize_projects = projects => Object.fromEntries(
  Object.entries(projects ?? {}).map(([id, project]) => [id, normalize_project(project)])
);


// Precomputes what's useful to filter, match and compare outputs
/** @type {(output: api.Run) => Run} */
export const normalize_output = output => {
  const run_params = output.data?.params;
  const extra_parameters = run_params !== undefined ? { ...output.extra_parameters, ...run_params } : output.extra_parameters;
  let params = {};
  for (const c of [...(output.configurations ?? []), extra_parameters]) {
    if (typeof c === "string" || c === undefined || c === null) continue;
    params = { ...params, ...c };
  }
  return {
    ...output,
    extra_parameters,
    input_path: `${output.test_input_database}/${output.test_input_path}`.replace("//", "/"),
    configurations_str: JSON.stringify(output.configurations),
    extra_parameters_str: JSON.stringify(extra_parameters),
    params,
    metrics: output.metrics ?? {},
    // metrics scripts added after the run, with who added them, when and with which script (metrics/AddedMetricMark.jsx)
    added_metrics: output.data?.added_metrics ?? {},
  };
};

/** @type {(outputs: Record<string, Run>) => Record<string, Run>} */
const with_area_labels = outputs => {
  const runs = Object.values(outputs);
  if (!runs.some(area_of)) return outputs;
  area_labels(runs).forEach((label, i) => { if (label) runs[i].area_label = label; });
  return outputs;
};

// Batches can have their own metrics file (e.g. changed locally, with `qa --share`): we add the commit's metrics declared in code
/** @type {(batch: api.Batch, definitions?: Definitions | null) => Batch} */
const normalize_batch = (batch, definitions) => ({
  ...batch,
  data: batch.data?.qatools_metrics ? { ...batch.data, qatools_metrics: normalize_metrics(batch.data.qatools_metrics, definitions) } : batch.data,
  outputs: with_area_labels(Object.fromEntries(Object.entries(batch.outputs ?? {}).map(([id, o]) => [id, normalize_output(o)]))),
});

/** @type {(commit: api.CommitWithRuns) => Commit} */
export const normalize_commit = commit => ({
  ...commit,
  // The placeholder commit of runs outside git ("<local:alice>") has no message (the server stores "<NA>") and its
  // branch is the placeholder too: we call it by whose runs it has, and it has no branch ('': code that interpolates
  // qaboard.yaml's templates slugifies the commit's branch)
  ...(is_placeholder_commit(commit.id) && {
    message: placeholder_title(commit.id),
    branch: is_placeholder_commit(commit.branch) ? '' : commit.branch,
  }),
  data: normalize_data(commit.data),
  batches: Object.fromEntries(Object.entries(commit.batches ?? {}).map(([label, b]) => [label, normalize_batch(b, commit.data?.metrics_definitions)])),
});
