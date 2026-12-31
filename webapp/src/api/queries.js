// @ts-check
// Server state: what we fetch from the API, cached and kept fresh by TanStack Query.
// https://tanstack.com/query/latest/docs/framework/react/guides/query-options
//
// Query keys start with the resource, then the project, so that we can invalidate e.g. all the
// commit lists of a project with queryClient.invalidateQueries({ queryKey: ['commits', project] })
import { queryOptions, infiniteQueryOptions, hashKey, replaceEqualDeep } from "@tanstack/react-query";
import { is_running } from "../runs/runStatus";

import { http, errorMessage, errorReason, errorStatus } from "./http";
import { normalize_projects, normalize_project, normalize_commit } from "./normalize";
import { setDefaultGitHostname } from "../git";
import { run_ref } from "../utils/runFilters";
import { run_file_url, setPathMappings } from "../utils/paths";
import { isStarting } from "../components/logs/submissions";
import { experiment_of } from "../runs/tree";


/** @import { Query, QueryClient, QueryKey } from "@tanstack/react-query" */
/** @import * as api from "./schema" */
/** @import { AnyBatch, CommitArtifacts, ListedBatch, ListedCommit, ManifestFile, Run, SimilarBatch, SiteConfig, User } from "./types" */
/** @typedef {string | null | undefined} Text */
/** @typedef {Record<string, number>} Targets  the metrics to aggregate, with their targets */

/** @type {SiteConfig} */
export const default_site_config = {
  image_servers: { default: '/iiif/2/' },
  login_type: 'LOCAL',
  login_required: false,
  sandbox_html: false,
  sentry_dsn: null,
  posthog_api_key: null,
  posthog_host: null,
  path_mappings: [],
  // what people and runs share with the server (backend/storage.py). Servers from before it answer nothing: shared.
  // shared_folders: runs may name folders of a storage the server reads; shared_paths: people open the server's folders
  // from their machines. Without it the web app offers no paths to copy and no exports to a folder (useSharedPaths)
  storage: { shared_folders: true, shared_paths: true },
  // where people can export runs' files (backend/export_destinations, storage.export_destinations): null until the server
  // says, then e.g. { destinations: ["folder"] }. Without it, what servers offer by default: folders where people open
  // the server's folders, else zips (exportDestinations in utils/paths.js)
  exports: null,
  // where the image viewer finds annotations (backend/backend/annotations.py)
  annotation_sources: [],
  docs_root: '/',
  // what scripts install to use qa here: qaboard, and the site's package if any (the server says)
  cli_requirements: ['qaboard'],
  avatar_url_template: null,
  sentry_traces_sample_rate: 0.2,
  sentry_environment: 'production',
  sentry_trace_lifecycle: 'static',
  git_web_url: 'https://gitlab.com',
  git_hosts: [],
  support_url: 'https://github.com/Samsung/qaboard/issues',
  // what users see this server called (web.app_name), e.g. a managed service's: the docs still say QA-Board
  app_name: 'QA-Board',
  // the line at the bottom of the pages, with [label](url) links (web.footer). null: none. Until the server answers:
  // none, so that servers with another name never show the open-source project's credits
  footer: null,
  // what signed-out visitors see first, above the projects (web.welcome_title, web.welcome_text)
  welcome: { title: null, text: null },
  // the projects Explore shows first (web.featured_projects): visitors see those they can read
  featured_projects: [],
  // views worth opening first, per project (web.showcases): [{project, title, text, link}], of the projects users can read
  showcases: [],
  // a square image shown before the name, and as the tabs' icon (web.logo_url)
  logo_url: null,
  login_hint: null,
  webcde_installer: null,
  // whether users can ask for an email when the batches they start end
  email_notifications: false,
  // whether runs sent without a token are accepted: "off", "warn" (accepted, marked unverified) or "token"
  ingest_auth: 'off',
  // the lifetime of the tokens users create (null: no maximum, tokens without an expiry date are allowed)
  tokens: { default_lifetime_days: 90, max_lifetime_days: null },
  // what admins announce on every page: {text, level: info | warning | danger, starts_at, ends_at}, or null (banner.*)
  banner: null,
  // read-only mode: {message}, or null (maintenance.read_only)
  read_only: null,
};

