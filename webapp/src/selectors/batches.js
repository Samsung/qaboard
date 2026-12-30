// @ts-check
// Derived data about the batches we compare. Pure functions: they never modify their inputs,
// so the cached server data stays intact and React sees changes.
import { describes_input } from "../utils/runArea";
import { filter_batch } from "../utils/runFilters";
import { can_have_reference, matching_output, index_outputs, is_new_area } from "../matching/match";
import { suggest_pairs } from "../matching/names";
import { empty_batch } from "../defaults";
import { default_sort_by, effective_sort_order, pipelines_first, sorted_by_attention, sorted_ids } from "./sorting";
import { attention_metrics, attention_of } from "./attention";
import { default_group_by, grouped } from "./groups";
import { misses_targets } from "../metrics/missed";
import { chosen_metrics, with_key_metrics } from "../metrics/keyMetrics";
/** @import { AnyBatch, Attention, Batch, ComparedRun, ComputedBatches, ComputedConfig, FilteredBatch, Found, LoadingCommit, MetricInfo, Metrics, Mismatch, NewBatch, PairRule, Project, ReferenceMatch, ReferenceRules, Run, RunIndex, RunRef, Selection, TogetherReference } from "../api/types" */
/** @typedef {ReturnType<typeof matching_output>} Matched */
/** @import { Spread } from "./sorting" */
/** @typedef {{ ref_batch: FilteredBatch, index: RunIndex }} ReferenceRuns */
/** @typedef {Pick<TogetherReference, "batch" | "match" | "find">} ReferenceMatcher */


// The batch to show: the selected one if the commit has it, else its only batch, the CI's or the first. Someone's experiment
// is often not on the reference's commit: it's compared with the CI's results rather than another experiment's
/** @type {(commit: LoadingCommit | null | undefined, label: string) => string} */
export const available_batch = (commit, label) => {
  if (!commit?.batches) return label;
  const labels = Object.keys(commit.batches);
  if (labels.length === 1 || !commit.batches[label])
    return commit.batches.default ? 'default' : labels[0] ?? label;
  return label;
};


/**
 * @param {{ new_batch?: Partial<Pick<Batch, "data">>, new_commit?: Partial<Pick<LoadingCommit, "data">> | null, project_data?: Project, selected?: { selected_metrics?: string[] } }} shown
 * @returns {ComputedConfig}
 */
export const compute_config = ({ new_batch, new_commit, project_data, selected }) => {
  // batches keep their own qaboard.yaml when it differs from their commit's, e.g. with `qa --share batch`
  const batch_config = new_batch?.data?.qatools_config ?? new_batch?.data?.config;
  const commit_config = new_commit?.data?.qatools_config;
  const project_config = project_data?.data?.qatools_config ?? {};

  const project_metrics = project_data?.data?.qatools_metrics;
  // what the project's owners set wins over what commits say
  const metrics = with_key_metrics(new_batch?.data?.qatools_metrics ?? new_commit?.data?.qatools_metrics ?? project_metrics ?? {}, project_data?.data?.metrics_settings, project_metrics);
  const defaults = { summary_metrics: [], available_metrics: {}, main_metrics: [] };
  return {
    git: project_data?.data?.git,
    project_config,
    config: batch_config ?? commit_config ?? project_config,
    project_metrics: { ...defaults, ...project_metrics },
    metrics: { ...defaults, ...metrics },
    selected_metrics: selected?.selected_metrics ?? chosen_metrics(metrics),
  };
};


// Outputs with their matching reference output. We reuse the objects when nothing changed,
// so that output cards don't re-render when e.g. the filter changes.
/** @type {WeakMap<Run, ComparedRun>} */
const with_reference_cache = new WeakMap();
// `reference_match`: how we found the reference run, see matching_output
/** @type {(a: Record<string, any> | null | undefined, b: Record<string, any> | null | undefined) => boolean} */
const same_fields = (a, b) => a === b || (!!a && !!b && Object.keys(a).every(k => a[k] === b[k]) && Object.keys(b).every(k => a[k] === b[k]));
/** @type {(output: Run, reference_id: RunRef | undefined, reference_mismatch: Mismatch | null, reference_match: ReferenceMatch | null) => ComparedRun} */
const with_reference = (output, reference_id, reference_mismatch, reference_match) => {
  const cached = with_reference_cache.get(output);
  if (cached && cached.reference_id === reference_id && same_fields(cached.reference_mismatch, reference_mismatch) && same_fields(cached.reference_match, reference_match))
    return cached;
  const value = { ...output, reference_id, reference_mismatch, reference_match };
  with_reference_cache.set(output, value);
  return value;
};

