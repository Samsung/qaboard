// @ts-check
import { QueryClient } from "@tanstack/react-query";
import { createAsyncStoragePersister } from "@tanstack/query-async-storage-persister";
import { get, update, del } from "idb-keyval";

import { applySiteConfig, batches_page_size, commits_of, found_batch, is_any_batch, revisit_gc_time } from "./queries";

/** @import { Query } from "@tanstack/react-query" */
/** @import { PersistedClient, Persister } from "@tanstack/react-query-persist-client" */
/** @import { RequestError } from "./types" */

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Failing requests are mostly 404s for commits/batches that don't exist: retrying won't help
      /** @type {(count: number, error: RequestError) => boolean} */
      retry: (count, error) => count < 2 && !(/** @type {number} */ (error?.response?.status) >= 400 && /** @type {number} */ (error?.response?.status) < 500),
      refetchOnWindowFocus: false,
      // Keep data around while users go back and forth between pages
      gcTime: 10 * 60 * 1000,
    },
  },
});

// To show the projects list, the user and the site configuration right away when the app starts,
// we keep them in IndexedDB. They are refreshed in the background.
// So are the projects used recently, with their latest lists of commits and batches, and what these wait for or show: people who
// reload a page, open it in another tab or come back the next day see the list they left, not a loading page.
/** @type {Set<unknown>} */
const persisted_queries = new Set(['config', 'me', 'projects']);
/** @type {(query: { state: { dataUpdatedAt: number } }) => boolean} */
const recent = query => query.state.dataUpdatedAt > Date.now() - 3 * 24 * 3600 * 1000;

// what a project's lists say of deletion rules (rulesQuery in storage/api.js)
/** @type {(query: Query) => boolean} */
const is_project_rules = ({ queryKey: [resource, kind, project] }) => resource === 'storage' && kind === 'rules' && !!project;

// Whether people ran something in a project. The page keeps asking, so a "no" that isn't true anymore only shows until the
// server answers. Not the project's home (runs/home.js): it would send people to the runs and leave them there.
/** @type {(query: Query) => boolean} */
const kept_any_batch = query => found_batch(query) || (is_any_batch(query) && /** @type {any} */ (query.queryKey[2]).scope === 'mine');

// Not the searches, nor the commits with all their outputs, nor very long lists: they take too long to read when the app
// starts. Not empty lists either: they lead to other requests, that would trust them (useCommitsListState).
const max_kept_commits = 100;
/** @type {(query: Query) => boolean} */
const kept_list = ({ queryKey: [resource, project, filters], state: { data } }) => {
  const { q, with_outputs, offset, status, page_size, counts } = /** @type {Record<string, any>} */ (filters ?? {});
  if (!project || q || with_outputs || offset || status) return false;
  if (resource === 'batches') return page_size === batches_page_size && /** @type {any} */ (data)?.pages?.[0]?.batches?.length > 0;
  if (resource !== 'commits') return false;
  if (counts) return true;
  const nb_commits = commits_of(first_page(data)).length;
  return nb_commits > 0 && nb_commits <= max_kept_commits;
};

// Refreshes load all the pages people scrolled through, one after the other: they start again from the first
/** @type {(data: any) => any} */
const first_page = data => data?.pages?.length > 1 ? { pages: data.pages.slice(0, 1), pageParams: data.pageParams.slice(0, 1) } : data;

/** @typedef {PersistedClient["clientState"]["queries"][number]} KeptQuery */
/** @type {(query: KeptQuery) => boolean} */
const is_list = query => ['commits', 'batches'].includes(/** @type {string} */ (query.queryKey[0])) && !is_any_batch(query);
// about 8 pages: each has its list, its counts, the latest commit of the reference branch...
const max_kept_lists = 30;

/** @type {(client: PersistedClient) => unknown} */
const user_of = client => /** @type {any} */ (client.clientState.queries.find(query => query.queryKey[0] === 'me')?.state.data)?.user_id;

// What we save: this tab's, and what other tabs saved before and this one doesn't have. Nothing from another user's (or
// before they signed out). `in_memory`: whether this tab has the query. If it does and doesn't keep it anymore (the
// list is empty now, the server refuses it...) nobody does.
/** @type {(saved: PersistedClient | undefined, client: PersistedClient, in_memory: (hash: string) => boolean) => PersistedClient} */
export const merge_saved = (saved, client, in_memory) => {
  const mine = client.clientState.queries.map(query => ({
    ...query,
    // errors of requests being tried again can't be saved: they have functions
    state: { ...query.state, data: is_list(query) ? first_page(query.state.data) : query.state.data, error: null, fetchFailureReason: null },
  }));
  const same_user = saved?.buster === client.buster && user_of(saved) === user_of(client);
  const others = same_user ? saved.clientState.queries.filter(query => recent(query) && !in_memory(query.queryHash)) : [];
  const queries = [...mine, ...others];
  const lists = queries.filter(is_list).sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt);
  const dropped = new Set(lists.slice(max_kept_lists));
  return { ...client, clientState: { ...client.clientState, queries: queries.filter(query => !dropped.has(query)) } };
};

const in_memory = (/** @type {string} */ hash) => queryClient.getQueryCache().get(hash) !== undefined;
const storage_persister = createAsyncStoragePersister({
  // Saved as objects, not as JSON: the commits of a list share their configuration, and it's written once.
  // The persister only knows text: it gives and gets what (de)serialize do.
  storage: /** @type {any} */ ({
    getItem: get,
    setItem: (/** @type {string} */ key, /** @type {PersistedClient} */ client) => update(key, saved => merge_saved(saved, client, in_memory)),
    removeItem: del,
  }),
  serialize: /** @type {any} */ ((/** @type {PersistedClient} */ client) => client),
  deserialize: /** @type {any} */ ((/** @type {unknown} */ client) => client),
  key: 'qaboard-query-cache',
});
// The cache is saved after any query changes: we don't write it again when what we keep didn't change
/** @type {string | null} */
let persisted_signature = null;
/** @type {Persister} */
const persister = {
  ...storage_persister,
  persistClient: client => {
    const signature = client.buster + client.clientState.queries.map(q => `${q.queryHash}@${q.state.dataUpdatedAt}`).join();
    if (signature === persisted_signature) return;
    persisted_signature = signature;
    return storage_persister.persistClient(client);
  },
  removeClient: () => {
    persisted_signature = null;
    return storage_persister.removeClient();
  },
};

export const persistOptions = {
  persister,
  maxAge: 7 * 24 * 3600 * 1000,
  // bump to discard what's persisted when the shape of the data changes
  buster: '3',
  dehydrateOptions: {
    /** @type {(query: Query) => boolean} */
    shouldDehydrateQuery: query => query.state.status === 'success'
      && (persisted_queries.has(query.queryKey[0]) || (recent(query) && (query.queryKey[0] === 'project' || is_project_rules(query) || kept_any_batch(query) || kept_list(query)))),
  },
  // else what people don't open in the first minutes is forgotten
  hydrateOptions: { defaultOptions: { queries: { gcTime: revisit_gc_time } } },
};

// Once the cache is restored, we use it right away, and check the site config and the user again:
// the session may have expired, or users logged out in another tab.
export const onCacheRestored = () => {
  applySiteConfig(queryClient.getQueryData(['config']));
  return queryClient.invalidateQueries({ predicate: query => ['config', 'me'].includes(/** @type {string} */ (query.queryKey[0])) });
};