// Some helpers read the site's configuration outside of React
/** @type {(config: Partial<SiteConfig> | undefined) => void} */
export const applySiteConfig = config => {
  setPathMappings(config?.path_mappings ?? default_site_config.path_mappings);
  setDefaultGitHostname(config?.git_web_url ?? default_site_config.git_web_url);
};

export const siteConfigQuery = queryOptions({
  queryKey: ['config'],
  // When it fails (e.g. during a deploy), useSiteConfig() gives defaults, and we retry
  queryFn: async ({ signal }) => {
    /** @type {{ data: Partial<SiteConfig> }} */
    const { data } = await http.get('/api/v1/config', { signal });
    applySiteConfig(data);
    return data;
  },
  staleTime: 5 * 60 * 1000,
});


/** @type {User} */
export const logged_out_user = {
  is_logged: false,
  user_id: null,
  user_name: null,
  full_name: null,
  email: null,
  is_admin: false,
};

// Who we are. With a disabled or pending account we are signed out, and say why with `reason` ("user_disabled",
// "user_pending") and `error` (the server's sentence). Servers answer it once, with 200 {is_authenticated: false, reason,
// error} (older ones: 401), then close the session: the next answers are plain anonymous, so we keep the reason until
// users sign in again. Pending users keep their session: `pending` is what their page shows
// ({user_name, full_name, email, request: {message, status, created_at...} or null, reviewers: [names]}).
/** @type {unknown[]} */
const account_reasons = ['user_disabled', 'user_pending'];
/** @type {(previous: User | undefined, reason: string | null, error: string | null, pending?: Record<string, any> | null) => User} */
const signedOut = (previous, reason, error, pending = null) => {
  if (account_reasons.includes(reason)) return { ...logged_out_user, reason, error: error || null, ...(pending ? { pending } : {}) };
  if ((!reason || reason === 'sign_in_required') && !previous?.is_logged && account_reasons.includes(previous?.reason)) return /** @type {User} */ (previous);
  return logged_out_user;
};

export const userQuery = queryOptions({
  queryKey: ['me'],
  /** @returns {Promise<User>} */
  queryFn: async ({ signal, client }) => {
    /** @type {User | undefined} */
    const previous = client?.getQueryData(['me']);
    /** @type {api.Me & Pick<User, "pending">} */
    let data;
    try {
      data = (await http.get('/api/v1/user/me/', { signal })).data;
    } catch (/** @type {any} */ error) {
      if (error?.response?.status !== 401) throw error;
      const reason = errorReason(error);
      return signedOut(previous, reason, reason ? errorMessage(error) : null);
    }
    const { is_authenticated, user_id, user_name, full_name, email, login_type, is_admin, status, kind, token } = data ?? {};
    if (!is_authenticated) return signedOut(previous, data?.reason ?? null, typeof data?.error === 'string' ? data.error : null, data?.pending ?? null);
    // the server says them all when people are signed in
    return /** @type {User} */ ({ is_logged: true, user_id, user_name, full_name, email, login_type, is_admin: !!is_admin, status: status ?? 'active', kind: kind ?? 'human', token: token ?? null });
  },
  staleTime: 5 * 60 * 1000,
});


// All the projects, with only what lists need from their data (git info, qaboard.yaml's project section):
// sites have hundreds of projects. The rest comes with projectQuery.
export const projectsQuery = queryOptions({
  queryKey: ['projects'],
  queryFn: async ({ signal }) => normalize_projects((await http.get('/api/v1/projects', { params: { summary: true }, signal })).data),
  staleTime: 60 * 1000,
});

// Lists of commits and what they wait for stay in memory as long as people may come back to them in a tab: they show at
// once, and refresh in the background. queryClient.js keeps the latest between visits.
export const revisit_gc_time = 24 * 3600 * 1000;

/** @param {Text} project */
export const projectQuery = project => queryOptions({
  queryKey: ['project', project],
  // the API answers with the project's data, /api/v1/projects with {[id]: {data, ...}}
  // background: no toast when signed out, the page says to sign in (NoProjectAccess), or lists the group (GroupPage)
  queryFn: async ({ signal }) => normalize_project({ id: /** @type {string} */ (project), data: (await http.get('/api/v1/project', { params: { project }, signal, background: true })).data }),
  enabled: !!project,
  staleTime: 60 * 1000,
  gcTime: revisit_gc_time,
});