// The same object while the runs and what decides are the same: output cards don't re-render when users filter runs
/** @type {WeakMap<Run, { output_ref: Run | undefined, decided_by: string, available_metrics: Record<string, MetricInfo> | undefined, value: Attention }>} */
const attention_cache = new WeakMap();
/** @type {(output: Run, output_ref: Run | undefined, keys: string[], available_metrics: Record<string, MetricInfo> | undefined) => Attention} */
const cached_attention = (output, output_ref, keys, available_metrics) => {
  const decided_by = keys.join('\n');
  const cached = attention_cache.get(output);
  if (cached && cached.output_ref === output_ref && cached.decided_by === decided_by && cached.available_metrics === available_metrics) return cached.value;
  const value = attention_of(output, output_ref, keys, available_metrics);
  attention_cache.set(output, { output_ref, decided_by, available_metrics, value });
  return value;
};


// Parameters that vary between outputs (e.g. when tuning), sorted by their number of values. Not those that describe the input
// (a crop, a region), like in the Tuning page
/** @param {Run[]} outputs */
const tuning_parameters = outputs => {
  /** @type {Record<string, Set<any>>} */
  const extra_parameters = {};
  /** @type {(output_params: Record<string, any> | undefined, prefix?: string) => void} */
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
  const describes = describes_input(outputs);
  const sorted_extra_parameters = Object.entries(extra_parameters)
    .filter(([name]) => !describes(name))
    .sort(([, s1], [, s2]) => s2.size - s1.size)
    .map(([k]) => k);
  return { extra_parameters, sorted_extra_parameters };
};


/** @type {(batch: AnyBatch, filter: string) => FilteredBatch} */
const with_filter = (batch, filter) => {
  const outputs = batch?.outputs ?? {};
  const base = { ...empty_batch, ...batch, outputs };
  return { ...base, filtered: filter_batch(base, filter) };
};


// The reference's runs and their lookups, the same objects while the batch and its filter are the same: sorting or
// filtering the new runs doesn't index them again, and the reference picker's lookups stay (src/matching/names.js)
/** @type {WeakMap<AnyBatch, Map<string, ReferenceRuns>>} */
const reference_runs_cache = new WeakMap();
/** @type {(raw_ref: AnyBatch, filter?: string) => ReferenceRuns} */
const reference_runs = (raw_ref, filter = '') => {
  let by_filter = reference_runs_cache.get(raw_ref);
  if (!by_filter) reference_runs_cache.set(raw_ref, by_filter = new Map());
  if (!by_filter.has(filter)) {
    if (by_filter.size > 10) by_filter.clear();
    const ref_batch = with_filter(raw_ref, filter);
    by_filter.set(filter, { ref_batch, index: index_outputs(ref_batch) });
  }
  return /** @type {ReferenceRuns} */ (by_filter.get(filter));
};

// matching_output for a reference's runs, that remembers what it found: big sweeps take time to match, and people type
// filters, sort, open the Summary... with the same runs. Runs are new objects when they change.
const no_rules = {};
/** @type {WeakMap<ReferenceRuns, WeakMap<object, WeakMap<Run, Matched>>>} */
const found_references = new WeakMap();
/** @type {(runs: ReferenceRuns, rules?: ReferenceRules) => (output: Run) => Matched} */
const reference_finder = (runs, rules) => {
  let by_rules = found_references.get(runs);
  if (!by_rules) found_references.set(runs, by_rules = new WeakMap());
  let found = by_rules.get(rules ?? no_rules);
  if (!found) by_rules.set(rules ?? no_rules, found = new WeakMap());
  return output => {
    if (!found.has(output)) found.set(output, matching_output({ output, batch: runs.ref_batch, index: runs.index, rules }));
    return /** @type {Matched} */ (found.get(output));
  };
};

// Whether a reference has nothing to do with the new results: none of its runs is on their inputs, whatever the filters. Each
// run without a reference isn't worth a word then: the page says it once (matching/UnrelatedReference.jsx), or compares with
// something else (comparison/defaultReference.js).
/** @type {WeakMap<ReferenceRuns, WeakMap<Record<string, Run>, boolean>>} */
const unrelated = new WeakMap();
/** @type {(new_batch: AnyBatch | undefined, raw_ref: AnyBatch | undefined) => boolean} */
export const is_unrelated = (new_batch, raw_ref) => {
  if (!new_batch?.outputs || !raw_ref?.outputs) return false;
  const runs = reference_runs(raw_ref);
  let by_new = unrelated.get(runs);
  if (!by_new) unrelated.set(runs, by_new = new WeakMap());
  if (!by_new.has(new_batch.outputs)) {
    const outputs = Object.values(new_batch.outputs).filter(can_have_reference);
    const find_reference = reference_finder(runs);
    by_new.set(new_batch.outputs, outputs.length > 0 && runs.index.outputs.length > 0
      && outputs.every(output => find_reference(output).match === null));
  }
  return /** @type {boolean} */ (by_new.get(new_batch.outputs));
};
// ...unless they're the same inputs, renamed: { rule, pairs }, the change of name that pairs the most runs. Or other scenes named
// alike, "day/001" and "night/001": we can't tell, people do. A change that pairs a single run is often another scene
/** @type {(new_batch: AnyBatch, ref_batch: AnyBatch, index?: RunIndex) => { rule: PairRule, pairs: number } | undefined} */
export const likely_rename = (new_batch, ref_batch, index = reference_runs(ref_batch).index) => {
  const outputs = Object.values(new_batch.outputs).filter(can_have_reference);
  // those on inputs that the reference ran, about other areas, aren't renamed: we'd compare two inputs
  const unmatched = outputs.filter(output => !is_new_area(output, index));
  return suggest_pairs({ unmatched, outputs, index, labels: { new: new_batch.label, reference: ref_batch.label } }).find(({ pairs }) => pairs > 1);
};

