// @ts-check
import { QueryClient } from "@tanstack/react-query";
import { createAsyncStoragePersister } from "@tanstack/query-async-storage-persister";
import { get, set, del } from "idb-keyval";

import { applySiteConfig, found_batch } from "./queries";

/** @import { Query } from "@tanstack/react-query" */
/** @import { Persister } from "@tanstack/react-query-persist-client" */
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
// We also keep what lists of commits wait for, in the projects used recently: their metrics, and whether people ran
// something there (only yes: it stays true, while no would show the wrong list to who just ran their first batch).
/** @type {Set<unknown>} */
const persisted_queries = new Set(['config', 'me', 'projects']);
/** @type {(query: Query) => boolean} */
const recent = query => query.state.dataUpdatedAt > Date.now() - 3 * 24 * 3600 * 1000;
/** @type {(query: Query) => boolean} */
const recent_project = query => (query.queryKey[0] === 'project' || found_batch(query)) && recent(query);

const storage_persister = createAsyncStoragePersister({
  storage: { getItem: get, setItem: set, removeItem: del },
  key: 'qaboard-query-cache',
});
// The cache is saved after any query changes: we don't serialize and write it again when what we keep didn't change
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
  buster: '2',
  dehydrateOptions: {
    /** @type {(query: Query) => boolean} */
    shouldDehydrateQuery: query => (persisted_queries.has(query.queryKey[0]) || recent_project(query)) && query.state.status === 'success',
  },
};

// Once the cache is restored, we use it right away, and check the site config and the user again:
// the session may have expired, or users logged out in another tab.
export const onCacheRestored = () => {
  applySiteConfig(queryClient.getQueryData(['config']));
  return queryClient.invalidateQueries({ predicate: query => ['config', 'me'].includes(/** @type {string} */ (query.queryKey[0])) });
};
