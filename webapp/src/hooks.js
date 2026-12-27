// Hooks that components use to read the app's state: server data from TanStack Query,
// the selection from the URL, preferences from the zustand store.
import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useInfiniteQuery, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { create } from "zustand";

import {
  siteConfigQuery, default_site_config, userQuery, logged_out_user,
  projectsQuery, projectQuery, inputBucketsQuery, branchesQuery, commitsQuery, commitsPagesQuery, commits_of, commits_page_size, commitQuery,
  commitSummaryQuery, findCachedCommit, invalidateCommit, anyBatchQuery,
} from "./api/queries";
import { useReferenceNames } from "./comparison/useReferenceNames";
import { shown_sides, spread_sorter } from "./comparison/sides";
import { changed_metric } from "./selectors/sorting";
import { has_unfinished, nb_moved } from "./selectors/attention";
import { errorMessage } from "./api/http";
import { usePrefsStore } from "./stores/prefs";
import { useSelected, updateSelected, reference_names, side_colors, is_default_name } from "./selection";
import { available_batch, compute_batches, compute_config, reference_matcher } from "./selectors/batches";
import { shared_rules } from "./matching/rules";
import { default_project, reference_branch_of } from "./defaults";
import { useDefaultReference } from "./comparison/defaultReference";
import { milestonesQuery, milestones_of, milestone_name, no_milestones } from "./milestones/api";
import { side_color } from "./sideColors";
import { sharesPaths, exportDestinations, readsFolders, is_bucket_url } from "./utils/paths";
import { with_undeclared_metrics } from "./utils";
import { automatic_default_view, batch_facts, default_views_of } from "./defaultViews";
import { chosen_metrics, list_metric_keys, with_key_metrics } from "./keyMetrics";

// The keys of a Set of metrics, as a string that only changes when they do
export const used_metrics_signature = used_metrics => [...(used_metrics ?? [])].sort().join('\n');

// The project's metrics with all those of the runs (`used_metrics_key`, from used_metrics_signature), declared or not.
// The same object when no metric is missing.
export const with_used_metrics = (metrics, used_metrics_key) => {
  const available_metrics = with_undeclared_metrics(metrics?.available_metrics, used_metrics_key ? used_metrics_key.split('\n') : []);
  return available_metrics === metrics?.available_metrics ? metrics : { ...metrics, available_metrics };
};

export { useSelected, updateSelected };


// With defaults for what the server doesn't say, or while it doesn't answer
export const useSiteConfig = () => {
  const { data } = useQuery(siteConfigQuery);
  return useMemo(() => ({ ...default_site_config, ...data }), [data]);
};
// Until then, useSiteConfig() gives defaults. Kept between visits (api/queryClient.js): only the first one waits
export const useHasSiteConfig = () => useQuery(siteConfigQuery).data !== undefined;

// Whether people open the server's folders from their machines (/api/v1/config's storage.shared_paths): without it,
// offer links, never server paths to copy or folders to export to. Read through the config, so components render again
// when it arrives
export const useSharedPaths = () => sharesPaths(useSiteConfig());

// Whether the server reads folders runs read their inputs from (utils/paths.js readsFolders)
export const useServerReadsFolders = () => readsFolders(useSiteConfig());

// The URLs of the buckets a project's inputs are in (s3://bucket/folder/): [] when it has none, undefined while we
// don't know (loading, or the server didn't answer): callers don't say "not connected" then
// `database`: asked only for inputs in a bucket (a run's test_input_database), [] for the others
const no_buckets = [];
export const useInputBuckets = (project, database) => {
  const asks = is_bucket_url(database);
  const { data } = useQuery({ ...inputBucketsQuery(project), enabled: !!project && asks });
  return asks ? data : no_buckets;
};

// Where people can export runs' files: ["folder"] where they open the server's folders, else ["zip"], or what its admins
// chose among folder, zip, bucket, agent (/api/v1/config's exports.destinations)
export const useExportDestinations = () => exportDestinations(useSiteConfig());

// What users see this server called: QA-Board, or e.g. a managed service's name (web.app_name)
export const useAppName = () => useSiteConfig().app_name || 'QA-Board';