// ...or the reference ran them, but not the same areas: some of the new runs' inputs
/** @type {(new_batch: AnyBatch, ref_batch: AnyBatch) => boolean} */
export const ran_other_areas = (new_batch, ref_batch) => {
  const { index } = reference_runs(ref_batch);
  return Object.values(new_batch.outputs).some(output => can_have_reference(output) && is_new_area(output, index));
};

// A reference shown together with the one compared: { batch, match, find }. `batch` is its selected batch, filtered,
// like ref_batch. `match` finds the run a new run is compared with in it, like compute_batches does for the reference
// compared: undefined without one. `find` says how it differs too. The same object for the same batch, filter and rules, and `match` remembers what
// it found: output cards call it each time they render.
/** @type {WeakMap<ReferenceRuns, WeakMap<object, ReferenceMatcher>>} */
const reference_matchers = new WeakMap();
/** @type {(reference: { commit?: LoadingCommit | null, batch: string, filter: string, rules?: ReferenceRules }) => ReferenceMatcher} */
export const reference_matcher = ({ commit, batch: label, filter, rules }) => {
  const raw_ref = commit?.batches?.[available_batch(commit, label)] ?? empty_batch;
  const runs = reference_runs(raw_ref, filter);
  let by_rules = reference_matchers.get(runs);
  if (!by_rules) reference_matchers.set(runs, by_rules = new WeakMap());
  let matcher = by_rules.get(rules ?? no_rules);
  if (!matcher) {
    /** @type {WeakMap<Run, Found>} */
    const found = new WeakMap();
    const find_reference = reference_finder(runs, rules);
    /** @type {Found} */
    const none = { output: undefined, mismatch: null };
    // { output, mismatch }: the run, and how it differs from the new run (matching_output's mismatch)
    /** @param {Run | undefined} output @returns {Found} */
    const find = output => {
      if (!output) return none;
      if (!found.has(output)) {
        const { output_ref, mismatch } = find_reference(output);
        // without a matching run, matching_output gives an empty one
        found.set(output, output_ref.id === undefined ? none : { output: output_ref, mismatch });
      }
      return /** @type {Found} */ (found.get(output));
    };
    /** @param {Run | undefined} output */
    const match = output => find(output).output;
    by_rules.set(rules ?? no_rules, matcher = { batch: runs.ref_batch, match, find });
  }
  return matcher;
};

// What the commit page compares: the selected batches of the new and reference commits, filtered.
// `selected.rules`: how runs find their reference run, beyond the default (src/matching/rules.js)
// `selected.spread`: (output, output_ref, metric) => how far apart the results shown are, when sorting by a change
// means that (the new results are the base of several references, see src/comparison/sides.js)
// `selected.settled`: { [id]: attention_of }, where the runs shown stay while others finish (src/attention/useSettled.js)
// metrics: the metrics file's: default_metric, summary_metrics, main_metrics, available_metrics
/**
 * @typedef {Pick<Selection, "selected_batch_new" | "selected_batch_ref" | "filter_batch_new" | "filter_batch_ref" | "sort_by" | "sort_order" | "group_by">
 *   & { rules?: ReferenceRules, spread?: Spread, settled?: Record<string, Attention> }} Selected
 * @type {(compared: { new_commit?: LoadingCommit, ref_commit?: LoadingCommit, selected: Selected, metrics?: Metrics }) => ComputedBatches}
 */
