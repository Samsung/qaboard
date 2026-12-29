import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { optimistic } from "../api/optimistic";
import { toaster } from "../toaster";
import { track } from "../telemetry/analytics";
import {
  collectionsQuery, createCollection, saveVersion, updateCollection, setFavorite, setPin, pretty_name,
  is_pinned_for, pin_key, pin_label, everyone, collection_keys,
} from "./api";
import { ref } from '../publicIds';


// The collections users see from a project: its own and its ancestors'. Empty while they load.
export const useCollections = (project, { archived = false } = {}) => {
  const query = useQuery(collectionsQuery(project, { archived }));
  return {
    list: query.data?.collections ?? [],
    my_groups: query.data?.my_groups ?? [],
    // whether the user can create collections in the project: personal ones once signed in. Undefined while loading
    can_create: query.data?.can_create,
    // and share them with the project (collections.write: developers and owners)
    can_share: query.data?.can_share,
    can_pin_everyone: query.data?.can_pin_everyone,
    // how many are archived (older servers: unknown, null)
    archived_count: query.data?.archived_count ?? null,
    isPending: query.isPending && !!project,
    error: query.error,
    refetch: query.refetch,
  };
};


// Saving, archiving, favorites and pins. They toast errors, and throw them, except 409s that callers handle.
export const useCollectionActions = project => {
  const queryClient = useQueryClient();
  const refresh = collection => {
    queryClient.invalidateQueries({ queryKey: ['collections'] });
    // pages are cached by the id their URL has: public or integer
    for (const key of collection_keys(collection)) {
      queryClient.invalidateQueries({ queryKey: ['collection', key] });
      queryClient.invalidateQueries({ queryKey: ['collection-inputs', key] });
      queryClient.invalidateQueries({ queryKey: ['collection-changed-regions', key] });
    }
  };
  // The changes of a cached collection everywhere, lists and pages. `change(collection)`: the fields that change
  const edits_of = (collection, change) => [
    { queryKey: ['collections'], change: data => data.collections
      ? { ...data, collections: data.collections.map(c => c.id === collection.id ? { ...c, ...change(c) } : c) }
      : data },
    ...collection_keys(collection).map(key => ({ queryKey: ['collection', key], change: data => ({ ...data, ...change(data) }) })),
  ];
  // once the server saved it
  const patch = (collection, fields) => {
    for (const { queryKey, change } of edits_of(collection, () => fields))
      queryClient.setQueriesData({ queryKey }, data => data ? change(data) : data);
  };
  const fail = (what, error) => {
    if (error?.response?.status !== 409)
      toaster.show({ message: `Could not ${what}: ${errorMessage(error)}`, intent: Intent.DANGER, timeout: 6000 });
    throw error;
  };

  const create = async fields => {
    try {
      const saved = await createCollection({ project, ...fields });
      track('collection_create', { inputs: fields.inputs.length }, { project_id: project });
      refresh();
      return saved;
    } catch (error) {
      return fail('save the collection', error);
    }
  };

  // a new version with these inputs, on top of `base_version` (`update_regions`: see saveVersion)
  const save = async (collection, { inputs, base_version, notes, update_regions }) => {
    try {
      const saved = await saveVersion(ref(collection), { inputs, base_version, notes, update_regions });
      track('collection_version', { inputs: inputs?.length ?? saved?.version?.size }, { project_id: project });
      refresh(collection);
      return saved;
    } catch (error) {
      return fail(`save a new version of ${pretty_name(collection.name)}`, error);
    }
  };

  const toggleFavorite = async collection => {
    const favorite = !collection.favorite;
    return optimistic(queryClient, {
      edits: edits_of(collection, () => ({ favorite })),
      send: () => setFavorite(ref(collection), favorite, project),
      what: favorite ? 'add the collection to your favorites' : 'remove the collection from your favorites',
    });
  };

  // group: {id, name}, or null for everyone on the project
  const togglePin = async (collection, group) => {
    const pinned = !is_pinned_for(collection, group);
    const pin_for = pin_key(group) === 'everyone' ? null : ref(group) ?? group;
    const message = pinned ? `Pinned ${pretty_name(collection.name)} for ${pin_label(group)}` : `Unpinned ${pretty_name(collection.name)} for ${pin_label(group)}`;
    await optimistic(queryClient, {
      edits: edits_of(collection, c => {
        const others = (c.pinned_for ?? []).filter(g => pin_key(g) !== pin_key(group));
        return { pinned_for: pinned ? [...others, group ?? everyone] : others };
      }),
      send: () => setPin(ref(collection), pin_for, pinned),
      what: pinned ? 'pin the collection' : 'unpin the collection',
    });
    toaster.show({ message, intent: Intent.SUCCESS, icon: 'pin', timeout: 3000 });
  };

  // Archived, a collection keeps all it has, and works where it's used: unarchiving undoes it
  const setArchived = async (collection, archived) => {
    const message = archived ? `Archived ${pretty_name(collection.name)}: hidden from lists, it still works in code and batch files` : `Unarchived ${pretty_name(collection.name)}`;
    const icon = archived ? 'archive' : 'unarchive';
    await optimistic(queryClient, {
      edits: edits_of(collection, () => ({ archived })),
      send: () => updateCollection(ref(collection), { archived }),
      what: archived ? 'archive the collection' : 'unarchive the collection',
    });
    toaster.show({
      message, intent: Intent.SUCCESS, icon, timeout: archived ? 8000 : 5000,
      action: archived ? { text: 'Undo', icon: 'undo', onClick: () => setArchived(collection, false).catch(() => {}) } : undefined,
    });
  };

  const describe = async (collection, fields) => {
    try {
      const saved = await updateCollection(ref(collection), fields);
      patch(collection, fields);
      refresh(collection);
      return saved;
    } catch (error) {
      return fail('save the collection', error);
    }
  };

  // shared: with the project, or personal again (its creator only). It's who can see it: it waits for the server
  const setShared = async (collection, shared) => {
    const message = shared ? `Shared ${pretty_name(collection.name)} with the project` : `${pretty_name(collection.name)} is personal again: only you see it`;
    const icon = shared ? 'people' : 'person';
    try {
      await updateCollection(ref(collection), { shared });
      patch(collection, { shared });
      toaster.show({ message, intent: Intent.SUCCESS, icon, timeout: 5000 });
      refresh(collection);
    } catch (error) {
      return fail(shared ? 'share the collection' : 'make the collection personal', error);
    }
  };

  return { create, save, toggleFavorite, togglePin, setArchived, setShared, describe, refresh };
};
