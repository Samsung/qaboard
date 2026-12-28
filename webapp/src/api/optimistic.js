// @ts-check
// Small edits that show at once: favorites, pins, a group's name... The cache is edited first, then the request is sent.
//   await optimistic(queryClient, {
//     edits: [{ queryKey: ['things'], change: (things, saved) => ... }],
//     send: () => http.put(...),
//     what: 'add it to your favorites',   // toasted if it fails: "Could not add it to your favorites: ..."
//   })
// Answers what `send` does. If it fails: takes back this edit only (not those made since), toasts, and throws.
//
// - Only for what we can compute, and people can do again: a dialog that has to keep what they typed when it isn't saved
//   waits for the server, and so does who can access what.
// - `change` makes the new data (it doesn't edit it in place), and sets values rather than toggles them: we apply it
//   again on newer data. It isn't called on queries that have none yet.
// - `saved`: what `send` answered, undefined until then. When edits overlap we don't know if it was made before or after
//   the others: it stays undefined, and the refetch that follows the last of them says what the server has.
import { Intent } from "@blueprintjs/core";

import { errorMessage } from "./http";
import { toaster } from "../toaster";

/** @import { Query, QueryClient, QueryKey } from "@tanstack/react-query" */
/** @typedef {{ change: (data: any, saved?: any) => any, is_saved?: boolean, saved?: any, overlaps?: boolean }} Edit */

// Queries with edits the server didn't answer: Query => { base: the data without them, shown: with them, edits: [edit] }
/** @type {WeakMap<Query, { base: any, shown: any, edits: Edit[] }>} */
const waiting = new WeakMap();

/** @type {(query: Query) => boolean} */
const has_data = query => query.state.data !== undefined;

// Shows a query's data with other edits: `update(edits)`
/** @type {(queryClient: QueryClient, query: Query, update: (edits: Edit[]) => Edit[]) => void} */
const updateEdits = (queryClient, query, update) => {
  const { base: previous_base, shown, edits: previous } = waiting.get(query) ?? { edits: [] };
  const edits = update(previous);
  waiting.delete(query);
  // e.g. people signed out, and the cache was emptied
  if (queryClient.getQueryCache().get(query.queryHash) !== query || !has_data(query)) return;
  // something else changed the data since (a refetch, an edit that waited for the server): we go on from there
  let base = query.state.data === shown ? previous_base : query.state.data;
  // in the order people made them: an edit is part of the base once those before it are
  while (edits[0]?.is_saved) {
    const { change, saved, overlaps } = /** @type {Edit} */ (edits.shift());
    base = change(base, overlaps ? undefined : saved);
  }
  queryClient.setQueryData(query.queryKey, edits.reduce((data, { change }) => change(data), base));
  if (edits.length > 0) waiting.set(query, { base, shown: query.state.data, edits });
};

/** @type {(queryClient: QueryClient, query: Query, edit: Edit) => void} */
const addEdit = (queryClient, query, edit) => updateEdits(queryClient, query, edits => {
  const all = [...edits, edit];
  if (all.length > 1) for (const e of all) e.overlaps = true;
  return all;
});

/**
 * @template T
 * @param {QueryClient} queryClient
 * @param {{ edits: Array<{ queryKey: QueryKey, change: (data: any, saved?: T) => any }>, send: () => Promise<T>, what?: string }} edit
 * @returns {Promise<T>}
 */
export const optimistic = async (queryClient, { edits, send, what }) => {
  // A refetch on its way would bring the old values back. First loads go on: without them there is nothing to show
  await Promise.all(edits.map(({ queryKey }) => queryClient.cancelQueries({ queryKey, predicate: has_data })));
  const applied = edits.flatMap(({ queryKey, change }) => queryClient.getQueryCache()
    .findAll({ queryKey, predicate: has_data })
    .map(query => ({ query, edit: { change } })));
  for (const { query, edit } of applied) addEdit(queryClient, query, edit);
  try {
    const saved = await send();
    for (const { query, edit } of applied) {
      Object.assign(edit, { is_saved: true, saved });
      updateEdits(queryClient, query, all => [...all]);
    }
    return saved;
  } catch (/** @type {any} */ error) {
    for (const { query, edit } of applied) updateEdits(queryClient, query, all => all.filter(e => e !== edit));
    if (what) toaster.show({ message: `Could not ${what}: ${errorMessage(error)}`, intent: Intent.DANGER, timeout: 6000 });
    throw error;
  } finally {
    // what the server has, unless it's still to hear about another edit: the last one refetches
    for (const { queryKey } of edits) queryClient.invalidateQueries({ queryKey, predicate: query => !waiting.has(query) });
  }
};
