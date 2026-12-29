// An input's annotations, with optimistic changes (TanStack Query's cache is the state):
// - drawing shows the rectangle at once, with a temporary id until the server answers (onSaved(temporary, saved))
// - changes show at once, and go to the server one after the other for each annotation, each with the version the
//   previous one saved: a quick move then a label don't conflict with each other
// - 409 stale_version: someone changed it meanwhile. We show theirs, drop ours, and say what wasn't saved
// - deleting hides it at once. A change saved after the delete (sent before it) doesn't show it again: deleted
//   annotations stay hidden until they're restored, or the delete fails
// - what people did is undone with the toast's Undo, or Ctrl+Z from the last one: a box drawn is deleted, a deleted one
//   restored, a change put back. It's another change for the server: the history has both
import { useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { track } from "../telemetry/analytics";
import {
  annotationGroupsQuery, inputAnnotationsQuery, inputAnnotationsKey, createAnnotation, updateAnnotation, deleteAnnotation,
  restoreAnnotation, createAnnotationGroup, OWN_GROUP, own_group, updateAnnotationGroup, stale_annotation, temporary_id, person, annotation_label, change_done,
} from "./annotations";


// What a change was, for messages: "the new position", "the labels"
const describe_changes = changes => {
  const parts = [];
  if (['x', 'y', 'w', 'h'].some(key => key in changes)) parts.push('the new position');
  if ('labels' in changes) parts.push('the labels');
  if ('description' in changes) parts.push('the description');
  if ('color' in changes) parts.push('the color');
  return parts.join(' and ') || 'your change';
};

// One at a time: the last thing people did
const undo_toast = 'annotation-undo';
const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

const add_group = (queryClient, project, group) => queryClient.setQueryData(annotationGroupsQuery(project).queryKey, current =>
  current && !current.groups.some(g => g.id === group.id) ? { ...current, groups: [...current.groups, group] } : current);

// The sets of the project, and what users can do: {groups, can_create, own_set_name}
export const useAnnotationGroups = project => {
  const queryClient = useQueryClient();
  const query = useQuery(annotationGroupsQuery(project));
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['fact-sets'] });
    queryClient.invalidateQueries({ queryKey: ['input-facts'] });
    // the run viewers' QA-Board annotations, and whether they ask for them (regionProviders.js)
    queryClient.invalidateQueries({ queryKey: ['image-regions', 'annotations-qaboard'] });
    queryClient.invalidateQueries({ queryKey: ['annotated-inputs'] });
  };
  // a set the project doesn't list yet, e.g. found by its name: listed until the page is loaded again
  const add = group => add_group(queryClient, project, group);
  // errors, e.g. a name that is taken, are thrown: who asked says them where users look
  const create = async fields => {
    const group = await createAnnotationGroup({ project, ...fields });
    track('annotation_set_create', { kind: group?.kind }, { project_id: project });
    add(group);
    refresh();
    return group;
  };
  const update = async (group, fields) => {
    const saved = await updateAnnotationGroup(group.id, fields, project);
    refresh();
    return saved;
  };
  return {
    groups: query.data?.groups ?? [],
    can_create: query.data?.can_create,
    own_set_name: query.data?.own_set_name,
    isPending: query.isPending && !!project,
    error: query.error,
    create,
    update,
    add,
  };
};


// What people did in the viewer, the last one last: [{input_id, undo()}]
export const useUndos = () => {
  const done = useRef([]);
  const remember = entry => {
    done.current.push(entry);
    return entry;
  };
  const forget = entry => { done.current = done.current.filter(e => e !== entry); };
  // once each: the toast's Undo and Ctrl+Z don't undo it twice
  const undone = useRef(new WeakSet());
  const undo = entry => {
    if (!entry || undone.current.has(entry)) return Promise.resolve(null);
    undone.current.add(entry);
    forget(entry);
    return entry.undo();
  };
  // Ctrl+Z: what was done on the image shown, not on another that people don't see
  const undoLast = input_id => undo(done.current.findLast(e => e.input_id === undefined || String(e.input_id) === String(input_id)));
  return { remember, forget, undo, undoLast };
};