export const compute_batches = ({ new_commit, ref_commit, selected, metrics }) => {
  const selected_batch_new = available_batch(new_commit, selected.selected_batch_new);
  const selected_batch_ref = available_batch(ref_commit, selected.selected_batch_ref);
  const raw_new = new_commit?.batches?.[selected_batch_new] ?? empty_batch;
  const raw_ref = ref_commit?.batches?.[selected_batch_ref] ?? empty_batch;

  const runs = reference_runs(raw_ref, selected.filter_batch_ref);
  const { ref_batch, index } = runs;
  const new_filtered = with_filter(raw_new, selected.filter_batch_new);

  // we find the matching outputs once, before sorting: runs can be sorted by how they changed vs their reference run
  /** @type {Record<string, ComparedRun>} */
  const outputs = { ...new_filtered.outputs };
  const find_reference = reference_finder(runs, selected.rules);
  for (const id of new_filtered.filtered.outputs) {
    const output = new_filtered.outputs[id];
    const { output_ref, mismatch, match } = find_reference(output);
    outputs[id] = with_reference(output, output_ref.id, mismatch, match);
  }

  const all_outputs = Object.values(outputs);
  /** @type {Set<string>} */
  const used_metrics = new Set();
  /** @type {Set<string>} */
  const metrics_with_refs = new Set();
  all_outputs.forEach(o => {
    Object.keys(o.metrics ?? {}).forEach(m => {
      used_metrics.add(m);
      if (o.reference_id) metrics_with_refs.add(m);
    });
  });

  // the default depends on the runs, not on the filter: the order doesn't change while users type one.
  // Runs filtered out aren't matched yet: we only look for one with a reference run when no run shown has any.
  const all_runs = Object.values(new_filtered.outputs);
  const has_attention = all_runs.some(o => o.is_failed || misses_targets(o))
    || new_filtered.filtered.outputs.some(id => outputs[id].reference_id !== undefined)
    || (new_filtered.filtered.outputs.length < all_runs.length && all_runs.some(o => find_reference(o).output_ref.id !== undefined));
  const default_by = default_sort_by(all_runs, metrics?.default_metric, has_attention);
  const sort_by = selected.sort_by || default_by;
  const available_metrics = metrics?.available_metrics;
  const sort_order = effective_sort_order(sort_by, selected.sort_order, available_metrics);

  // What changed in each run: { [id]: attention_of }
  const keys = attention_metrics(metrics, used_metrics);
  /** @type {Record<string, Attention>} */
  const attention = {};
  for (const id of new_filtered.filtered.outputs)
    attention[id] = cached_attention(outputs[id], ref_batch.outputs?.[/** @type {RunRef} */ (outputs[id].reference_id)], keys, available_metrics);

  // While runs finish, those shown stay where people saw them: where `settled` says, until they ask for the new order
  /** @param {string} id */
  const placed = id => selected.settled?.[id] ?? attention[id];
  /** @type {(by: string, order?: 1 | -1) => string[]} */
  const sort_ids = (by, order) => sorted_ids(new_filtered.filtered.outputs, outputs, by, order, ref_batch.outputs, selected.spread, available_metrics);
  const sorted = sort_by === 'attention'
    ? sorted_by_attention(sort_ids(default_sort_by(all_runs, metrics?.default_metric)), new Map(new_filtered.filtered.outputs.map(id => [id, placed(id)])), sort_order)
    : sort_ids(sort_by, sort_order);
  const default_group = default_group_by(sort_by);
  const group_by = selected.group_by || default_group;
  // every view shows the runs in this order: the sections' one after the other
  const sections = grouped(sorted, outputs, group_by, placed, sort_by === 'attention' && sort_order === -1);
  const filtered_ids = sections ? sections.flatMap(section => section.ids) : pipelines_first(sorted, outputs);

  /** @type {NewBatch} */
  const new_batch = {
    ...new_filtered,
    outputs,
    filtered: { ...new_filtered.filtered, outputs: filtered_ids },
    ...tuning_parameters(all_outputs),
    used_metrics,
    metrics_with_refs,
    // the metrics that say what changed in the runs
    judged_on: keys.filter(key => metrics_with_refs.has(key)),
    // the reference run of any of its runs: those the filter hides don't have a reference_id
    reference_of: output => {
      const { output_ref } = find_reference(output);
      return output_ref.id === undefined ? undefined : output_ref;
    },
  };
  // how the runs are sorted: { by, order, default_by }, and grouped: { by, default_by, sections } (see groups.js)
  const sorting = { by: sort_by, order: sort_order, default_by };
  const grouping = { by: group_by, default_by: default_group, sections };
  // ref_lookup: the reference runs by input, for the reference picker (index_outputs)
  // unrelated_reference: the reference ran none of these inputs. Not when people chose which runs to compare
  const unrelated_reference = !selected.filter_batch_ref && !selected.rules?.custom && is_unrelated(raw_new, raw_ref);
  return { selected_batch_new, selected_batch_ref, new_batch, ref_batch, ref_lookup: index, sorting, grouping, attention, unrelated_reference };
};