// The buckets a project's inputs are in, that QA-Board reads (Admin → Storage, for "Inputs"): their URLs. Older servers: none
/** @param {Text} project */
export const inputBucketsQuery = project => queryOptions({
  queryKey: ['input-buckets', project],
  queryFn: async ({ signal }) => {
    try {
      return (/** @type {Array<{ url: string }>} */ ((await http.get('/api/v1/input-buckets', { params: { project }, signal })).data?.buckets ?? [])).map(bucket => bucket.url);
    } catch (/** @type {any} */ error) {
      if (error?.response?.status === 404) return [];
      throw error;
    }
  },
  enabled: !!project,
  staleTime: 5 * 60 * 1000,
});

// The most recently active branches whose name contains `search`
export const branches_limit = 50;
/** @param {Text} project */
export const branchesQuery = (project, search = '') => queryOptions({
  queryKey: ['branches', project, search],
  queryFn: async ({ signal }) => {
    /** @type {{ data: string[] }} */
    const { data } = await http.get('/api/v1/project/branches', { params: { project, q: search, limit: branches_limit }, signal });
    return [...new Set(data.map(branch => branch.replace('origin/', '')))];
  },
  enabled: !!project,
  // while users type, keep showing the previous matches (of the same project)
  placeholderData: (previous, previous_query) => previous_query?.queryKey[1] === project ? previous : undefined,
  staleTime: 5 * 60 * 1000,
});


// Lists ask for each qaboard.yaml and its metrics once (?config=once): most of the response, and often the same for all
// commits. Those with the same as a commit before them say which one: we give them what it has.
/** @type {(commits: api.Commit[]) => api.Commit[]} */
const with_configs = commits => {
  const by_id = new Map(commits.map(commit => [commit.id, commit]));
  return commits.map(({ same_config_as, ...commit }) => {
    if (!same_config_as) return commit;
    const { qatools_config, qatools_metrics } = by_id.get(same_config_as)?.data ?? {};
    return { ...commit, data: { ...commit.data, ...(qatools_config !== undefined && { qatools_config }), ...(qatools_metrics !== undefined && { qatools_metrics }) } };
  });
};

// commits pushed in the last seconds are shown even without results: their CI may still be running
/** @type {(data: api.Commit[]) => ListedCommit[]} */
const normalize_commits = data => {
  const now = Date.now();
  return with_configs(data).map(commit => ({ ...normalize_commit(commit), is_recent: now - /** @type {any} */ (new Date(/** @type {string} */ (commit.authored_datetime))) < 15 * 1000 }));
};

// The commits that other lists have (before a search, for other dates...) keep the same objects when they didn't change: their
// rows don't render again. Structural sharing does it for a list's refreshes only.
/** @type {(client: QueryClient, project: Text, commits: ListedCommit[]) => ListedCommit[]} */
const sharing_commits = (client, project, commits) => {
  const known = new Map(client.getQueriesData({ queryKey: ['commits', project] }).flatMap(([, data]) => commits_of(data)).map(commit => [commit.id, commit]));
  return commits.map(commit => replaceEqualDeep(known.get(commit.id), commit));
};

// The commits of a project, a branch or a committer, in a date range.
// `metrics` are aggregated over each commit's batches by the server.
/** @typedef {{ project: Text, branch?: Text, committer?: Text, from?: string, to?: string }} CommitsFilters  from, to: ISO dates */
/** @param {CommitsFilters & { metrics?: Targets, [param: string]: any }} filters  the others are parameters of /api/v1/commits */
export const commitsQuery = ({ project, branch, committer, from, to, metrics, ...extra_params }) => queryOptions({
  queryKey: ['commits', project, { branch, committer, from, to, metrics, ...extra_params }],
  queryFn: async ({ signal }) => {
    const url = committer ? '/api/v1/commits/' : `/api/v1/commits/${branch ?? ''}`;
    /** @type {{ data: api.Commit[] }} */
    const { data } = await http.get(url, {
      params: { project, committer, from, to, metrics: JSON.stringify(metrics ?? {}), config: 'once', ...extra_params },
      signal,
    });
    return normalize_commits(data);
  },
  enabled: !!project,
  // when the date range or branch changes, keep showing the previous list until the new one is there.
  // Not when the project changes: we'd show another project's commits.
  placeholderData: (previous, previous_query) => previous_query?.queryKey[1] === project ? previous : undefined,
  staleTime: 30 * 1000,
  // with all their outputs, lists can take tens of MB
  gcTime: extra_params.with_outputs ? 60 * 1000 : revisit_gc_time,
});