export const useUser = () => useQuery(userQuery).data ?? logged_out_user;

export const useProjects = () => useQuery(projectsQuery);

// The project's most recently active branches matching `search`
export const useBranches = (project, search, { enabled = true } = {}) => useQuery({ ...branchesQuery(project, search), enabled: !!project && enabled });


// A project's metadata and configuration, with the user's preferences
export function useProjectData(project) {
  const { data: from_list } = useQuery({ ...projectsQuery, select: projects => projects?.[project] });
  const { data: from_project } = useQuery(projectQuery(project));
  const is_favorite = usePrefsStore(state => !!state.favorites[project]);
  return useMemo(() => {
    // The list of projects has their dates and number of commits, and only qaboard.yaml's `project` from their
    // configuration; /api/v1/project has their whole configuration and metrics.
    return {
      ...default_project,
      ...from_list,
      ...from_project,
      data: { ...default_project.data, ...from_list?.data, ...from_project?.data },
      is_favorite,
      // Until then, its configuration is the defaults (e.g. the reference branch)
      is_loaded: !!(from_list || from_project),
      // its metrics and visualizations are there too
      has_config: !!from_project,
    };
  }, [from_list, from_project, is_favorite]);
}


// e.g. "404 Sorry, we could not find..."
const commit_error = error => {
  if (!error) return undefined;
  const { status, data } = error.response ?? {};
  return data?.error ? `${status} ${data.error}` : errorMessage(error);
};


// A commit and its batches. Without an id: the latest commit on the branch (by default the project's reference branch).
// While it loads, we show what we know about it from lists of commits.
// When disabled, we show the commit from the list we're given: it's fresher than what we may have cached.
// Returns undefined when there is nothing to show, null when id is '' (meaning: nothing selected).
export function useCommit({ project, id, branch, enabled = true, placeholder }) {
  const queryClient = useQueryClient();
  const query = useQuery({
    ...commitQuery({ project, id, branch }),
    enabled: enabled && !!project && id !== '',
    // (its summary: another reference of the page, that people now compare with)
    placeholderData: () => placeholder ?? findCachedCommit(queryClient, project, id) ?? (id ? queryClient.getQueryData(commitSummaryQuery({ project, id }).queryKey) : undefined),
  });
  const { data, isPlaceholderData, error, isFetched } = query;
  const is_loaded = isFetched && !isPlaceholderData;
  const error_str = commit_error(error);
  return useMemo(() => {
    if (id === '') return null;
    if (!enabled) return placeholder && { ...placeholder, is_loaded: false };
    if (data) return { ...data, is_loaded, error: error_str };
    if (error_str) return { id, batches: {}, is_loaded, error: error_str };
    if (project) return { id, batches: {}, is_loaded: false };
    return undefined;
  }, [id, data, is_loaded, error_str, enabled, project, placeholder]);
}

// To refresh a commit after acting on it: refresh(project, id)
// Hovering an element, or focusing one of its links, for a moment starts loading what the page it leads to needs.
// Returns the props to put on the element.
function useHoverPrefetch(prefetch) {
  const timer = useRef(null);
  const cancel = () => clearTimeout(timer.current);
  useEffect(() => cancel, []);
  const start = () => {
    cancel();
    timer.current = setTimeout(prefetch, 150);
  };
  return { onMouseEnter: start, onFocus: start, onMouseLeave: cancel };
}

// A commit's page: the commit with its outputs, and the reference it's compared to by default
export function usePrefetchCommitPage(project, commit_id) {
  const queryClient = useQueryClient();
  return useHoverPrefetch(() => {
    if (!project || !commit_id) return;
    queryClient.prefetchQuery(commitQuery({ project, id: commit_id }));
    queryClient.prefetchQuery(commitQuery({ project }));
  });
}

// A project's page: its lists of commits wait for the project's metrics (see useCommitsListState)
export function usePrefetchProject(project) {
  const queryClient = useQueryClient();
  return useHoverPrefetch(() => {
    if (project) queryClient.prefetchQuery(projectQuery(project));
  });
}

export function useRefreshCommit() {
  const queryClient = useQueryClient();
  return (project, id) => invalidateCommit(queryClient, project, id);
}


