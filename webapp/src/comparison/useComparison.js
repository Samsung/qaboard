// @ts-check
// What the project's pages compare: the new commit, its references, their batches and metrics, computed once
// (ComparisonProvider).
// - useComparison() has it all, and renders again with each change of the URL: for the parts of the page.
// - usePage(), useLabels(), useSides(), useReferencesTogether() only change with what they give: for run cards and their
//   viewers, there are hundreds.
// - useComparisonStore() doesn't render: for handlers.
import { createContext, createElement, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState } from "react";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { createStore } from "zustand";

import { commitQuery, commitSummaryQuery, findCachedCommit } from "../api/queries";
import { useReferenceNames } from "./useReferenceNames";
import { shown_sides, spread_sorter } from "./sides";
import { changed_metric } from "../selectors/sorting";
import { has_unfinished, nb_moved } from "../selectors/attention";
import { usePrefsStore } from "../stores/prefs";
import { useSelected, updateSelected } from "../routing/selection";
import { useRouter } from "../routing/router";
import { reference_names, side_colors, is_default_name } from "./references";
import { available_batch, compute_batches, compute_config, reference_matcher } from "../selectors/batches";
import { shared_rules } from "../matching/rules";
import { reference_branch_of } from "../defaults";
import { useDefaultReference } from "./defaultReference";
import { milestonesQuery, milestones_of, milestone_name, no_milestones } from "../milestones/api";
import { side_color } from "../design/sideColors";
import { with_undeclared_metrics } from "../metrics/metricDefinitions";
import { automatic_default_view, batch_facts, default_views_of } from "../routing/defaultViews";
import { commit_error, useCommit } from "../hooks/commits";
import { useCommitsListState } from "../commitLists/commitsList";
import { useProjectData } from "../hooks/projects";

/** @import { ReactNode } from "react" */
/** @import { UseQueryResult } from "@tanstack/react-query" */
/** @import { StoreApi } from "zustand" */
/** @import { Attention, Commit, Comparison, Labels, LoadingCommit, Metrics, Milestone, Page, ProjectSelection, Reference, ReferenceRules, ShownSide, Side, TogetherReference } from "../api/types" */
/** @import { Milestones, Naming } from "./useReferenceNames" */

// The keys of a Set of metrics, as a string that only changes when they do
/** @type {(used_metrics: Iterable<string> | null | undefined) => string} */
export const used_metrics_signature = used_metrics => [...(used_metrics ?? [])].sort().join('\n');

// The project's metrics with all those of the runs (`used_metrics_key`, from used_metrics_signature), declared or not.
// The same object when no metric is missing.
/**
 * @template {Partial<Metrics>} M
 * @param {M} metrics
 * @param {string} used_metrics_key
 * @returns {M & Pick<Metrics, "available_metrics">}
 */
export const with_used_metrics = (metrics, used_metrics_key) => {
  const available_metrics = with_undeclared_metrics(metrics?.available_metrics, used_metrics_key ? used_metrics_key.split('\n') : []);
  return available_metrics === metrics?.available_metrics ? /** @type {M & Pick<Metrics, "available_metrics">} */ (metrics) : { ...metrics, available_metrics };
};

// Commits are often selected by a short id, as "the latest on a branch", or a branch or tag name.
// Once we know their full id, we put it in the URL, so that the page can be shared.
/** @type {(selected: ProjectSelection, new_commit: LoadingCommit | null | undefined, ref_commit: LoadingCommit | null | undefined) => void} */
function useCommitIdsInUrl(selected, new_commit, ref_commit) {
  const queryClient = useQueryClient();
  const { new_project, ref_project, new_commit_id, ref_commit_id } = selected;
  /** @type {(commit: LoadingCommit | null | undefined, commit_project: string, selected_id: string | null, attribute: "new_commit_id" | "ref_commit_id") => void} */
  const sync = (commit, commit_project, selected_id, attribute) => {
    if (!commit?.is_loaded || commit.error || !commit.id) return;
    if (selected_id === '' || selected_id === commit.id) return;
    // the page will ask for the full id: it's in the cache already
    const key = commitQuery({ project: commit_project, id: selected_id ?? undefined }).queryKey;
    queryClient.setQueryData(commitQuery({ project: commit_project, id: commit.id }).queryKey, queryClient.getQueryData(key));
    updateSelected({ [attribute]: commit.id }, { replace: true });
  };
  useEffect(() => sync(new_commit, new_project, new_commit_id, 'new_commit_id'));
  useEffect(() => sync(ref_commit, ref_project, ref_commit_id, 'ref_commit_id'));
}