// The same, one page at a time, newest first. With `q`, the server searches the whole history
// (unless from/to are given), e.g. "fix -wip branch:dev committer:alice" (see backend/backend/search.py).
// Pages are {commits, has_more}.
export const commits_page_size = 50;
/** @type {(filters: Pick<CommitsFilters, "branch" | "committer">) => string} */
const commits_url = ({ branch, committer }) => committer ? '/api/v1/commits/' : `/api/v1/commits/${branch ?? ''}`;
// `scope`: "mine" for the commits users wrote or have batches in, `origin`: e.g. "webapp,local" to leave out the CI's
// `viewer`: whose lists of "mine" they are, only for the cache.
// `user`: with scope "mine", someone else's (their user name).
/** @typedef {{ scope?: 'mine', origin?: string, viewer?: number | null, user?: string }} Whose */
/** @param {CommitsFilters & Whose & { metrics?: Targets, q?: string, page_size?: number }} filters */
export const commitsPagesQuery = ({ project, branch, committer, from, to, metrics, q, scope, origin, viewer, user, page_size = commits_page_size }) => infiniteQueryOptions({
  queryKey: ['commits', project, { branch, committer, from, to, metrics, q, scope, origin, viewer, user, page_size, pages: true }],
  queryFn: async ({ client, signal, pageParam }) => {
    /** @type {{ data: api.Commit[], headers: Headers }} */
    const { data, headers } = await http.get(commits_url({ branch, committer }), {
      params: { project, committer, from, to, q, scope, origin, user, metrics: JSON.stringify(metrics ?? {}), config: 'once', limit: page_size, offset: pageParam },
      signal,
    });
    // servers that predate pagination answer with everything at once, without the header
    return { commits: sharing_commits(client, project, normalize_commits(data)), has_more: headers?.get('X-Has-More') === 'true' };
  },
  initialPageParam: 0,
  getNextPageParam: (last_page, pages, last_offset) => last_page.has_more ? last_offset + last_page.commits.length : undefined,
  enabled: !!project,
  // like commitsQuery: the previous list until the new one is there, unless the project changed
  placeholderData: (previous, previous_query) => previous_query?.queryKey[1] === project ? previous : undefined,
  staleTime: 30 * 1000,
  // a search has a list for each text people paused on
  gcTime: q ? 5 * 60 * 1000 : revisit_gc_time,
});

// By default lists are about the last days: each day they are another query, and people who come back in the morning only
// have yesterday's. It shows until today's is there. Not other ranges of dates, that people picked.
/** @type {(from?: string, to?: string) => number} */
const nb_days = (from, to) => Math.round((Date.parse(to ?? '') - Date.parse(from ?? '')) / (24 * 3600 * 1000));
/** @type {(queryKey: QueryKey) => string} */
const without_dates = ([kind, project, filters]) => hashKey([kind, project, { .../** @type {CommitsFilters} */ (filters), from: undefined, to: undefined }]);
/** @type {(client: QueryClient, queryKey: QueryKey) => any} */
export const list_of_another_day = (client, queryKey) => {
  const { from, to } = /** @type {CommitsFilters} */ (queryKey[2]);
  const same_list = without_dates(queryKey);
  return client.getQueryCache()
    .findAll({ queryKey: queryKey.slice(0, 2), predicate: query => query.state.data !== undefined })
    .filter(query => {
      const other = /** @type {CommitsFilters | undefined} */ (query.queryKey[2]);
      return nb_days(other?.from, other?.to) === nb_days(from, to) && without_dates(query.queryKey) === same_list;
    })
    .sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt)[0]?.state.data;
};

// How many commits the lists would show: {all, mine, without_ci}. `mine` is null for anonymous users, `user`'s with `user`.
/** @param {CommitsFilters & { user?: string }} filters */
export const commitCountsQuery = ({ project, branch, committer, from, to, user }) => queryOptions({
  queryKey: ['commits', project, { branch, committer, from, to, user, counts: true }],
  queryFn: async ({ signal }) => {
    /** @type {{ data: { all: number, mine: number | null, without_ci: number, mine_without_ci: number | null } }} */
    const { data } = await http.get('/api/v1/commit-counts', { params: { project, branch, committer, from, to, user }, signal });
    return data;
  },
  enabled: !!project,
  placeholderData: (previous, previous_query) => previous_query?.queryKey[1] === project ? previous : undefined,
  staleTime: 30 * 1000,
  gcTime: revisit_gc_time,
});

