// Derived data about the batches we compare. Pure functions: they never modify their inputs,
// so the cached server data stays intact and React sees changes.
import { filter_batch } from "../utils";
import { matching_output, index_outputs } from "../matching/match";
import { empty_batch } from "../defaults";
import { default_sort_by, effective_sort_order, sorted_ids } from "./sorting";


// The batch to show: the selected one if the commit has it, else its only/first batch
export const available_batch = (commit, label) => {
  if (!commit?.batches) return label;
  const labels = Object.keys(commit.batches);
  if (labels.length === 1 || !commit.batches[label])
    return labels[0] ?? label;
  return label;
};


export const compute_config = ({ new_batch, new_commit, project_data, selected }) => {
  // batches keep their own qaboard.yaml when it differs from their commit's, e.g. with `qa --share batch`
  const batch_config = new_batch?.data?.qatools_config ?? new_batch?.data?.config;
  const commit_config = new_commit?.data?.qatools_config;
  const project_config = project_data?.data?.qatools_config ?? {};

  const project_metrics = project_data?.data?.qatools_metrics;
  const metrics = new_batch?.data?.qatools_metrics ?? new_commit?.data?.qatools_metrics ?? project_metrics ?? {};
  const defaults = { summary_metrics: [], available_metrics: {}, main_metrics: [] };
  return {
    git: project_data?.data?.git,
    project_config,
    config: batch_config ?? commit_config ?? project_config,
    project_metrics: { ...defaults, ...project_metrics },
    metrics: { ...defaults, ...metrics },
    selected_metrics: selected?.selected_metrics ?? metrics.main_metrics ?? [],
  };
};


// Outputs with their matching reference output. We reuse the objects when nothing changed,
// so that output cards don't re-render when e.g. the filter changes.
const with_reference_cache = new WeakMap();
// `reference_match`: how we found the reference run, see matching_output
const same_fields = (a, b) => a === b || (!!a && !!b && Object.keys(a).every(k => a[k] === b[k]) && Object.keys(b).every(k => a[k] === b[k]));
const with_reference = (output, reference_id, reference_mismatch, reference_match) => {
  const cached = with_reference_cache.get(output);
  if (cached && cached.reference_id === reference_id && same_fields(cached.reference_mismatch, reference_mismatch) && same_fields(cached.reference_match, reference_match))
    return cached;
  const value = { ...output, reference_id, reference_mismatch, reference_match };
  with_reference_cache.set(output, value);
  return value;
};


// Parameters that vary between outputs (e.g. when tuning), sorted by their number of values
const tuning_parameters = outputs => {
  const extra_parameters = {};
  const add_params = (output_params, prefix = '') => {
    Object.entries(output_params ?? {}).forEach(([key, value]) => {
      const key_ = prefix !== '' ? `${prefix}.${key}` : key;
      if (typeof value === "object" && value !== null)
        add_params(value, key_);
      else
        (extra_parameters[key_] ??= new Set()).add(value);
    });
  };
  const has_optim_iterations = outputs.some(o => o.output_type === "optim_iteration");
  outputs
    .filter(o => !has_optim_iterations || o.output_type === "optim_iteration")
    .forEach(o => add_params(o.params));
  const sorted_extra_parameters = Object.entries(extra_parameters)
    .sort(([, s1], [, s2]) => s2.size - s1.size)
    .map(([k]) => k);
  return { extra_parameters, sorted_extra_parameters };
};


const with_filter = (batch, filter) => {
  const outputs = batch?.outputs ?? {};
  const base = { ...empty_batch, ...batch, outputs };
  return { ...base, filtered: filter_batch(base, filter) };
};


// The reference's runs and their lookups, the same objects while the batch and its filter are the same: sorting or
// filtering the new runs doesn't index them again, and the reference picker's lookups stay (src/matching/names.js)
const reference_runs_cache = new WeakMap();
const reference_runs = (raw_ref, filter = '') => {
  let by_filter = reference_runs_cache.get(raw_ref);
  if (!by_filter) reference_runs_cache.set(raw_ref, by_filter = new Map());
  if (!by_filter.has(filter)) {
    if (by_filter.size > 10) by_filter.clear();
    const ref_batch = with_filter(raw_ref, filter);
    by_filter.set(filter, { ref_batch, index: index_outputs(ref_batch) });
  }
  return by_filter.get(filter);
};

// A reference shown together with the one compared: { batch, match, find }. `batch` is its selected batch, filtered,
// like ref_batch. `match` finds the run a new run is compared with in it, like compute_batches does for the reference
// compared: undefined without one. `find` says how it differs too. The same object for the same batch, filter and rules, and `match` remembers what
// it found: output cards call it each time they render.
const no_rules = {};
const reference_matchers = new WeakMap();
export const reference_matcher = ({ commit, batch: label, filter, rules }) => {
  const raw_ref = commit?.batches?.[available_batch(commit, label)] ?? empty_batch;
  const runs = reference_runs(raw_ref, filter);
  let by_rules = reference_matchers.get(runs);
  if (!by_rules) reference_matchers.set(runs, by_rules = new WeakMap());
  let matcher = by_rules.get(rules ?? no_rules);
  if (!matcher) {
    const found = new WeakMap();
    const none = { output: undefined, mismatch: null };
    // { output, mismatch }: the run, and how it differs from the new run (matching_output's mismatch)
    const find = output => {
      if (!output) return none;
      if (!found.has(output)) {
        const { output_ref, mismatch } = matching_output({ output, batch: runs.ref_batch, index: runs.index, rules });
        // without a matching run, matching_output gives an empty one
        found.set(output, output_ref.id === undefined ? none : { output: output_ref, mismatch });
      }
      return found.get(output);
    };
    const match = output => find(output).output;
    by_rules.set(rules ?? no_rules, matcher = { batch: runs.ref_batch, match, find });
  }
  return matcher;
};