// Milestones are called by their name, unless users called them something else on this page (names we give, like
// "ref 2", don't count)
// `given`: the name we give them, see src/comparison/names.js
/** @type {<F extends string | undefined>(milestone: Milestone | undefined, label: string, fallback: F, given?: string) => string | F} */
const side_label = (milestone, label, fallback, given) => label && !is_default_name(label) ? label
  : milestone ? milestone_name(milestone) : given || label || fallback;

// TanStack Query keeps the same array while the commits are the same: the comparison changes only when they do
/** @type {(results: UseQueryResult<Commit>[]) => Array<{ commit?: Commit, loading: boolean, error?: string }>} */
const commits_state = results => results.map(result => ({
  commit: result.data,
  // placeholders are the commit without its outputs
  loading: result.isLoading || result.isPlaceholderData,
  error: commit_error(result.error),
}));

/** @type {(sides: Array<Pick<Side, "project" | "batch" | "filter"> & { commit_id?: string | null }>) => string[]} */
const reference_ids = sides => {
  const seen = new Map();
  return sides.map(side => {
    const id = `${side.project}/${side.commit_id ?? ''}/${side.batch || 'default'}/${side.filter ?? ''}`;
    seen.set(id, (seen.get(id) ?? 0) + 1);
    return seen.get(id) === 1 ? id : `${id}#${seen.get(id)}`;
  });
};