// While runs wait or run, we refresh what shows them every `interval`. Runs can wait for hours (busy queues, stuck
// jobs): when refreshes bring nothing new, we wait as long as nothing has changed, up to 5 minutes.
// Refreshes that bring the same data keep it as is (structural sharing): when we got it is when it last changed.
/** @type {WeakMap<object, number>} */
const changed_at = new WeakMap();
/** @type {(query: Query<any, any, any, any>, interval?: number) => number} */
const pendingRefetchInterval = (query, interval = 15 * 1000) => {
  const { data, dataUpdatedAt } = query.state;
  if (!changed_at.has(data)) changed_at.set(data, dataUpdatedAt);
  const unchanged_for = dataUpdatedAt - /** @type {number} */ (changed_at.get(data));
  return Math.min(Math.max(interval, unchanged_for), 5 * 60 * 1000);
};

// Runs wait or run, or `qa batch` started from QA-Board will start some
/** @type {(batch: Pick<api.Batch, "pending_outputs" | "data">) => boolean} */
const is_pending = batch => batch.pending_outputs > 0 || isStarting(batch);

// Batches, the latest first, with their commit: what users ran. Without `project`, the user's in every project (scope "mine").
// Pages are {batches, has_more}. Refreshed while some of their runs wait or run.
export const batches_page_size = 50;
// `with_deleted`: also the batches that had runs and were deleted, with `deleted: {at, by, runs}` (one project only)
// `user`: with scope "mine", someone else's (their user name). `status`: "pending" for those whose runs wait or run.
/** @param {Omit<CommitsFilters, "committer"> & Whose & { metrics?: Targets, status?: string, page_size?: number, with_deleted?: boolean }} filters */
export const batchesPagesQuery = ({ project, branch, scope, origin, metrics, viewer, user, status, from, to, page_size = batches_page_size, with_deleted }) => infiniteQueryOptions({
  queryKey: ['batches', project ?? null, { branch, scope, origin, metrics, viewer, user, status, from, to, page_size, with_deleted }],
  queryFn: async ({ signal, pageParam }) => {
    /** @type {{ data: ListedBatch[], headers: Headers }} */
    const { data, headers } = await http.get('/api/v1/batches', {
      params: { project, branch, scope, origin, user, status, from, to, metrics: metrics ? JSON.stringify(metrics) : undefined, limit: page_size, offset: pageParam, with_deleted: with_deleted ? 'true' : undefined },
      signal,
    });
      // servers that don't know this endpoint answer with something else: no batches
    return { batches: Array.isArray(data) ? data : [], has_more: Array.isArray(data) && headers?.get('X-Has-More') === 'true' };
  },
  initialPageParam: 0,
  getNextPageParam: (last_page, pages, last_offset) => last_page.has_more ? last_offset + last_page.batches.length : undefined,
  placeholderData: (previous, previous_query) => previous_query?.queryKey[1] === (project ?? null) ? previous : undefined,
  staleTime: 15 * 1000,
  gcTime: revisit_gc_time,
  refetchInterval: query => (query.state.data?.pages?.length ?? 0) === 1 && /** @type {NonNullable<typeof query.state.data>} */ (query.state.data).pages[0].batches.some(is_pending) ? pendingRefetchInterval(query) : false,
});

// An experiment's batches, the latest first, whoever ran them: what to compare its next runs with (comparison/defaultReference.js).
// `before`: the server's dates are in UTC and don't say it. A commit can have the experiment of several people: a few batches
/** @param {{ project: Text, experiment: Text, before?: string | null }} filters */
export const previousBatchesQuery = ({ project, experiment, before }) => queryOptions({
  queryKey: ['batches-of-experiment', project ?? null, experiment ?? null, before ?? null],
  queryFn: async ({ signal }) => {
    /** @type {{ data: api.BatchWithCommit[] }} */
    const { data } = await http.get('/api/v1/batches', { params: { project, experiment, to: before, limit: 20 }, signal });
    // servers that don't know ?experiment= answer with every batch
    return Array.isArray(data) ? data.filter(batch => experiment_of(batch.label) === experiment) : [];
  },
  enabled: !!project && !!experiment,
  staleTime: 60 * 1000,
});