// How the new runs (those the filter leaves) found their run in a reference: { total, same, differ, missing,
// differences: { configurations, platform, test_input_path, extra_parameters } (how many runs differ by each) }.
// `reference`: { commit, batch, filter } with its runs. null when we don't have the runs.
const match_counts_cache = new WeakMap();
export const match_counts = (new_batch, { commit, batch: label, filter, rules }) => {
  const raw_ref = commit?.batches?.[available_batch(commit, label)];
  if (!new_batch?.outputs || !raw_ref?.outputs || Object.keys(raw_ref.outputs).length === 0 && (raw_ref.valid_outputs ?? 0) > 0) return null;
  const runs = reference_runs(raw_ref, filter);
  const ids = new_batch.filtered?.outputs ?? Object.keys(new_batch.outputs);
  let by_runs = match_counts_cache.get(new_batch.outputs);
  if (!by_runs) match_counts_cache.set(new_batch.outputs, by_runs = new WeakMap());
  const key = `${ids.join(',')}|${JSON.stringify(rules ?? null)}`;
  const cached = by_runs.get(runs.ref_batch);
  if (cached?.key === key) return cached.counts;
  const counts = { total: 0, same: 0, differ: 0, missing: 0, differences: { configurations: 0, platform: 0, test_input_path: 0, extra_parameters: 0 } };
  for (const id of ids) {
    const output = new_batch.outputs[id];
    if (!output || output.output_type === 'optim_iteration') continue;
    counts.total += 1;
    const { output_ref, mismatch } = matching_output({ output, batch: runs.ref_batch, index: runs.index, rules });
    if (output_ref.id === undefined) counts.missing += 1;
    else if (!mismatch) counts.same += 1;
    else {
      counts.differ += 1;
      for (const field of Object.keys(counts.differences)) if (mismatch[field] !== null && mismatch[field] !== undefined) counts.differences[field] += 1;
    }
  }
  by_runs.set(runs.ref_batch, { key, counts });
  return counts;
};

// What the commit page compares: the selected batches of the new and reference commits, filtered.
// `selected.rules`: how runs find their reference run, beyond the default (src/matching/rules.js)
// `selected.spread`: (output, output_ref, metric) => how far apart the results shown are, when sorting by a change
// means that (the new results are the base of several references, see src/comparison/sides.js)
export const compute_batches = ({ new_commit, ref_commit, selected, metrics }) => {
  const selected_batch_new = available_batch(new_commit, selected.selected_batch_new);
  const selected_batch_ref = available_batch(ref_commit, selected.selected_batch_ref);
  const raw_new = new_commit?.batches?.[selected_batch_new] ?? empty_batch;
  const raw_ref = ref_commit?.batches?.[selected_batch_ref] ?? empty_batch;

  const { ref_batch, index } = reference_runs(raw_ref, selected.filter_batch_ref);
  const new_filtered = with_filter(raw_new, selected.filter_batch_new);

  // the default depends on the runs, not on the filter: the order doesn't change while users type one
  const default_by = default_sort_by(Object.values(new_filtered.outputs), metrics?.default_metric);
  const sort_by = selected.sort_by || default_by;
  const sort_order = effective_sort_order(sort_by, selected.sort_order);

  // we find the matching outputs once, before sorting: runs can be sorted by how they changed vs their reference run
  const outputs = { ...new_filtered.outputs };
  for (const id of new_filtered.filtered.outputs) {
    const output = new_filtered.outputs[id];
    const { output_ref, mismatch, match } = matching_output({ output, batch: ref_batch, index, rules: selected.rules });
    outputs[id] = with_reference(output, output_ref.id, mismatch, match);
  }
  const filtered_ids = sorted_ids(new_filtered.filtered.outputs, outputs, sort_by, sort_order, ref_batch.outputs, selected.spread);

  const all_outputs = Object.values(outputs);
  const used_metrics = new Set();
  const metrics_with_refs = new Set();
  all_outputs.forEach(o => {
    Object.keys(o.metrics ?? {}).forEach(m => {
      used_metrics.add(m);
      if (o.reference_id) metrics_with_refs.add(m);
    });
  });

  const new_batch = {
    ...new_filtered,
    outputs,
    filtered: { ...new_filtered.filtered, outputs: filtered_ids },
    ...tuning_parameters(all_outputs),
    used_metrics,
    metrics_with_refs,
  };
  // how the runs are sorted: { by, order, default_by }
  const sorting = { by: sort_by, order: sort_order, default_by };
  // ref_lookup: the reference runs by input, for the reference picker (index_outputs)
  return { selected_batch_new, selected_batch_ref, new_batch, ref_batch, ref_lookup: index, sorting };
};