// The references users selected (see `references` in src/routing/selection.js), with what we know about them:
// their commit (without its outputs, unless we have them already), their name, color...
// The one shown is the reference commit we compare with, fetched as before with its outputs.
// With several references, the page shows them together (`together_mode` 'all': in the image viewers, the metrics and
// the settings, see src/comparison/sides.js), unless users untick them (`ticked`, the `together` of src/routing/selection.js)
// or see one at a time ('one'). `together`: they are shown together with the one shown. Those are fetched with their outputs too: `loading` until we have them.
// `id` identifies a reference whatever its place or its name: its project, commit, batch and filter (a copy of a
// reference that changed none yet is "#2").
// naming: what names the references users didn't name, see src/comparison/useReferenceNames.js
/** @type {(selected: ProjectSelection, ref_commit: LoadingCommit | null | undefined, milestones: Milestones, enabled: boolean, together_mode: "all" | "one", naming: Naming) => Reference[]} */
function useReferences(selected, ref_commit, milestones, enabled, together_mode, naming) {
  const queryClient = useQueryClient();
  const { references, ref_index, color_new } = selected;
  const together = references.length > 1 && together_mode === 'all';
  // Not the one shown: it's ref_commit, that refreshes while its runs are running.
  // While they load, their commit with its outputs if we have it, e.g. after we compared with them.
  const others = references.filter((_, index) => index !== ref_index);
  const cached_others = useQueries({
    combine: commits_state,
    queries: others.map(side => together && side.together ? {
      // like the one shown, they refresh while their runs are running. Without an id: the latest on the reference branch
      ...commitQuery({ project: side.project, id: side.commit_id ?? undefined }),
      enabled: enabled && !!side.project && side.commit_id !== '',
      placeholderData: () => (side.commit_id ? queryClient.getQueryData(commitSummaryQuery({ project: side.project, id: side.commit_id }).queryKey) : undefined)
        ?? findCachedCommit(queryClient, side.project, side.commit_id),
    } : {
      ...commitSummaryQuery({ project: side.project, id: side.commit_id ?? undefined }),
      enabled: enabled && !!side.commit_id,
      placeholderData: () => queryClient.getQueryData(commitQuery({ project: side.project, id: side.commit_id }).queryKey)
        ?? findCachedCommit(queryClient, side.project, side.commit_id),
    }),
  });
  // What we know of each reference, found once: its commit, its id and its milestone
  const known = useMemo(() => {
    const ids = reference_ids(references.map((side, index) => index === ref_index ? { ...side, commit_id: side.commit_id ?? ref_commit?.id } : side));
    return references.map((side, index) => {
      const is_shown = index === ref_index;
      const shown_together = together && !is_shown && side.together;
      const other = is_shown ? undefined : cached_others[index < ref_index ? index : index - 1];
      /** @type {LoadingCommit | undefined} */
      const commit = (is_shown ? ref_commit : other?.commit) ?? undefined;
      // e.g. the default reference: the latest commit on the reference branch
      const commit_id = side.commit_id ?? (is_shown || shown_together ? commit?.id ?? null : null);
      const [milestone] = milestones_of(milestones, { project: side.project, commit: commit_id ?? undefined, batch: side.batch, filter: side.filter });
      return { ...side, id: ids[index], is_shown, shown_together, other, commit, commit_id, milestone, error: is_shown ? ref_commit?.error : other?.error };
    });
  }, [references, ref_index, ref_commit, cached_others, milestones, together]);
  // useCommit() gives only the id of a commit that loads
  const to_name = useMemo(() => known.map(side => ({ ...side, commit: side.commit?.id && !(side.commit.is_loaded === false && side.commit.branch === undefined) ? side.commit : undefined })), [known]);
  const given = useReferenceNames(to_name, milestones, naming, enabled);
  return useMemo(() => {
    const names = reference_names(references);
    // what a reference is called if users clear its name
    /** @param {number} index */
    const default_name = index => reference_names(references.map((r, i) => i === index ? { ...r, label: '' } : r))[index];
    const colors = side_colors(color_new, references).slice(1);
    return references.map((side, index) => {
      const { id, is_shown, shown_together, other, commit, commit_id, milestone } = known[index];
      const number = index + 1;
      return {
        ...side,
        id,
        ticked: side.together,
        together: shown_together,
        commit_id,
        index,
        number,
        is_shown,
        commit,
        // of those shown together with the one shown: their runs aren't there yet, they could not be loaded
        loading: shown_together && !!other?.loading,
        error: other?.error,
        milestone,
        // what the header's rows and the viewers call it: its milestone's name, else what users called it,
        // else "ref", "ref 2"... (see reference_names). Numbers, not letters: blind tests call images A and B.
        display_label: /** @type {string} */ (side_label(given[index].name ? undefined : milestone, names[index], undefined, given[index].name)),
        default_label: given[index].name || (milestone ? milestone_name(milestone) : default_name(index)),
        // the name isn't known yet: the header shows its place, the rest of the page "ref"
        name_pending: given[index].pending,
        origin: given[index].origin,
        latest: given[index].latest,
        is_default: given[index].is_default,
        color: side_color(colors[index]),
      };
    });
  }, [references, color_new, known, given]);
}

// The references shown together with the one compared (the primary), in the order of their rows, without it: the image
// viewer and the metrics show them next to it, the viewers of two results compare with the primary only.
// [{ id, key, index, number, label, color, project, commit, loading, error, batch, match, find }]: `batch` is their selected
// batch, with their filter, `match(output_new)` their run a new run is compared with (see reference_matcher).
// `id` is theirs wherever they go (see useReferences), `number` their tab's place.
// They are there at once: `loading` until their runs are, viewers keep their place.
// `rules`: how runs find their reference run on this page, those that apply to any reference (shared_rules).
// The same array while nothing changes, e.g. when the primary refreshes: output cards don't render again.
/** @type {TogetherReference[]} */
const no_together = [];
/** @type {Array<keyof TogetherReference>} */
const together_fields = ['id', 'key', 'index', 'number', 'label', 'project', 'commit', 'loading', 'error', 'batch', 'match', 'find'];
/** @type {(a: TogetherReference[], b: TogetherReference[]) => boolean} */
const same_together = (a, b) => a.length === b.length
  && a.every((entry, i) => together_fields.every(field => entry[field] === b[i][field]) && entry.color.slot === b[i].color.slot);