// The metrics the commits endpoint aggregates per batch (median, average), with their targets:
// The Trends page's (dashboard_metrics), else those that rows of commits and the branch's chart show (keyMetrics.js).
// Metrics without a target need one: JSON leaves out undefined values, and the server would not aggregate them.
// They don't need to be declared.
export const aggregation_metrics = (qatools_metrics, { dashboard = false } = {}) => {
  const { available_metrics = {}, dashboard_metrics } = qatools_metrics ?? {};
  // The server aggregates a limited number of metrics (max_aggregated_metrics): the most important ones are first
  const keys = dashboard ? (Array.isArray(dashboard_metrics) ? dashboard_metrics : chosen_metrics(qatools_metrics)) : list_metric_keys(qatools_metrics);
  return Object.fromEntries(keys
    .filter(m => !!m)
    .map(m => [m, available_metrics[m]?.target ?? 0]));
};

const has_batches = c => Object.keys(c.batches ?? {}).length > 0;

// Pages can overlap when new commits arrive between their requests
const unique_commits = commits => {
  const seen = new Set();
  return commits.filter(c => !seen.has(c.id) && seen.add(c.id));
};

// The commits shown on the current page: the project's latest, a branch's or a committer's,
// in the date range from the URL. On the Trends page they come with all their outputs.
// On lists of commits they come in pages (fetchNextPage, hasNextPage...), and the `search` from the URL
// Whose commits the project's pages list: the URL says, else what users last picked in this project, else theirs
// ("mine") if they're signed in. Branch and committer pages, and Trends, are about everyone's.
// {scope, is_default}: the default falls back to everyone's when users have nothing in the project, and theirs show
// the CI's results when they have nothing else (useOwnResults).
// `ready`: we know who the user is, lists wait for it rather than show everyone's, then theirs.
export function useListScope(selected) {
  const { data: user_data, isPending: user_pending } = useQuery(userQuery);
  const user = user_data ?? logged_out_user;
  const remembered = usePrefsStore(state => state.listScope?.[selected.project]);
  const own_results = useOwnResults(state => state.keys[`${user.user_id}|${selected.project}`]);
  const { route, branch } = selected;
  const has_scope = route.is_commits && !branch;
  const hide_ci_info = useHideCi(selected, has_scope, user);
  const info = { has_scope, ready: !user_pending && hide_ci_info.ready, user_id: user.user_id ?? null, hide_ci: hide_ci_info.hide_ci, user: null };
  // without them, their list would be empty
  const hide_ci = info.hide_ci && !(hide_ci_info.is_default && own_results === 'ci');
  const mine = { ...info, scope: 'mine', hide_ci, may_show_ci: hide_ci && hide_ci_info.is_default };
  if (!has_scope) return { ...info, scope: 'all', is_default: true };
  // ?user=alice: alice's work, as "mine" is the user's (links from people's pages). Signed-in users only, like the pages.
  if (selected.user && user.is_logged && selected.user !== user.user_name) return { ...info, scope: 'mine', user: selected.user, is_default: false };
  if (selected.scope === 'mine' && user.is_logged) return { ...mine, is_default: false };
  if (selected.scope) return { ...info, scope: 'all', is_default: false };
  if (!user.is_logged) return { ...info, scope: 'all', is_default: true };
  if ((remembered ?? 'mine') !== 'mine') return { ...info, scope: remembered, is_default: true };
  if (own_results === 'none') return { ...info, scope: 'all', is_default: true, fell_back: true };
  return { ...mine, is_default: true };
}

