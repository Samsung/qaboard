// @ts-check
// The lists of commits and batches of a project's pages: whose, with the CI's or not, how many
import { useEffect, useMemo, useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { create } from "zustand";
import { persist } from "zustand/middleware";

import { userQuery, logged_out_user, projectQuery, commitsQuery, commitsPagesQuery, commits_of, commits_page_size, anyBatchQuery, list_of_another_day } from "../api/queries";
import { usePrefsStore } from "../stores/prefs";
import { reference_branch_of } from "../defaults";
import { chosen_metrics, list_metric_keys, with_key_metrics } from "../metrics/keyMetrics";
import { useUser } from "../hooks/server";

/** @import { Query } from "@tanstack/react-query" */
/** @import { StoreApi, UseBoundStore } from "zustand" */
/** @import { CommitsList, ListedCommit, Metrics, Project, Selection, User } from "../api/types" */
/** @typedef {{ scope: 'mine' | 'all', is_default: boolean, has_scope: boolean, ready: boolean, user_id: number | null, hide_ci: boolean, user: string | null, fell_back?: boolean, may_show_ci?: boolean, wants_no_ci: boolean }} ListScope */

// The metrics the commits endpoint aggregates per batch (median, average), with their targets:
// The Trends page's (dashboard_metrics), else those that rows of commits and the branch's chart show (metrics/keyMetrics.js).
// Metrics without a target need one: JSON leaves out undefined values, and the server would not aggregate them.
// They don't need to be declared.
/** @type {(qatools_metrics: Metrics | null | undefined, options?: { dashboard?: boolean }) => Record<string, number>} */
export const aggregation_metrics = (qatools_metrics, { dashboard = false } = {}) => {
  const { available_metrics = {}, dashboard_metrics } = qatools_metrics ?? {};
  // The server aggregates a limited number of metrics (max_aggregated_metrics): the most important ones are first
  const keys = dashboard ? (Array.isArray(dashboard_metrics) ? dashboard_metrics : chosen_metrics(qatools_metrics)) : list_metric_keys(qatools_metrics);
  return Object.fromEntries(keys
    .filter(m => !!m)
    .map(m => [m, available_metrics[m]?.target ?? 0]));
};

/** @type {(c: ListedCommit) => boolean} */
const has_batches = c => Object.keys(c.batches ?? {}).length > 0;

// Pages can overlap when new commits arrive between their requests
/** @type {(commits: ListedCommit[]) => ListedCommit[]} */
const unique_commits = commits => {
  const seen = new Set();
  return commits.filter(c => !seen.has(c.id) && seen.add(c.id));
};

// Whose commits the project's pages list: the URL says, else what users last picked in this project, else theirs
// ("mine") if they're signed in. Branch and committer pages, and Trends, are about everyone's.
// {scope, is_default}: the default falls back to everyone's when users have nothing in the project, and theirs show
// the CI's results when they have nothing else (useOwnResults).
// `ready`: we know who the user is, lists wait for it rather than show everyone's, then theirs.
/**
 * @param {Selection} selected
 * @returns {ListScope}
 */
export function useListScope(selected) {
  const { data: user_data, isPending: user_pending } = useQuery(userQuery);
  const user = user_data ?? logged_out_user;
  const remembered = usePrefsStore(state => state.listScope?.[/** @type {string} */ (selected.project)]);
  const own_results = useOwnResults(state => state.keys[`${user.user_id}|${selected.project}`]);
  const { route, branch } = selected;
  const has_scope = route.is_commits && !branch;
  const hide_ci_info = useHideCi(selected, has_scope, user);
  const info = { has_scope, ready: !user_pending && hide_ci_info.ready, user_id: user.user_id ?? null, hide_ci: hide_ci_info.hide_ci, wants_no_ci: hide_ci_info.hide_ci, user: null };
  // without them, their list would be empty
  const hide_ci = info.hide_ci && !(hide_ci_info.is_default && own_results === 'ci');
  /** @type {Omit<ListScope, "is_default">} */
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

// The project's page lists batches or commits: the URL says, else what users last picked, else batches for those who ran
// something in the project (deleted batches count), commits for the others. That doesn't depend on whose or on hiding
// the CI: picking those never changes the view. Searches list commits.
// view: 'batches', 'commits', or null on pages without the choice. view_known: we know the default
/** @type {(options: { selected: Selection, has_scope: boolean }) => { view: 'batches' | 'commits' | null, view_known: boolean }} */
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

// Whether lists of commits leave out the CI's batches: the URL says, else, on the project's page, what users last
// picked there, else yes for those who ran something there outside the CI: they look for it. What colleagues ran
// doesn't hide the CI's results from people who never did.
// Branch and committer pages show the CI's unless the URL says otherwise: their CI's results are what they're about.
/**
 * @param {Selection} selected
 * @param {boolean} has_scope
 * @param {User} user
 * @returns {{ hide_ci: boolean, ready: boolean, is_default?: boolean }}
 */
function useHideCi(selected, has_scope, user) {
  const { route, project } = selected;
  const remembered = usePrefsStore(state => state.listHideCi?.[/** @type {string} */ (project)]);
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

// What users have in the projects where their list was empty: 'ci', commits that only the CI ran: their list shows the
// CI's results, or 'none': they see everyone's. Shared by the page and the sidebar. It takes a few requests one after
// the other to know: we remember it, and check it once per session (`checked`), they may have run something since.
/** @typedef {'ci' | 'none'} OwnResults */
/** @typedef {{ keys: Record<string, OwnResults>, checked: Record<string, boolean>, add: (key: string, results: OwnResults) => void, check: (key: string, is_empty: boolean) => void }} OwnResultsStore */
/** @type {UseBoundStore<StoreApi<OwnResultsStore>>} */
export const useOwnResults = create()(persist(/** @type {(set: StoreApi<OwnResultsStore>["setState"]) => OwnResultsStore} */ (set => ({
  keys: {},
  checked: {},
  add: (key, results) => set(state => ({ keys: { ...state.keys, [key]: results }, checked: { ...state.checked, [key]: true } })),
  check: (key, is_empty) => set(state => ({
    keys: is_empty ? state.keys : Object.fromEntries(Object.entries(state.keys).filter(([other]) => other !== key)),
    checked: { ...state.checked, [key]: true },
  })),
})), { name: 'qaboard-own-results', partialize: state => /** @type {OwnResultsStore} */ ({ keys: state.keys }) }));

// The commits shown on the current page: the project's latest, a branch's or a committer's,
// in the date range from the URL. On the Trends page they come with all their outputs.
// On lists of commits they come in pages (fetchNextPage, hasNextPage...), and the `search` from the URL
// searches all the commits on the server. `ignore_search` gives the list without the search,
// e.g. for the commits selected by default.
/**
 * @param {Selection} selected
 * @param {Project} project_data
 * @param {{ enabled: boolean, refetchInterval?: number, ignore_search?: boolean }} options
 * @returns {CommitsList}
 */
export function useCommitsListState(selected, project_data, { enabled, refetchInterval, ignore_search = false }) {
  const { project, branch, committer, date_range, has_dates, route, selected_batch_new } = selected;
  const queryClient = useQueryClient();
  const paginated = !route.is_history;
  const search = paginated && !ignore_search ? selected.search.trim() : '';
  const dashboard = route.is_history;
  // On branches, metrics can differ from the project's: once we know the latest commit, we ask once more with its metrics.
  const [branch_metrics, setBranchMetrics] = useState(/** @type {{ key: string | null, qatools_metrics?: Metrics }} */ ({ key: null, qatools_metrics: undefined }));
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
  // the default would be their own list, if they had one
  const has_own_default = scope_info.has_scope && scope_info.is_default && (!!fell_back || scope_info.scope === 'mine');
  const addOwnResults = useOwnResults(state => state.add);
  // Searches look at all the commits, whoever ran them and wherever from: e.g. a commit found by its id, whose
  // batches were deleted
  const { scope, hide_ci, user: someone } = scope_info;
  const query_scope = search ? 'all' : scope;
  const query_hide_ci = !search && hide_ci;
  // which commits the list has, whatever their dates (e.g. to look for older ones)
  /** @type {CommitsList["filters"]} */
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
  /** @type {number | ((query: Query<any, any, any, any>) => number | false) | undefined} */
  const pages_refetch_interval = refetchInterval && (query => (query.state.data?.pages?.length ?? 0) > 1 ? false : refetchInterval);
  const pages_options = commitsPagesQuery({ ...params, q: search || undefined, page_size });
  const pages_query = useInfiniteQuery({
    ...pages_options,
    enabled: can_fetch && paginated,
    refetchInterval: pages_refetch_interval,
    placeholderData: (previous, previous_query) => (!has_dates && !search ? list_of_another_day(queryClient, pages_options.queryKey) : undefined)
      ?? /** @type {Function} */ (pages_options.placeholderData)(previous, previous_query),
  });
  const query = paginated ? pages_query : all_query;

  const default_branch = reference_branch_of(project_data, null) ?? undefined;
  const { data: query_data, isPlaceholderData } = query;
  const data = useMemo(() => paginated ? unique_commits(commits_of(query_data)) : /** @type {ListedCommit[] | undefined} */ (query_data), [paginated, query_data]);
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
  // that they ran nothing may be an answer from their last visit: we wait for today's before we remember it
  const no_own_batches = own_batches.data?.pages[0]?.batches?.length === 0;
  const checking_batches = own_batches.isLoading || (scope_info.is_default && no_own_batches && own_batches.isFetching);
  const show_everyone = no_own_commits && scope_info.is_default && no_own_batches && !checking_batches;
  const own_key = `${scope_info.user_id}|${project}`;
  const found_own = show_ci ? 'ci' : show_everyone ? 'none' : null;
  useEffect(() => {
    if (found_own) addOwnResults(own_key, found_own);
  }, [found_own, own_key, addOwnResults]);
  const finding_own = own_list_empty && (own_commits.isLoading || (no_own_commits && checking_batches) || !!found_own);
  // Remembered from another session: is their own list still empty? If not they get it back, already loaded
  const to_check = useOwnResults(state => !!state.keys[own_key] && !state.checked[own_key]);
  const checkOwnResults = useOwnResults(state => state.check);
  const own_again = useInfiniteQuery({
    ...commitsPagesQuery({ ...params, scope: 'mine', viewer: scope_info.user_id, origin: scope_info.wants_no_ci ? 'webapp,local' : undefined, page_size }),
    enabled: can_fetch && to_check && has_own_default && !search,
    placeholderData: undefined,
  });
  const own_again_empty = own_again.isSuccess && !own_again.isFetching ? commits_of(own_again.data).length === 0 : undefined;
  useEffect(() => {
    if (to_check && own_again_empty !== undefined) checkOwnResults(own_key, own_again_empty);
  }, [to_check, own_again_empty, own_key, checkOwnResults]);
  // lists of my commits, or without the CI's, may not have the default branch's latest commit: we ask for it.
  // Branch and committer pages keep their latest listed commit.
  const filtered = query_scope === 'mine' || (query_hide_ci && !branch && !committer);
  // Thanks to TanStack Query's structural sharing, refetches that bring nothing new keep the same arrays
  const derived = useMemo(() => {
    const all = data ?? [];
    // Lists show what the server sends: commits that have or had results, e.g. those whose batches were all
    // deleted, to run tests on them again. Trends asks for the CI's batch only and draws results: it hides commits
    // without them, except recent ones (their CI may still be running).
    const commits = dashboard && all.some(has_batches) ? all.filter(c => c.is_recent || has_batches(c)) : all;
    const latest_commit = filtered ? undefined : branch ? all[0] : all.find(c => c.branch === default_branch);
    return { commits, ids: all.map(c => c.id), latest_commit };
  }, [data, dashboard, branch, default_branch, filtered]);

  // The project's latest commit on its default branch may not be in the pages we loaded:
  // other branches can have many more recent commits. We then ask for it. Lists that can't have it don't wait to know:
  // it shows above them, and would push them down later.
  const wants_latest = enabled && !!project && paginated && !branch && !committer && !!default_branch && (filtered ? can_fetch : query.isSuccess) && !derived.latest_commit;
  const latest_options = commitsQuery({ project, branch: default_branch, from: params.from, to: params.to, metrics, limit: 1 });
  const { data: latest_on_default } = useQuery({
    ...latest_options,
    placeholderData: () => has_dates ? undefined : list_of_another_day(queryClient, latest_options.queryKey),
    enabled: wants_latest,
    refetchInterval,
  });
  const latest_commit = derived.latest_commit ?? (wants_latest ? latest_on_default?.[0] : undefined);

  // Only what pages use: TanStack Query re-renders components when the fields they read change, and spreading
  // the whole query would read them all (dataUpdatedAt, isStale, failureCount...)
  const { error, refetch, isFetching, hasNextPage, fetchNextPage, isFetchingNextPage } = /** @type {typeof all_query & Partial<Pick<typeof pages_query, "hasNextPage" | "fetchNextPage" | "isFetchingNextPage">>} */ (query);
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