/** @type {(references: Reference[], rules: ReferenceRules) => TogetherReference[]} */
function useTogether(references, rules) {
  const entries = useMemo(() => {
    const shown = references.filter(reference => reference.together && !reference.is_shown);
    if (shown.length === 0) return no_together;
    const other_rules = shared_rules(rules);
    return shown.map(reference => ({
      id: reference.id,
      key: `reference-${reference.number}`,
      index: reference.index,
      number: reference.number,
      label: reference.display_label,
      color: reference.color,
      project: reference.project,
      commit: reference.commit,
      loading: reference.loading,
      error: reference.error,
      ...reference_matcher({ commit: reference.commit, batch: reference.batch, filter: reference.filter, rules: other_rules }),
    }));
  }, [references, rules]);
  const [stable, setStable] = useState(entries);
  if (stable === entries || same_together(stable, entries)) return stable;
  setStable(entries);
  return entries;
}

// What the project pages show, computed once for the sidebar, the navbar and the page:
// the commits listed, the new and reference commits we compare, their batches, configuration and metrics.
/** @returns {Comparison} */
function useComparisonState() {
  const selected = /** @type {ProjectSelection} */ (useSelected());
  const { project, new_project, route } = selected;
  const { pathname } = useRouter().location;
  const project_data = useProjectData(project);
  const new_project_data = useProjectData(new_project);

  // On the commit page, the commits are fetched with all their outputs, elsewhere they come from the list of commits
  const on_commit_page = route.is_commit;
  // new commits appear on lists of commits, unless they end before today (searches ignore the dates)
  const [loaded_at] = useState(() => Date.now());
  const may_get_new_commits = !!selected.search?.trim() || /** @type {any} compared as a number */ (selected.date_range[1]) >= loaded_at;
  const list_options = {
    enabled: !on_commit_page,
    refetchInterval: route.is_list && may_get_new_commits ? 60 * 1000 : undefined,
  };
  const searched_list = useCommitsListState(selected, project_data, list_options);
  // Searching doesn't change the commits compared by default, nor the project's latest commit.
  // Without a search, both are the same queries: this one only observes them.
  const unsearched_list = useCommitsListState(selected, project_data, { ...list_options, enabled: list_options.enabled && !!searched_list.search, ignore_search: true });
  const default_list = searched_list.search ? unsearched_list : searched_list;
  /** @type {(id: string | null, index: number) => string | undefined} */
  const pick = (id, index) => {
    if (id === '') return '';
    if (on_commit_page) return id ?? undefined;
    return id ?? default_list.ids[index];
  };
  const new_id = pick(selected.new_commit_id, 0);
  const ref_id = pick(selected.ref_commit_id, 1);
  /** @param {string | undefined} id */
  const from_list = id => on_commit_page ? undefined : (default_list.data?.find(c => c.id === id) ?? searched_list.data?.find(c => c.id === id));
  const new_commit = useCommit({ project: new_project, id: new_id, enabled: on_commit_page, placeholder: from_list(new_id) });
  const default_ref_commit = useCommit({ project: selected.ref_project, id: ref_id, enabled: on_commit_page, placeholder: from_list(ref_id) });
  const ref_commit = useDefaultReference({ selected, new_commit, ref_commit: default_ref_commit, enabled: on_commit_page });
  useCommitIdsInUrl(selected, new_commit, ref_commit);
  // to name what we compare
  const { data: milestones = no_milestones, isFetched: has_milestones } = useQuery({ ...milestonesQuery(project), enabled: !!project && on_commit_page });
  // several references together in the image viewer, or one at a time: what the link says, else what users last chose
  const prefers_together = usePrefsStore(state => state.referencesTogether);
  // (then one of them is the base: `base` in src/routing/selection.js)
  const together_mode = selected.together_mode ?? (prefers_together ? 'all' : 'one');
  const milestones_known = has_milestones || !on_commit_page;
  const new_milestone = milestones_of(milestones, {
    project: new_project, commit: new_commit?.id ?? selected.new_commit_id ?? undefined, batch: selected.selected_batch_new, filter: selected.filter_batch_new,
  })[0];
  const new_label = side_label(new_milestone, selected.label_new, 'new');
  // to name the references, and say why they are there
  const reference_branch = reference_branch_of(project_data, null) ?? undefined;
  const new_id_known = new_commit?.id ?? selected.new_commit_id, new_branch = new_commit?.branch, new_date = new_commit?.authored_datetime;
  const { selected_batch_new: naming_batch, filter_batch_new: naming_filter } = selected;
  const naming = useMemo(() => ({
    new_commit: new_id_known ? { id: new_id_known, branch: new_branch, authored_datetime: new_date } : undefined,
    // the references can't be called like the new results
    new_label, new_project, new_batch: naming_batch, new_filter: naming_filter, project, reference_branch, milestones_known,
  }), [new_label, new_id_known, new_branch, new_date, new_project, naming_batch, naming_filter, project, reference_branch, milestones_known]);
  const references = useReferences(selected, ref_commit, milestones, on_commit_page, together_mode, naming);
  const together = useTogether(references, selected.reference_rules);
  // What the page compares, in order: the new results, then the reference. Viewers can use it instead of
  // new_* and ref_*. Their labels: their milestone's name, else new/reference...
  const shown_reference = references[selected.ref_index];
  const new_color = side_color(side_colors(selected.color_new, selected.references)[0]);
  // The results shown everywhere, the new ones then the references checked, and which is the base (src/comparison/sides.js)
  const reference_label = shown_reference.display_label, reference_color = shown_reference.color, reference_id = shown_reference.id;
  // (we don't know its runs yet, or we could not load them: not the same as having none)
  const reference_error = on_commit_page && !!ref_commit?.error && Object.keys(ref_commit.batches ?? {}).length === 0;
  const reference_loading = on_commit_page && !!ref_commit && !ref_commit.is_loaded && !reference_error;
  const sides = useMemo(() => shown_sides({
    new_side: { label: new_label, color: new_color },
    reference: { id: reference_id, index: selected.ref_index, label: reference_label, color: reference_color, loading: reference_loading, error: reference_error },
    together, base: selected.base,
  }), [new_label, new_color, reference_id, reference_label, reference_color, reference_loading, reference_error, selected.ref_index, together, selected.base]);
  // Sorting runs by a metric's change, when the new results are the baseline of several references: by how far apart
  // the results are. Only then: the runs aren't matched and sorted again each time a reference's runs load.
  const by_change = changed_metric(selected.sort_by) !== null;
  const spread = useMemo(() => by_change ? spread_sorter(sides) : undefined, [by_change, sides]);

  // The configuration comes from the batch shown (not filtered), else its commit, else the project:
  // it changes only with the data, not when users filter or sort outputs
  const { selected_batch_new, selected_batch_ref, filter_batch_new, filter_batch_ref, sort_by, sort_order, group_by, selected_metrics } = selected;
  const raw_new_batch = new_commit?.batches?.[available_batch(new_commit, selected_batch_new)];
  // only from their `data`: runs that finish change the batch and the commit, not how their metrics show
  const new_batch_data = raw_new_batch?.data, new_commit_data = new_commit?.data;
  const config = useMemo(
    () => compute_config({ new_batch: { data: new_batch_data }, new_commit: { data: new_commit_data }, project_data: new_project_data, selected: { selected_metrics } }),
    [new_batch_data, new_commit_data, new_project_data, selected_metrics],
  );
  // how runs find their reference run: the same object while the rules are the same (rules_from_query)
  const reference_rules = selected.reference_rules;
  // While runs finish, those shown stay where people saw them. `settled`: { key, attention }, for the results of `key`
  const [settled, setSettled] = useState(/** @type {{ key: string, attention: Record<string, Attention> } | null} */ (null));
  const results_key = [new_project, new_commit?.id, selected_batch_new, selected.ref_project, ref_commit?.id, selected_batch_ref].join('|');
  const settled_attention = settled?.key === results_key ? settled.attention : undefined;
  const batches = useMemo(() => compute_batches({
    new_commit: new_commit || undefined,
    ref_commit: ref_commit || undefined,
    selected: { selected_batch_new, selected_batch_ref, filter_batch_new, filter_batch_ref, sort_by, sort_order, group_by, rules: reference_rules, spread, settled: settled_attention },
    metrics: config.metrics,
  }), [new_commit, ref_commit, selected_batch_new, selected_batch_ref, filter_batch_new, filter_batch_ref, sort_by, sort_order, group_by, config.metrics, reference_rules, spread, settled_attention]);
  const { attention } = batches;
  // finished batches don't change: there's nothing to hold. Before the reference's runs are there, no order to keep.
  const results_loaded = !!new_commit?.is_loaded && (!ref_commit || !!ref_commit.is_loaded);
  if (results_loaded && !settled_attention && has_unfinished(attention)) setSettled({ key: results_key, attention });
  const moved = useMemo(() => nb_moved(settled_attention, attention), [settled_attention, attention]);
  const reorder = useCallback(() => setSettled({ key: results_key, attention }), [results_key, attention]);

  // The view the page opens on: qaboard.yaml's choice, else the most useful with what the project set up (routing/defaultViews.js).
  // Once the batch's runs say enough, it stays the same for the batch: runs finishing don't change the page under users.
  const configured_tab = config.config.outputs?.default_tab_details ?? project_data.data?.qatools_config?.outputs?.default_tab_details;
  const facts = useMemo(
    () => batch_facts({ config_outputs: config.config.outputs, outputs: batches.new_batch.outputs }),
    [config.config.outputs, batches.new_batch.outputs],
  );
  const facts_key = `${new_project}|${new_commit?.id}|${raw_new_batch?.id ?? selected_batch_new}`;
  const [settled_facts, setSettledFacts] = useState(/** @type {{ key: string, facts: ReturnType<typeof batch_facts> } | null} */ (null));
  if (facts.ready && settled_facts?.key !== facts_key) setSettledFacts({ key: facts_key, facts });
  const shown_facts = settled_facts?.key === facts_key ? settled_facts.facts : facts;
  const automatic_view = automatic_default_view(shown_facts);
  const default_views = useMemo(() => default_views_of(configured_tab, automatic_view), [configured_tab, automatic_view]);
  const selected_views = useMemo(
    () => selected.selected_views ?? default_views,
    [selected.selected_views, default_views],
  );

  const compared = useMemo(/** @returns {Comparison["compared"]} */ () => [
    {
      key: 'new', label: new_label, default_label: new_milestone ? milestone_name(new_milestone) : 'new', color: new_color, project: new_project, commit: new_commit,
      batch: batches.new_batch, filter: filter_batch_new, milestone: new_milestone, id: 'new', name_pending: !milestones_known,
    },
    {
      key: 'reference', label: shown_reference.display_label, default_label: shown_reference.default_label, color: shown_reference.color, number: shown_reference.number,
      project: selected.ref_project, commit: ref_commit, batch: batches.ref_batch, filter: filter_batch_ref, milestone: shown_reference.milestone,
      id: shown_reference.id, name_pending: shown_reference.name_pending, latest: shown_reference.latest,
    },
  ], [new_label, new_color, new_project, new_commit, batches, filter_batch_new, new_milestone, milestones_known, shown_reference, selected.ref_project, ref_commit, filter_batch_ref]);
  // what viewers call the new and reference results, and their colors: labels.new, labels.colors.reference...
  const labels = useMemo(() => ({
    new: compared[0].label,
    reference: compared[1].label,
    colors: { new: compared[0].color, reference: compared[1].color },
  }), [compared]);

  // All the metrics of the runs, declared or not. The batch's used metrics are a new Set when users filter or sort runs:
  // the metrics change only with their keys, so that output cards don't re-render.
  const used_metrics_key = used_metrics_signature(batches.new_batch.used_metrics);
  const metrics = useMemo(
    () => with_used_metrics(config.metrics, used_metrics_key),
    [config.metrics, used_metrics_key],
  );

  return useMemo(
    () => ({ selected, project, pathname, project_data, list: searched_list, unsearched_list: default_list, new_commit, ref_commit, ...batches, ...config, metrics, moved, reorder, selected_views, default_views, references, compared, labels, together, together_mode, sides }),
    [selected, project, pathname, project_data, searched_list, default_list, new_commit, ref_commit, batches, config, metrics, moved, reorder, selected_views, default_views, references, compared, labels, together, together_mode, sides],
  );
}