// Whether lists of commits leave out the CI's batches: the URL says, else, on the project's page, what users last
// picked there, else yes for those who ran something there outside the CI: they look for it. What colleagues ran
// doesn't hide the CI's results from people who never did.
// Branch and committer pages show the CI's unless the URL says otherwise: their CI's results are what they're about.
// The project's page lists batches or commits: the URL says, else what users last picked, else batches for those who ran
// something in the project (deleted batches count), commits for the others. That doesn't depend on whose or on hiding
// the CI: picking those never changes the view. Searches list commits.
// view: 'batches', 'commits', or null on pages without the choice. view_known: we know the default
export const useListView = ({ selected, has_scope }) => {
  const user = useUser();
  const { project } = selected;
  const remembered_view = usePrefsStore(state => state.listView);
  const default_view_needed = has_scope && !selected.list_view && !remembered_view && user.is_logged;
  // the same request as the fallback to everyone's (useCommitsListState)
  const { data: my_batches, isPending: finding_my_batches } = useInfiniteQuery({
    ...anyBatchQuery({ project, scope: 'mine', viewer: user.user_id ?? null }),
    enabled: default_view_needed && !!project,
  });
  const default_view = (my_batches?.pages[0]?.batches?.length ?? 0) > 0 ? 'batches' : 'commits';
  return {
    view: has_scope ? (selected.list_view ?? remembered_view ?? (user.is_logged ? default_view : 'commits')) : null,
    view_known: !default_view_needed || !finding_my_batches,
  };
};

function useHideCi(selected, has_scope, user) {
  const { route, project } = selected;
  const remembered = usePrefsStore(state => state.listHideCi?.[project]);
  const applies = route.is_commits || route.is_committer;
  const wants_default = applies && has_scope && selected.hide_ci === null && remembered === undefined && user.is_logged;
  const { data, isPending } = useInfiniteQuery({
    ...anyBatchQuery({ project, scope: 'mine', origin: 'webapp,local', viewer: user.user_id ?? null }),
    enabled: wants_default && !!project,
  });
  if (!applies) return { hide_ci: false, ready: true };
  if (selected.hide_ci !== null) return { hide_ci: selected.hide_ci, ready: true };
  if (!has_scope) return { hide_ci: false, ready: true };
  if (remembered !== undefined) return { hide_ci: remembered, ready: true };
  if (!user.is_logged) return { hide_ci: false, ready: true };
  // servers that don't know this endpoint answer with something else: we show the CI's
  const batches = data?.pages[0]?.batches;
  return { hide_ci: Array.isArray(batches) && batches.length > 0, is_default: true, ready: !isPending || !project };
}

// What users have in the projects where their list was empty, for the session: 'ci', commits that only the CI ran:
// their list shows the CI's results, or 'none': they see everyone's. Shared by the page and the sidebar.
const useOwnResults = create(set => ({
  keys: {},
  add: (key, results) => set(state => ({ keys: { ...state.keys, [key]: results } })),
}));