// The earlier batches that ran the same inputs as a batch, those that ran the most first, each with `same_inputs: {shared, total}`
// (comparison/sameInputs.js). null: the server doesn't know (it ignores what it doesn't know, and answers with every batch)
/** @param {{ project: Text, batch_id: number | string | null | undefined }} filters */
export const sameInputsQuery = ({ project, batch_id }) => queryOptions({
  queryKey: ['batches-with-same-inputs', project ?? null, batch_id ?? null],
  queryFn: async ({ signal }) => {
    /** @type {{ data: SimilarBatch[] }} */
    const { data } = await http.get('/api/v1/batches', { params: { project, same_inputs_as: batch_id, limit: 20 }, signal });
    return Array.isArray(data) && data.every(batch => !!batch.same_inputs) ? data : null;
  },
  enabled: !!project && !!batch_id,
  staleTime: 60 * 1000,
});

// The projects with runs of a commit (its id, or its start), among those people can read, the latest runs first
/** @param {Text} commit_id */
export const commitProjectsQuery = commit_id => queryOptions({
  queryKey: ['commit-projects', commit_id ?? null],
  queryFn: async ({ signal }) => /** @type {{ data: api.CommitProject[] }} */ (await http.get('/api/v1/commit-projects', { params: { commit: commit_id }, signal, background: true })).data,
  enabled: !!commit_id,
  staleTime: 60 * 1000,
});

// Whether people ran something in a project, deleted batches included: at most one batch, any will do. It chooses what
// lists show first, so they wait for it: queryClient.js keeps it for the next visits.
/** @param {{ project: Text } & Pick<Whose, "scope" | "origin" | "viewer">} filters */
export const anyBatchQuery = ({ project, scope, origin, viewer }) => batchesPagesQuery({ project, scope, origin, viewer, page_size: 1, with_deleted: true });
/** @type {(query: { queryKey: readonly any[] }) => boolean} */
export const is_any_batch = ({ queryKey: [resource, , filters] }) => resource === 'batches' && filters?.page_size === 1 && !!filters.with_deleted;
/** @type {(query: { queryKey: readonly any[], state: { data?: any } }) => boolean} */
export const found_batch = query => is_any_batch(query) && query.state.data?.pages?.[0]?.batches.length > 0;

// Lists of commits, whether they are paginated or not. Other queries share their key, like the counts: no commits.
/** @type {(data: any) => ListedCommit[]} */
export const commits_of = data => data?.pages ? /** @type {Array<{ commits?: ListedCommit[] }>} */ (data.pages).flatMap(page => page.commits ?? []) : Array.isArray(data) ? data : [];


// The ETag the server sent with what we cached (the commit endpoint): it identifies the response's content.
// Refreshes send it back, and when nothing changed the server answers 304 without a body: we keep what we have,
// without downloading, parsing and normalizing thousands of outputs again.
/** @type {WeakMap<object, string>} */
const etags = new WeakMap();
/** @type {(data: unknown) => string | undefined} */
export const etag_of = data => (data !== null && typeof data === 'object') ? etags.get(data) : undefined;
/** @type {(data: unknown, etag: string | null | undefined) => void} */
const set_etag = (data, etag) => {
  if (etag && data !== null && typeof data === 'object') etags.set(data, etag);
};
// Structural sharing (TanStack Query's default) may keep the previous objects: they get the new ETag.
// Data set by other means (setQueryData) without one has none: the next refresh downloads everything.
/** @type {(previous: unknown, data: unknown) => unknown} */
export const sharing_etags = (previous, data) => {
  const shared = replaceEqualDeep(previous, data);
  set_etag(shared, etag_of(data));
  return shared;
};
/**
 * @template T
 * @param {{ client?: QueryClient, queryKey: QueryKey, signal?: AbortSignal }} context
 * @param {string} url
 * @param {Record<string, any>} params
 * @param {(data: any) => T} transform
 * @returns {Promise<T>}
 */
export const get_unless_unchanged = async ({ client, queryKey, signal }, url, params, transform) => {
  const cached = client?.getQueryData(queryKey);
  const etag = etag_of(cached);
  try {
    const { data, headers } = await http.get(url, { params, signal, headers: etag ? { 'If-None-Match': etag } : undefined });
    const result = transform(data);
    set_etag(result, headers?.get('ETag'));
    return result;
  } catch (/** @type {any} */ error) {
    if (etag && error?.response?.status === 304) return /** @type {T} */ (cached);
    throw error;
  }
};