export const ComparisonContext = createContext(/** @type {Comparison | null} */ (null));

// The references shown together, on their own: run cards read them, and don't render again when anything else about
// the comparison changes
export const TogetherContext = createContext(no_together);
// ...and the results shown, with the base (useComparison().sides). None without a comparison.
export const SidesContext = createContext(/** @type {ShownSide[] | null} */ (null));

// ...and what else run cards need: see Page in src/api/types.d.ts. null without a comparison.
const PageContext = createContext(/** @type {Page | null} */ (null));
// The comparison as it was last shown, see useComparisonStore()
/** @type {(comparison: Comparison | null) => StoreApi<Comparison | null>} */
const comparison_store = comparison => createStore(() => comparison);
const StoreContext = createContext(comparison_store(null));

// Tests and playgrounds give a part of the comparison: what their components read
/** @param {{ value: Comparison, children?: ReactNode }} props */
export const ProvideComparison = ({ value, children }) => {
  const { project, pathname, labels, new_batch, ref_batch, ref_lookup, unrelated_reference, selected, together = no_together, sides = null } = value;
  const reference_rules = selected?.reference_rules;
  const new_key = `${pathname} ${new_batch?.id}`;
  const key = `${new_key} ${ref_batch?.id}`;
  const page = useMemo(
    () => ({ project, labels, ref_batch, ref_lookup, unrelated_reference, reference_rules, new_key, key }),
    [project, labels, ref_batch, ref_lookup, unrelated_reference, reference_rules, new_key, key],
  );
  const [store] = useState(() => comparison_store(value));
  useLayoutEffect(() => store.setState(value, true), [store, value]);
  return createElement(ComparisonContext.Provider, { value },
    createElement(StoreContext.Provider, { value: store },
      createElement(PageContext.Provider, { value: page },
        createElement(TogetherContext.Provider, { value: together },
          createElement(SidesContext.Provider, { value: sides }, children)))));
};