// `onSaved(temporary_id, saved, made)`: an annotation drawn was saved, with its id. `made`: the set the server made for it, if any.
// `user`: who draws, shown until it's saved. `own_set_name`: the set it makes.
// `set_of(annotation)`: its set, to say whose it is.
export const useInputAnnotations = (project, input_id, { user, own_set_name, onSaved, set_of } = {}) => {
  const queryClient = useQueryClient();
  const undos = useUndos();
  const said_undo = (message, entry, icon = 'edit') => toaster.show({
    message, intent: Intent.NONE, icon, timeout: 10000, action: { text: 'Undo', icon: 'undo', onClick: () => undos.undo(entry) },
  }, undo_toast);
  const query = useQuery(inputAnnotationsQuery(input_id, project));
  const key = inputAnnotationsKey(input_id, project);
  // for each annotation: the changes sent or waiting (their promise chain), and those not saved yet
  const chains = useRef(new Map());
  const unsaved = useRef(new Map());
  // temporary id => the promise of the annotation saved, and once it is, its id
  const creating = useRef(new Map());
  const aliases = useRef(new Map());
  const keyOf = id => aliases.current.get(id) ?? id;

  const data = () => queryClient.getQueryData(key);
  const setAnnotations = change => queryClient.setQueryData(key, current => current ? { ...current, annotations: change(current.annotations) } : current);
  const find = id => data()?.annotations.find(a => a.id === id);
  // the server's annotation, with the changes still on their way on top: they show until they're saved
  // the versions the server saved last: what the next change starts from; and what it saved (labels, description and color are sent
  // together: a change of one sends the other as saved)
  const versions = useRef(new Map());
  const saved_states = useRef(new Map());
  // deleted (or being deleted): show() leaves them out, unless `revive` (restored, or the delete failed)
  const deleted = useRef(new Set());
  const show = (id, saved, { revive = false } = {}) => {
    if (saved?.version !== undefined) {
      versions.current.set(id, saved.version);
      saved_states.current.set(id, saved);
    }
    if (revive) deleted.current.delete(id);
    if (deleted.current.has(id)) return;
    const pending = unsaved.current.get(id) ?? [];
    const merged = pending.reduce((a, changes) => ({ ...a, ...changes }), saved);
    setAnnotations(list => list.some(a => a.id === id) ? list.map(a => a.id === id ? merged : a) : [...list, merged]);
  };
  // the counts of the Inputs page's thumbnails
  const recount = () => {
    // like the server: those of the set filtered by, else of the sets that aren't archived
    const { annotations = [], groups = [] } = data() ?? {};
    const archived = new Set(groups.filter(group => group.archived).map(group => group.id));
    for (const [queryKey, pages] of queryClient.getQueriesData({ queryKey: ['inputs'] })) {
      if (!pages?.pages) continue;
      const only = queryKey[2]?.fact_set;
      const count = annotations.filter(a => only ? only === a.set_public_id || only === String(a.group) : !archived.has(a.group)).length;
      queryClient.setQueryData(queryKey, {
        ...pages, pages: pages.pages.map(page => page?.inputs ? { ...page, inputs: page.inputs.map(i => String(i.id) === String(input_id) ? { ...i, facts: count } : i) } : page),
      });
    }
    queryClient.invalidateQueries({ queryKey: ['fact-sets'] });
    // the run viewers' QA-Board annotations (regionProviders.js)
    queryClient.invalidateQueries({ queryKey: ['image-regions', 'annotations-qaboard'] });
    queryClient.invalidateQueries({ queryKey: ['annotated-inputs'] });
    // collections with regions of these annotations say that they changed
    queryClient.invalidateQueries({ queryKey: ['collection-changed-regions'] });
  };
  // the server's versions come with the annotations again
  const reload = () => {
    versions.current.clear();
    saved_states.current.clear();
    return queryClient.invalidateQueries({ queryKey: key });
  };
  // the id the server gave: waits for the annotation drawn to be saved
  const savedId = async id => creating.current.has(id) ? (await creating.current.get(id)).id : id;
  // one change after the other, for each annotation
  const enqueue = (id, task) => {
    const previous = chains.current.get(id) ?? Promise.resolve();
    const next = previous.catch(() => {}).then(task);
    chains.current.set(id, next);
    return next;
  };

  // A box drawn: {group, x, y, w, h, image_width, image_height, labels?, description?, color?}. Resolves the saved annotation.
  const create = fields => {
    const id = temporary_id();
    const drawn = undos.remember({ input_id, undo: () => remove(id, { undoes: true }) });
    const now = new Date().toISOString();
    setAnnotations(list => [...list, {
      id, input: input_id, labels: [], description: '', color: null, method: 'manual', created_by: user, created_at: now, updated_by: user,
      updated_at: now, version: 0, can_edit: true, saving: true, ...fields,
    }]);
    const saving = createAnnotation(input_id, fields, project).then(saved => {
      // what users changed meanwhile goes on top, then to the server, after the changes waiting
      aliases.current.set(id, saved.id);
      if (unsaved.current.has(id)) unsaved.current.set(saved.id, unsaved.current.get(id));
      // deleted before it was saved: the delete waits for it (its chain), and it stays hidden meanwhile
      if (deleted.current.has(id)) deleted.current.add(saved.id);
      unsaved.current.delete(id);
      chains.current.set(saved.id, chains.current.get(id));
      setAnnotations(list => list.filter(a => a.id !== id));
      // the server made the user's own set: the boxes being saved after this one go there too
      const listed = queryClient.getQueryData(annotationGroupsQuery(project).queryKey)?.groups.some(g => g.id === saved.group);
      const made = fields.group === OWN_GROUP && !listed ? { ...own_group(own_set_name, user), id: saved.group, public_id: saved.set_public_id } : null;
      if (made) {
        add_group(queryClient, project, made);
        setAnnotations(list => list.map(a => a.group === OWN_GROUP ? { ...a, group: saved.group } : a));
      }
      show(saved.id, saved);
      onSaved?.(id, saved, made);
      track('annotation_create', { method: fields.method ?? 'manual', labels: fields.labels?.length ?? 0 }, { project_id: project });
      recount();
      return saved;
    }, error => {
      undos.forget(drawn);
      setAnnotations(list => list.filter(a => a.id !== id));
      unsaved.current.delete(id);
      toaster.show({ message: `Could not save the box: ${errorMessage(error)}`, intent: Intent.DANGER, icon: 'error', timeout: 8000 });
      throw error;
    });
    // the toast says it: callers who don't wait for it don't get an unhandled rejection
    saving.catch(() => {});
    creating.current.set(id, saving);
    chains.current.set(id, saving);
    return { id, saving };
  };

  // changes: some of {x, y, w, h, labels, description, color}. Shown at once, sent after the changes before them.
  // `undoes`: they put back what was there
  const update = (given_id, changes, { undoes = false } = {}) => {
    const id = keyOf(given_id);
    const before = find(id);
    const changed = !!before && Object.keys(changes).some(key => !same(before[key], changes[key]));
    const previous = Object.fromEntries(Object.keys(changes).map(key => [key, before?.[key]]));
    const entry = changed && !undoes ? undos.remember({ input_id, undo: () => update(id, previous, { undoes: true }) }) : null;
    unsaved.current.set(id, [...(unsaved.current.get(id) ?? []), changes]);
    setAnnotations(list => list.map(a => a.id === id ? { ...a, ...changes } : a));
    const done = () => {
      const k = keyOf(id);
      const left = (unsaved.current.get(k) ?? []).filter(c => c !== changes);
      if (left.length) unsaved.current.set(k, left);
      else unsaved.current.delete(k);
    };
    return enqueue(id, async () => {
      // dropped: a conflict before it
      if (!(unsaved.current.get(keyOf(id)) ?? []).includes(changes)) return null;
      let real;
      try {
        real = await savedId(id);
      } catch {
        // the annotation couldn't be saved: there's nothing to change
        done();
        return null;
      }
      // the version the server has: the last change saved it
      const version = versions.current.get(real) ?? find(real)?.version;
      try {
        const saved = await updateAnnotation(real, version, changes, project, saved_states.current.get(real) ?? find(real));
        done();
        show(real, saved);
        queryClient.invalidateQueries({ queryKey: ['image-regions', 'annotations-qaboard'] });
        queryClient.invalidateQueries({ queryKey: ['collection-changed-regions'] });
        // moved, resized, relabeled: said, as it's easy to do by mistake
        const words = entry && change_done(before, { ...before, ...changes }, set_of?.(before));
        if (words) said_undo(words, entry);
        if (undoes) toaster.show({ message: 'Undone', intent: Intent.NONE, icon: 'undo', timeout: 2000 }, undo_toast);
        return saved;
      } catch (error) {
        undos.forget(entry);
        const current = stale_annotation(error);
        if (current !== undefined) {
          // theirs wins: ours, and what was waiting behind it, were made on what they changed
          unsaved.current.delete(real);
          unsaved.current.delete(id);
          if (current) show(real, current);
          else reload();
          const by = person(current?.updated_by);
          toaster.show({
            message: `${by ? `${by} changed` : 'Someone changed'} this box meanwhile: it's reloaded, ${describe_changes(changes)} wasn't saved. Make your change again on theirs.`,
            intent: Intent.WARNING, icon: 'refresh', timeout: 10000,
          });
          return null;
        }
        done();
        reload();
        toaster.show({ message: `Could not save ${describe_changes(changes)}: ${errorMessage(error)}`, intent: Intent.DANGER, icon: 'error', timeout: 8000 });
        return null;
      }
    });
  };

  const restore = async annotation => {
    try {
      const restored = await restoreAnnotation(annotation.id, project);
      show(annotation.id, restored?.id !== undefined ? restored : annotation, { revive: true });
      recount();
      toaster.show({ message: 'Restored the annotation', intent: Intent.SUCCESS, icon: 'undo', timeout: 3000 }, undo_toast);
      return restored;
    } catch (error) {
      toaster.show({ message: `Could not restore the annotation: ${errorMessage(error)}`, intent: Intent.DANGER, icon: 'error', timeout: 8000 });
      return null;
    }
  };

  // Hidden at once. The toast offers to undo it. `undoes`: a drawing that Ctrl+Z undoes: the next Ctrl+Z goes on with what
  // was done before it, it doesn't bring it back
  const remove = (given_id, { undoes = false } = {}) => {
    const id = keyOf(given_id);
    const before = find(id);
    if (!before) return Promise.resolve(null);
    const entry = { input_id, undo: () => enqueue(id, async () => restore({ ...before, id: await savedId(id) })) };
    if (!undoes) undos.remember(entry);
    deleted.current.add(id);
    setAnnotations(list => list.filter(a => a.id !== id));
    return enqueue(id, async () => {
      let real;
      try {
        real = await savedId(id);
      } catch {
        return null;
      }
      deleted.current.add(real);
      unsaved.current.delete(real);
      const version = versions.current.get(real) ?? before.version;
      try {
        await deleteAnnotation(real, version, project);
        recount();
        track('annotation_delete', {}, { project_id: project });
        const label = annotation_label(before);
        said_undo(`Deleted the annotation${label ? ` ${label}` : ''}`, entry, 'trash');
        return real;
      } catch (error) {
        undos.forget(entry);
        const current = stale_annotation(error);
        if (current !== undefined) {
          deleted.current.delete(id);
          if (current) show(real, current, { revive: true });
          else reload();
          toaster.show({ message: 'Someone changed this box meanwhile: it\'s reloaded, and wasn\'t deleted. Delete it again if you still want to.', intent: Intent.WARNING, icon: 'refresh', timeout: 10000 });
          return null;
        }
        deleted.current.delete(id);
        show(real, { ...before, id: real }, { revive: true });
        toaster.show({ message: `Could not delete the annotation: ${errorMessage(error)}`, intent: Intent.DANGER, icon: 'error', timeout: 8000 });
        return null;
      }
    });
  };

  return {
    annotations: query.data?.annotations ?? [],
    groups: query.data?.groups ?? [],
    // the input's size, when the server knows it
    image_size: query.data?.image_width && query.data?.image_height ? { width: query.data.image_width, height: query.data.image_height } : null,
    isPending: query.isPending && input_id !== undefined && input_id !== null,
    error: query.error,
    refetch: query.refetch,
    create,
    update,
    remove,
    undos,
    undoLast: () => undos.undoLast(input_id),
  };
};