// Without an id, the server answers with the latest commit on the branch (by default the project's reference branch)
/** @param {{ project: Text, id?: Text, branch?: Text, batch?: string }} commit */
export const commitQuery = ({ project, id, branch, batch }) => queryOptions({
  queryKey: ['commit', project, id ?? null, { branch, batch }],
  queryFn: context => get_unless_unchanged(context, `/api/v1/commit/${id ?? ''}`, { project, branch, batch }, normalize_commit),
  structuralSharing: sharing_etags,
  enabled: !!project && id !== '',
  staleTime: 10 * 1000,
  // keep up to date while outputs are running. Refreshes that bring something new download all the outputs: 15s per thousand of them at least
  refetchInterval: query => {
    const commit = query.state.data;
    return Object.values(commit?.batches ?? {}).some(is_pending) ? pendingRefetchInterval(query, Math.max(15 * 1000, 15 * nb_outputs(commit))) : false;
  },
});

// What `qa save-artifacts` saved for a commit: { files: { path: { st_size, md5 | sha256, in_git, groups } }, groups, saved_at,
// sent_by, problems, deleted }. See src/artifacts/artifacts.js
/**
 * @param {Text} project
 * @param {Text} commit_id
 */
export const artifactsQuery = (project, commit_id) => queryOptions({
  queryKey: ['artifacts', project, commit_id ?? null],
  /** @returns {Promise<CommitArtifacts>} */
  queryFn: ({ signal }) => http.get(`/api/v1/commit/${encodeURIComponent(/** @type {string} */ (commit_id))}/artifacts/groups`, { params: { project }, signal }).then(r => r.data),
  enabled: !!project && !!commit_id,
  staleTime: 60 * 1000,
});

// A commit without its outputs: its message, branch, and batches with their counts. Commits can have thousands of
// outputs: we use it for the references users stacked but don't look at.
/** @param {{ project: Text, id: Text }} commit */
export const commitSummaryQuery = ({ project, id }) => queryOptions({
  queryKey: ['commit-summary', project, id ?? null],
  queryFn: async ({ signal }) => {
    /** @type {{ data: api.Commit }} */
    const { data } = await http.get(`/api/v1/commit/${id}`, { params: { project, with_outputs: false }, signal });
    return normalize_commit(data);
  },
  enabled: !!project && !!id,
  staleTime: 60 * 1000,
});

// The latest commit of a branch, without its outputs: the comparison header says when a reference is it
/** @param {{ project: Text, branch: Text }} filters */
export const branchHeadQuery = ({ project, branch }) => queryOptions({
  queryKey: ['branch-head', project, branch],
  queryFn: async ({ signal }) => {
    /** @type {{ data: api.Commit }} */
    const { data } = await http.get(`/api/v1/commit/`, { params: { project, branch, with_outputs: false }, signal });
    return normalize_commit(data);
  },
  enabled: !!project && !!branch,
  staleTime: 60 * 1000,
});

// How many outputs the commit has, in all its batches: what fetching it with its outputs costs
/** @type {(commit?: { batches?: Record<string, AnyBatch> } | null) => number} */
export const nb_outputs = commit => Object.values(commit?.batches ?? {})
  .reduce((n, b) => n + (b.valid_outputs ?? 0) + (b.running_outputs ?? 0) + (b.pending_outputs ?? 0) + (b.failed_outputs ?? 0), 0);

// Where to look for a commit in the cache: its own query, or else any list of commits that includes it
/** @type {(queryClient: QueryClient, project: Text, id: Text) => ListedCommit | undefined} */
export const findCachedCommit = (queryClient, project, id) => {
  if (!id) return undefined;
  for (const [, data] of queryClient.getQueriesData({ queryKey: ['commits', project] })) {
    const commit = commits_of(data).find(c => c.id === id);
    if (commit) return commit;
  }
  return undefined;
};

// Projects and their lists are kept for a day in memory, and between visits (queryClient.js): the next person who uses
// this browser may not have access to them. Those on the page (not 'inactive') are asked again instead: see setUser.
/** @type {(queryClient: QueryClient, filters?: { type?: 'inactive' }) => void} */
export const forgetProjects = (queryClient, filters = {}) => queryClient.removeQueries({
  ...filters, predicate: ({ queryKey: [resource] }) => ['project', 'commits', 'batches'].includes(/** @type {string} */ (resource)),
});