/** @param {{ children?: ReactNode }} props */
export const ComparisonProvider = ({ children }) => createElement(ProvideComparison, { value: useComparisonState() }, children);

// useComparison().together, or none without a comparison (e.g. the Trends page's previews)
/** @type {() => TogetherReference[]} */
export const useReferencesTogether = () => useContext(TogetherContext);
// useComparison().sides, or null without a comparison
/** @type {() => ShownSide[] | null} */
export const useSides = () => useContext(SidesContext);

// What run cards and their viewers need of the page, or null without a comparison
/** @type {() => Page | null} */
export const usePage = () => useContext(PageContext);

// The comparison shown when people act: useComparisonStore().getState() in handlers, null without a comparison. To render
// from it, useStore() with a selector: it's a render late, only for what stands alone, like a count.
/** @type {() => StoreApi<Comparison | null>} */
export const useComparisonStore = () => useContext(StoreContext);

// Everything about the comparison of the new and reference commits: commits, batches, configuration and metrics
/** @type {() => Comparison | null} */
export const useComparison = () => useContext(ComparisonContext);

// What viewers call the new and reference results, and their colors: { new, reference, colors: { new, reference } }.
// Those given, else the page's (useComparison().labels): milestones' names, what users called them...
/**
 * @template [L=Labels]
 * @param {L | null} [labels]
 * @returns {L | Labels | undefined}
 */
export const useLabels = labels => {
  const page = usePage();
  return labels ?? page?.labels;
};

// The commits listed on the current page. With `ignore_search`, the list without the search from the URL
/** @param {{ ignore_search?: boolean }} [options] */
export const useCommitsList = ({ ignore_search = false } = {}) => {
  const comparison = /** @type {Comparison} */ (useContext(ComparisonContext));
  return ignore_search ? comparison.unsearched_list : comparison.list;
};