// searches all the commits on the server. `ignore_search` gives the list without the search,
// e.g. for the commits selected by default.
function useCommitsListState(selected, project_data, { enabled, refetchInterval, ignore_search = false }) {
  const { project, branch, committer, date_range, route, selected_batch_new } = selected;
  const paginated = !route.is_history;
  const search = paginated && !ignore_search ? selected.search.trim() : '';
  const dashboard = route.is_history;
  // On branches, metrics can differ from the project's: once we know the latest commit, we ask once more with its metrics.
  const [branch_metrics, setBranchMetrics] = useState({ key: null, qatools_metrics: undefined });
  const list_key = `${project}|${branch}`;
  const known_branch_metrics = branch && branch_metrics.key === list_key ? branch_metrics.qatools_metrics : undefined;
  const project_metrics = project_data.data?.qatools_metrics;
  // Trends picks its metrics and loads every run: asking again with the latest commit's would load them twice
  const requested_metrics = (!dashboard && known_branch_metrics) || project_metrics;
  const metrics = useMemo(
    () => aggregation_metrics(requested_metrics, { dashboard }),
    [requested_metrics, dashboard],
  );
  // only mine, without the CI's (see useListScope)
  const scope_info = useListScope(selected);
  const { fell_back } = scope_info;
  const addOwnResults = useOwnResults(state => state.add);
  // Searches look at all the commits, whoever ran them and wherever from: e.g. a commit found by its id, whose
  // batches were deleted
  const { scope, hide_ci, user: someone } = scope_info;
  const query_scope = search ? 'all' : scope;
  const query_hide_ci = !search && hide_ci;
  // which commits the list has, whatever their dates (e.g. to look for older ones)
  const filters = useMemo(() => ({
    project,
    branch: branch ?? undefined,
    committer: committer ?? undefined,
    scope: query_scope === 'mine' ? 'mine' : undefined,
    // lists of mine are the user's: not shared between accounts in the cache
    viewer: query_scope === 'mine' ? scope_info.user_id : undefined,
    // someone else's "mine"
    user: query_scope === 'mine' && someone ? someone : undefined,
    origin: query_hide_ci ? 'webapp,local' : undefined,
  }), [project, branch, committer, query_scope, scope_info.user_id, someone, query_hide_ci]);
  const params = {
    ...filters,
    // searches look at all the commits
    from: search ? undefined : date_range[0].toISOString(),
    to: search ? undefined : date_range[1].toISOString(),
    metrics,
    ...(dashboard ? { with_outputs: true, only_ci_batches: selected_batch_new === 'default' } : {}),
  };
  // We wait for the project's metrics (only /api/v1/project has them): the list depends on them, it's heavy to fetch twice
  const { isFetched: project_fetched } = useQuery(projectQuery(project));
  const can_fetch = enabled && !!project && project_fetched && scope_info.ready;
  const all_query = useQuery({ ...commitsQuery(params), enabled: can_fetch && !paginated, refetchInterval });
  // Branch pages show their metrics over time: we get the whole date range at once
  const page_size = branch && !search ? 1000 : commits_page_size;
  // Infinite queries refetch all their pages one after the other: we only refresh lists users didn't scroll through
  const pages_refetch_interval = refetchInterval && (query => (query.state.data?.pages?.length ?? 0) > 1 ? false : refetchInterval);
  const pages_query = useInfiniteQuery({ ...commitsPagesQuery({ ...params, q: search || undefined, page_size }), enabled: can_fetch && paginated, refetchInterval: pages_refetch_interval });
  const query = paginated ? pages_query : all_query;

  const default_branch = reference_branch_of(project_data, null) ?? undefined;
  const { data: query_data, isPlaceholderData } = query;
  const data = useMemo(() => paginated ? unique_commits(commits_of(query_data)) : query_data, [paginated, query_data]);
  const commit_metrics = branch && !search && !isPlaceholderData ? data?.[0]?.data?.qatools_metrics : undefined;
  const metrics_settings = project_data.data?.metrics_settings;
  const latest_metrics = useMemo(() => commit_metrics && with_key_metrics(commit_metrics, metrics_settings), [commit_metrics, metrics_settings]);
  // once per branch, even if its latest commit's metrics keep changing
  if (latest_metrics && branch_metrics.key !== list_key)
    setBranchMetrics({ key: list_key, qatools_metrics: latest_metrics });
  const qatools_metrics = latest_metrics ?? known_branch_metrics ?? project_metrics;
  // Users' own list is empty: do they have commits here, whatever the dates and with the CI's results? Then we show
  // them, unless they chose to hide the CI's. Without commits nor batches they see everyone's, unless they asked for
  // theirs. Until we know, the list is still loading: we don't say that there is nothing.
  const own_list = paginated && scope === 'mine' && !someone && !search;
  const own_list_empty = own_list && query.isSuccess && !isPlaceholderData && (data?.length ?? 0) === 0;
  const own_commits = useQuery({
    ...commitsQuery({ project, scope: 'mine', viewer: scope_info.user_id, from: new Date(0).toISOString(), metrics: {}, limit: 1 }),
    enabled: own_list_empty,
  });
  const no_own_commits = own_list_empty && own_commits.isSuccess && !own_commits.isPlaceholderData && own_commits.data.length === 0;
  const own_batches = useInfiniteQuery({ ...anyBatchQuery({ project, scope: 'mine', viewer: scope_info.user_id }), enabled: no_own_commits });
  const show_ci = own_list_empty && !!scope_info.may_show_ci && own_commits.isSuccess && !own_commits.isPlaceholderData && own_commits.data.length > 0;
  const show_everyone = no_own_commits && scope_info.is_default && own_batches.data?.pages[0]?.batches?.length === 0;
  if (show_ci || show_everyone)
    addOwnResults(`${scope_info.user_id}|${project}`, show_ci ? 'ci' : 'none');
  const finding_own = own_list_empty && (own_commits.isLoading || (no_own_commits && own_batches.isLoading) || show_ci || show_everyone);
  // Thanks to TanStack Query's structural sharing, refetches that bring nothing new keep the same arrays
  const derived = useMemo(() => {
    const all = data ?? [];
    // Lists show what the server sends: commits that have or had results, e.g. those whose batches were all
    // deleted, to run tests on them again. Trends asks for the CI's batch only and draws results: it hides commits
    // without them, except recent ones (their CI may still be running).
    const commits = dashboard && all.some(has_batches) ? all.filter(c => c.is_recent || has_batches(c)) : all;
    // lists of my commits, or without the CI's, may not have the default branch's latest commit: we ask for it.
    // Branch and committer pages keep their latest listed commit.
    const filtered = query_scope === 'mine' || (query_hide_ci && !branch && !committer);
    const latest_commit = filtered ? undefined : branch ? all[0] : all.find(c => c.branch === default_branch);
    return { commits, ids: all.map(c => c.id), latest_commit };
  }, [data, dashboard, branch, committer, default_branch, query_scope, query_hide_ci]);

  // The project's latest commit on its default branch may not be in the pages we loaded:
  // other branches can have many more recent commits. We then ask for it.
  const wants_latest = enabled && !!project && paginated && !branch && !committer && !!default_branch && query.isSuccess && !derived.latest_commit;
  const { data: latest_on_default } = useQuery({
    ...commitsQuery({ project, branch: default_branch, from: params.from, to: params.to, metrics, limit: 1 }),
    enabled: wants_latest,
    refetchInterval,
  });
  const latest_commit = derived.latest_commit ?? (wants_latest ? latest_on_default?.[0] : undefined);

  // Only what pages use: TanStack Query re-renders components when the fields they read change, and spreading
  // the whole query would read them all (dataUpdatedAt, isStale, failureCount...)
  const { error, refetch, isFetching, hasNextPage, fetchNextPage, isFetchingNextPage } = query;
  const isPending = query.isPending || finding_own;
  const isSuccess = query.isSuccess && !finding_own;
  const has_scope = scope_info.has_scope;
  // whose and whether the CI is hidden are known: lists that depend on them wait for it, rather than show another list first
  const ready = scope_info.ready;
  return useMemo(() => ({
    data, ...derived, latest_commit, date_range, project, search, paginated, qatools_metrics, scope, has_scope, fell_back, hide_ci, filters, ready, user: someone,
    error, refetch, isPending, isSuccess, isFetching, isPlaceholderData, hasNextPage, fetchNextPage, isFetchingNextPage,
  }), [data, derived, latest_commit, date_range, project, search, paginated, qatools_metrics, scope, has_scope, fell_back, hide_ci, filters, ready, someone,
    error, refetch, isPending, isSuccess, isFetching, isPlaceholderData, hasNextPage, fetchNextPage, isFetchingNextPage]);
}