// Who users are changes what they can see: we refetch everything, the site's configuration too (signed out, the
// server leaves out how it's set up: path mappings, git hosts... and the featured projects depend on who asks)
/** @type {(queryClient: QueryClient, user: User) => Promise<void>} */
export const setUser = (queryClient, user) => {
  queryClient.setQueryData(userQuery.queryKey, user);
  forgetProjects(queryClient, { type: 'inactive' });
  return queryClient.invalidateQueries({ predicate: query => query.queryKey[0] !== 'me' });
};

// Files of finished outputs rarely change: only when runs are redone
export const output_files_stale_time = 5 * 60 * 1000;

// A file from outputs or artifacts, cached and shared by all the viewers that show it.
// The raw text with responseType 'text', else JSON when it parses.
/**
 * @param {Text} url
 * @param {{ is_running?: boolean, responseType?: 'text' | 'arraybuffer' }} [options]
 */
export const fileQuery = (url, { is_running = false, responseType } = {}) => queryOptions({
  queryKey: ['file', url, ...(responseType === 'text' ? ['text'] : [])],
  queryFn: ({ signal }) => http.get(/** @type {string} */ (url), { signal, responseType }).then(r => r.data),
  enabled: !!url,
  staleTime: is_running ? 0 : output_files_stale_time,
});

export const LISTING = 'manifest.outputs.json';
/** @type {(output: Run | null | undefined) => string | undefined} */
export const manifest_url = output => is_running(output)
  ? `/api/v1/output/${run_ref(output)}/manifest/`
  : run_file_url(output, LISTING);

// The manifest lists all the files created by a run, with their size and hash. It's written after the files are listed, so
// it doesn't list itself: when we read it from the run's folder we know it's there, and we list it too, without a hash
// (viewers/bit_accuracy/checked.js:withListingHash compares two of them).
// Many components need it: the cache lets them share it, and new outputs often share the same reference.
/** @param {Run | null | undefined} output */
export const manifestQuery = output => {
  const url = manifest_url(output);
  return queryOptions({
    queryKey: ['manifest', url],
    /** @returns {Promise<Record<string, ManifestFile>>} */
    queryFn: async ({ signal }) => {
      const saved = await http.get(/** @type {string} */ (url), { signal }).then(r => r.data, error => {
        if (errorStatus(error) !== 404) throw error;
      });
      if (saved !== undefined && typeof saved !== 'string') return { [LISTING]: {}, ...saved };
      // Missing (runs that crashed before saving it) or corrupt (e.g. read while the run writes it): the server lists
      // the run's files. It saves nothing: looking at a run never replaces its manifest, the only one with hashes.
      const { data } = await http.get(`/api/v1/output/${run_ref(output)}/manifest/`, { signal });
      if (typeof data === 'string') throw new Error('Corrupt output manifest.');
      return data;
    },
    enabled: !!output?.output_dir_url,
    // the files of finished outputs don't change
    staleTime: is_running(output) ? 0 : output_files_stale_time,
    refetchInterval: is_running(output) ? 30 * 1000 : false,
  });
};

/** @type {(queryClient: QueryClient, output_dir_url: string) => Promise<void>} */
export const invalidateOutputFiles = (queryClient, output_dir_url) => queryClient.invalidateQueries({
  predicate: ({ queryKey: [kind, url] }) => ['manifest', 'file'].includes(/** @type {string} */ (kind)) && typeof url === 'string' && url.startsWith(`${output_dir_url}/`),
});

// The Runs page's lists (runs/api.js): its runs are those of the commits
/** @type {(queryClient: QueryClient, project: Text) => Promise<void>} */
export const invalidateRuns = (queryClient, project) => queryClient.invalidateQueries({
  predicate: ({ queryKey: [kind, params] }) => (kind === 'runs' || kind === 'experiments') && /** @type {{ project?: string } | undefined} */ (params)?.project === project,
});

// After acting on a commit (deleting a batch, a redo...), refresh everything that shows it
/** @type {(queryClient: QueryClient, project: Text, id: Text) => Promise<void[]>} */
export const invalidateCommit = (queryClient, project, id) => Promise.all([
  queryClient.invalidateQueries({ queryKey: ['commit', project, id] }),
  queryClient.invalidateQueries({ queryKey: ['commits', project] }),
  invalidateRuns(queryClient, project),
]);