// Commits are often selected by a short id, as "the latest on a branch", or a branch or tag name.
// Once we know their full id, we put it in the URL, so that the page can be shared.
function useCommitIdsInUrl(selected, new_commit, ref_commit) {
  const queryClient = useQueryClient();
  const { new_project, ref_project, new_commit_id, ref_commit_id } = selected;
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
const side_label = (milestone, label, fallback, given) => label && !is_default_name(label) ? label
  : milestone ? milestone_name(milestone) : given || label || fallback;

// The references users selected (see `references` in src/selection.js), with what we know about them:
// their commit (without its outputs, unless we have them already), their name, color...
// The one shown is the reference commit we compare with, fetched as before with its outputs.
// With several references, the page shows them together (`together_mode` 'all': in the image viewers, the metrics and
// the settings, see src/comparison/sides.js), unless users untick them (`ticked`, the `together` of src/selection.js)
// or see one at a time ('one'). `together`: they are shown together with the one shown. Those are fetched with their outputs too: `loading` until we have them.
// `id` identifies a reference whatever its place or its name: its project, commit, batch and filter (a copy of a
// reference that changed none yet is "#2").
// TanStack Query keeps the same array while the commits are the same: the comparison changes only when they do
const commits_state = results => results.map(result => ({
  commit: result.data,
  // placeholders are the commit without its outputs
  loading: result.isLoading || result.isPlaceholderData,
  error: commit_error(result.error),
}));

const reference_ids = sides => {
  const seen = new Map();
  return sides.map(side => {
    const id = `${side.project}/${side.commit_id ?? ''}/${side.batch || 'default'}/${side.filter ?? ''}`;
    seen.set(id, (seen.get(id) ?? 0) + 1);
    return seen.get(id) === 1 ? id : `${id}#${seen.get(id)}`;
  });
};

// naming: what names the references users didn't name, see src/comparison/useReferenceNames.js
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
        display_label: side_label(given[index].name ? undefined : milestone, names[index], undefined, given[index].name),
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
const no_together = [];
const together_fields = ['id', 'key', 'index', 'number', 'label', 'project', 'commit', 'loading', 'error', 'batch', 'match', 'find'];
const same_together = (a, b) => a.length === b.length
  && a.every((entry, i) => together_fields.every(field => entry[field] === b[i][field]) && entry.color.slot === b[i].color.slot);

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
function useComparisonState() {
  const selected = useSelected();
  const { project, new_project, route } = selected;
  const project_data = useProjectData(project);
  const new_project_data = useProjectData(new_project);

  // On the commit page, the commits are fetched with all their outputs, elsewhere they come from the list of commits
  const on_commit_page = route.is_commit;
  // new commits appear on lists of commits, unless they end before today (searches ignore the dates)
  const [loaded_at] = useState(() => Date.now());
  const may_get_new_commits = !!selected.search?.trim() || selected.date_range[1] >= loaded_at;
  const list_options = {
    enabled: !on_commit_page,
    refetchInterval: route.is_list && may_get_new_commits ? 60 * 1000 : undefined,
  };
  const searched_list = useCommitsListState(selected, project_data, list_options);
  // Searching doesn't change the commits compared by default, nor the project's latest commit.
  // Without a search, both are the same queries: this one only observes them.
  const unsearched_list = useCommitsListState(selected, project_data, { ...list_options, enabled: list_options.enabled && !!searched_list.search, ignore_search: true });
  const default_list = searched_list.search ? unsearched_list : searched_list;
  const pick = (id, index) => {
    if (id === '') return '';
    if (on_commit_page) return id ?? undefined;
    return id ?? default_list.ids[index];
  };
  const new_id = pick(selected.new_commit_id, 0);
  const ref_id = pick(selected.ref_commit_id, 1);
  const from_list = id => on_commit_page ? undefined : (default_list.data?.find(c => c.id === id) ?? searched_list.data?.find(c => c.id === id));
  const new_commit = useCommit({ project: new_project, id: new_id, enabled: on_commit_page, placeholder: from_list(new_id) });
  const default_ref_commit = useCommit({ project: selected.ref_project, id: ref_id, enabled: on_commit_page, placeholder: from_list(ref_id) });
  const ref_commit = useDefaultReference({ selected, new_commit, ref_commit: default_ref_commit, enabled: on_commit_page });
  useCommitIdsInUrl(selected, new_commit, ref_commit);
  // to name what we compare
  const { data: milestones = no_milestones, isFetched: has_milestones } = useQuery({ ...milestonesQuery(project), enabled: !!project && on_commit_page });
  // several references together in the image viewer, or one at a time: what the link says, else what users last chose
  const prefers_together = usePrefsStore(state => state.referencesTogether);
  // (then one of them is the base: `base` in src/selection.js)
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
  const config = useMemo(
    () => compute_config({ new_batch: raw_new_batch, new_commit, project_data: new_project_data, selected: { selected_metrics } }),
    [raw_new_batch, new_commit, new_project_data, selected_metrics],
  );
  // how runs find their reference run: the same object while the rules are the same (rules_from_query)
  const reference_rules = selected.reference_rules;
  // While runs finish, those shown stay where people saw them. `settled`: { key, attention }, for the results of `key`
  const [settled, setSettled] = useState(null);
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

  // The view the page opens on: qaboard.yaml's choice, else the most useful with what the project set up (defaultViews.js).
  // Once the batch's runs say enough, it stays the same for the batch: runs finishing don't change the page under users.
  const configured_tab = config.config.outputs?.default_tab_details ?? project_data.data?.qatools_config?.outputs?.default_tab_details;
  const facts = useMemo(
    () => batch_facts({ config_outputs: config.config.outputs, outputs: batches.new_batch.outputs }),
    [config.config.outputs, batches.new_batch.outputs],
  );
  const facts_key = `${new_project}|${new_commit?.id}|${raw_new_batch?.id ?? selected_batch_new}`;
  const [settled_facts, setSettledFacts] = useState(null);
  if (facts.ready && settled_facts?.key !== facts_key) setSettledFacts({ key: facts_key, facts });
  const shown_facts = settled_facts?.key === facts_key ? settled_facts.facts : facts;
  const automatic_view = automatic_default_view(shown_facts);
  const default_views = useMemo(() => default_views_of(configured_tab, automatic_view), [configured_tab, automatic_view]);
  const selected_views = useMemo(
    () => selected.selected_views ?? default_views,
    [selected.selected_views, default_views],
  );

  const compared = useMemo(() => [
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
    () => ({ selected, project, project_data, list: searched_list, unsearched_list: default_list, new_commit, ref_commit, ...batches, ...config, metrics, moved, reorder, selected_views, default_views, references, compared, labels, together, together_mode, sides }),
    [selected, project, project_data, searched_list, default_list, new_commit, ref_commit, batches, config, metrics, moved, reorder, selected_views, default_views, references, compared, labels, together, together_mode, sides],
  );
}

export const ComparisonContext = createContext(null);

// The references shown together, on their own: run cards read them, and don't render again when anything else about
// the comparison changes
export const TogetherContext = createContext(no_together);
// ...and the results shown, with the base (useComparison().sides). None without a comparison.
export const SidesContext = createContext(null);

export const ComparisonProvider = ({ children }) => {
  const comparison = useComparisonState();
  return createElement(ComparisonContext.Provider, { value: comparison },
    createElement(TogetherContext.Provider, { value: comparison.together },
      createElement(SidesContext.Provider, { value: comparison.sides }, children)));
};

// useComparison().together, or none without a comparison (e.g. the Trends page's previews)
export const useReferencesTogether = () => useContext(TogetherContext);
// useComparison().sides, or null without a comparison
export const useSides = () => useContext(SidesContext);

// Everything about the comparison of the new and reference commits: commits, batches, configuration and metrics
export const useComparison = () => useContext(ComparisonContext);

// What viewers call the new and reference results, and their colors: { new, reference, colors: { new, reference } }.
// Those given, else the page's (useComparison().labels): milestones' names, what users called them...
export const useLabels = labels => {
  const comparison = useContext(ComparisonContext);
  return labels ?? comparison?.labels;
};

// The commits listed on the current page. With `ignore_search`, the list without the search from the URL
export const useCommitsList = ({ ignore_search = false } = {}) => {
  const comparison = useContext(ComparisonContext);
  return ignore_search ? comparison.unsearched_list : comparison.list;
};


// For text inputs that edit the URL, e.g. filters: [text, onChange].
// Navigation happens in a React transition: an input bound to the URL directly would lose keystrokes.
// Instead, we keep what users type, and update the URL when they pause.
export function useUrlText(url_value = '', commit, delay = 200) {
  const [text, setText] = useState(url_value);
  // the last value from the URL we know about, to catch changes made elsewhere (back button, links...)
  const [known, setKnown] = useState(url_value);
  // what we wrote in the URL, until it gets there
  const [pending, setPending] = useState(null);
  if (url_value !== known) {
    setKnown(url_value);
    // While our own updates are on their way, users' text wins
    if (pending === null) setText(url_value);
    else if (url_value === pending) setPending(null);
  }
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const onChange = event => {
    const value = event?.target ? event.target.value : event;
    setText(value);
    clearTimeout(timer.current);
    // if users go to another page in the meantime, the text was meant for this one
    const pathname = window.location.pathname;
    timer.current = setTimeout(() => {
      if (window.location.pathname !== pathname) return;
      // when the URL already has it, nothing will change
      setPending(value === known ? null : value);
      commit(value);
    }, delay);
  };
  return [text, onChange];
}
