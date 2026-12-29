// An input's annotations, with optimistic changes (TanStack Query's cache is the state):
// - drawing shows the rectangle at once, with a temporary id until the server answers (onSaved(temporary, saved))
// - changes show at once, and go to the server one after the other for each annotation, each with the version the
//   previous one saved: a quick move then a label don't conflict with each other
// - 409 stale_version: someone changed it meanwhile. We show theirs, drop ours, and say what wasn't saved
// - the server doesn't answer: what people did stays, and is sent until it's saved (keepTrying.js)
// - deleting hides it at once. A change saved after the delete (sent before it) doesn't show it again: deleted
//   annotations stay hidden until they're restored, or the delete fails
// - what people did is undone with Undo, or Ctrl+Z from the last one: a region drawn is deleted, a deleted one restored, a change put
//   back; and done again with Ctrl+Shift+Z. It's another change for the server: the history has both
// - what was done is said quietly, in the viewer (`said`: a line with Undo): hundreds of regions make hundreds of messages. Toasts
//   are for errors, conflicts, and what people change in someone else's set or on several images
import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { track } from "../telemetry/analytics";
import { keep_trying } from "./keepTrying";
import { plural_number } from "../utils/plural";
import {
  annotationGroupsQuery, inputAnnotationsQuery, inputAnnotationsKey, createAnnotation, updateAnnotation, deleteAnnotation,
  restoreAnnotation, createAnnotationGroup, OWN_GROUP, own_group, updateAnnotationGroup, stale_annotation, temporary_id, person, annotation_label, change_done, whose_set, REGION_FIELDS,
} from "./annotations";


// What a change was, for messages: "the new position", "the labels"
const describe_changes = changes => {
  const parts = [];
  if (REGION_FIELDS.some(key => key in changes)) parts.push('the new position');
  if ('labels' in changes) parts.push('the labels');
  if ('description' in changes) parts.push('the description');
  if ('color' in changes) parts.push('the color');
  return parts.join(' and ') || 'your change';
};

// A 409 that says it's done: by a try whose answer got lost, or by someone else
const already = reason => error => {
  if (error?.response?.data?.reason === reason) return undefined;
  throw error;
};

// One at a time: the last thing people did
const undo_toast = 'annotation-undo';
const no_region = Object.fromEntries(REGION_FIELDS.map(key => [key, null]));
const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

// The Inputs page's filters by set and label, and its tiles' counts: asked again once people are back on it (InputsPage.jsx), not
// for every box they draw
const refresh_inputs = (queryClient, { counts = false } = {}) => queryClient.invalidateQueries({
  predicate: ({ queryKey }) => queryKey[0] === 'inputs' && (counts || queryKey[2] === 'facets'), refetchType: 'none',
});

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
    refresh_inputs(queryClient);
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


// What people did in the viewer, the last one last: {input_id, undo(), redo()}. Each is done or undone, once at a time: the message's
// Undo and Ctrl+Z don't undo it twice. Doing something new forgets what was undone, on the same input.
export const useUndos = () => {
  const done = useRef([]);
  const undone = useRef([]);
  // whose inputs have something to undo, to do again: for the buttons
  const [left, setLeft] = useState({ done: [], undone: [] });
  const changed = () => setLeft({ done: done.current.map(e => e.input_id), undone: undone.current.map(e => e.input_id) });
  const here = (entry, input_id) => entry.input_id === undefined || String(entry.input_id) === String(input_id);
  const without = (list, entry) => list.filter(e => e !== entry);
  const remember = entry => {
    done.current.push(entry);
    undone.current = undone.current.filter(e => !here(e, entry.input_id));
    changed();
    return entry;
  };
  const forget = entry => {
    done.current = without(done.current, entry);
    undone.current = without(undone.current, entry);
    changed();
  };
  const undo = entry => {
    if (!entry || !done.current.includes(entry)) return Promise.resolve(null);
    done.current = without(done.current, entry);
    if (entry.redo) undone.current.push(entry);
    changed();
    return entry.undo();
  };
  const redo = entry => {
    if (!entry || !undone.current.includes(entry)) return Promise.resolve(null);
    undone.current = without(undone.current, entry);
    done.current.push(entry);
    changed();
    return entry.redo();
  };
  // Several made together (`make()`, that remembers each), undone together
  const together = (input_id, make) => {
    const before = done.current;
    done.current = [];
    make();
    const made = done.current;
    done.current = before;
    if (made.length === 0) return null;
    return remember({
      input_id,
      undo: () => Promise.all(made.toReversed().map(entry => entry.undo())),
      redo: () => Promise.all(made.map(entry => entry.redo())),
    });
  };
  // Ctrl+Z: what was done on the image shown, not on another that people don't see
  const last = input_id => done.current.findLast(e => here(e, input_id));
  const last_undone = input_id => undone.current.findLast(e => here(e, input_id));
  const undoLast = input_id => undo(last(input_id));
  const redoLast = input_id => redo(last_undone(input_id));
  const some_left = (ids, input_id) => ids.some(id => here({ input_id: id }, input_id));
  const can_undo = input_id => some_left(left.done, input_id);
  const can_redo = input_id => some_left(left.undone, input_id);
  return { remember, forget, undo, redo, together, last, last_undone, undoLast, redoLast, can_undo, can_redo };
};


// `onSaved(temporary_id, saved, made)`: an annotation drawn was saved, with its id. `made`: the set the server made for it, if any.
// `user`: who draws, shown until it's saved. `own_set_name`: the set it makes.
// `set_of(annotation)`: its set, to say whose it is.
export const useInputAnnotations = (project, input_id, { user, own_set_name, onSaved, set_of } = {}) => {
  const queryClient = useQueryClient();
  const undos = useUndos();
  const undo_action = entry => ({ text: 'Undo', icon: 'undo', onClick: () => undos.undo(entry) });
  const said_undo = (message, entry, icon = 'edit') => {
    entry.words = message;
    return toaster.show({ message, intent: Intent.NONE, icon, timeout: 10000, action: undo_action(entry) }, undo_toast);
  };
  // The last thing done, in words: {input_id, message, undo()?}. For the image shown only
  const [said, setSaid] = useState(null);
  // `saved`: whether it's about a change, that the server has
  const say = (message, entry, { saved = !!entry } = {}) => {
    if (entry) entry.words = message;
    setSaid({ input_id, message, saved, undo: entry ? () => say_after(undos.undo(entry), 'Undone', entry) : null });
  };
  // "Undone: labeled car". Nothing when there was nothing to undo
  const say_after = async (promise, verb, entry) => {
    const answer = await promise;
    if (answer !== null && answer !== undefined) say(entry?.words ? `${verb}: ${entry.words[0].toLowerCase()}${entry.words.slice(1)}` : verb, undefined, { saved: true });
    return answer;
  };
  // changes on their way to the server
  const [saving_count, setSavingCount] = useState(0);
  const while_saving = promise => {
    setSavingCount(n => n + 1);
    const over = () => setSavingCount(n => n - 1);
    promise.then(over, over);
    return promise;
  };
  // what the server says by itself doesn't have what's still on its way
  const refetches = saving_count === 0;
  const query = useQuery({ ...inputAnnotationsQuery(input_id, project), refetchOnWindowFocus: refetches, refetchOnReconnect: refetches });
  const key = inputAnnotationsKey(input_id, project);
  // for each annotation: the changes sent or waiting (their promise chain), and those not saved yet
  const chains = useRef(new Map());
  const unsaved = useRef(new Map());
  // temporary id => the promise of the annotation saved, and once it is, its id
  const creating = useRef(new Map());
  const aliases = useRef(new Map());
  // what undoes the drawing of a region, by its ids
  const drawings = useRef(new Map());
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
    refresh_inputs(queryClient);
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
    const next = while_saving(previous.catch(() => {}).then(task));
    chains.current.set(id, next);
    return next;
  };

  // The one a try that failed made after all: the server got it, and we didn't get its answer
  const made_already = async fields => {
    const { annotations } = await inputAnnotationsQuery(input_id, project).queryFn({});
    return annotations.find(a => (user?.id === undefined || a.created_by?.id === user.id) && (fields.group === OWN_GROUP || a.group === fields.group) && !find(a.id) && !deleted.current.has(a.id)
      && REGION_FIELDS.every(key => (a[key] ?? null) === (fields[key] ?? null)) && same(a.labels, fields.labels ?? [])) ?? null;
  };

  // A region drawn: {group, x, y, w, h, image_width, image_height, start, end, labels?, description?, color?}, without what it doesn't
  // have. Resolves the saved annotation.
  // `quiet`: one of several, that are said together
  const create = (fields, { quiet = false } = {}) => {
    const id = temporary_id();
    const drawn = undos.remember({ input_id, undo: () => remove(id, { undoes: true }), redo: () => enqueue(id, async () => restore({ id: await savedId(id) })) });
    const now = new Date().toISOString();
    setAnnotations(list => [...list, {
      id, input: input_id, ...no_region, labels: [], description: '', color: null, method: 'manual', created_by: user, created_at: now, updated_by: user,
      updated_at: now, version: 0, can_edit: true, saving: true, ...fields,
    }]);
    const saving = while_saving(keep_trying(async again => (again && await made_already(fields)) || createAnnotation(input_id, fields, project))).then(saved => {
      // what users changed meanwhile goes on top, then to the server, after the changes waiting
      aliases.current.set(id, saved.id);
      drawings.current.set(saved.id, drawn);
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
      // who sees their set: the panel always says it, under "Draw into"
      if (!quiet) say(`Added ${annotation_label(fields) || 'a region'}${made ? ` to your own set, ${made.name}` : ''}`, drawn);
      track('annotation_create', { method: fields.method ?? 'manual', labels: fields.labels?.length ?? 0 }, { project_id: project });
      recount();
      return saved;
    }, error => {
      undos.forget(drawn);
      setAnnotations(list => list.filter(a => a.id !== id));
      unsaved.current.delete(id);
      toaster.show({ message: `Could not save the region: ${errorMessage(error)}`, intent: Intent.DANGER, icon: 'error', timeout: 8000 });
      throw error;
    });
    // the toast says it: callers who don't wait for it don't get an unhandled rejection
    saving.catch(() => {});
    creating.current.set(id, saving);
    chains.current.set(id, saving);
    drawings.current.set(id, drawn);
    return { id, saving };
  };

  // changes: some of {x, y, w, h, start, end, labels, description, color}. Shown at once, sent after the changes before them.
  // `undoes`: they put back what was there. `finishes`: the first label of a region just drawn is part of drawing it: one thing to undo
  const update = (given_id, changes, { undoes = false, finishes = false } = {}) => {
    const id = keyOf(given_id);
    const before = find(id);
    const changed = !!before && Object.keys(changes).some(key => !same(before[key], changes[key]));
    const previous = Object.fromEntries(Object.keys(changes).map(key => [key, before?.[key]]));
    const drawn = finishes ? drawings.current.get(id) : null;
    const entry = drawn && undos.last(input_id) === drawn ? drawn : changed && !undoes ? undos.remember({ input_id, undo: () => update(id, previous, { undoes: true }), redo: () => update(id, changes, { undoes: true }) }) : null;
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
        const base = saved_states.current.get(real) ?? find(real);
        const saved = await keep_trying(() => updateAnnotation(real, version, changes, project, base)).catch(error => {
          // it's what we wanted already: our own change, whose answer got lost
          const current = stale_annotation(error);
          if (current && Object.keys(changes).every(key => same(current[key], changes[key]))) return current;
          throw error;
        });
        done();
        show(real, saved);
        queryClient.invalidateQueries({ queryKey: ['image-regions', 'annotations-qaboard'] });
        queryClient.invalidateQueries({ queryKey: ['collection-changed-regions'] });
        if ('labels' in changes) refresh_inputs(queryClient);
        // moved, resized, relabeled: said, as it's easy to do by mistake. Louder in someone else's set
        const group = set_of?.(before);
        const words = entry && (entry === drawn ? `Added ${annotation_label({ ...before, ...changes }) || 'a region'}` : change_done(before, { ...before, ...changes }, group));
        if (words && group && !group.mine) said_undo(words, entry);
        else if (words) say(words, entry);
        return saved;
      } catch (error) {
        // the region is still drawn, without its label
        if (entry !== drawn) undos.forget(entry);
        const current = stale_annotation(error);
        if (current !== undefined) {
          // theirs wins: ours, and what was waiting behind it, were made on what they changed
          unsaved.current.delete(real);
          unsaved.current.delete(id);
          if (current) show(real, current);
          else reload();
          const by = person(current?.updated_by);
          toaster.show({
            message: `${by ? `${by} changed` : 'Someone changed'} this region meanwhile: it's reloaded, ${describe_changes(changes)} wasn't saved. Make your change again on theirs.`,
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
      const restored = await keep_trying(() => restoreAnnotation(annotation.id, project)).catch(already('not_deleted'));
      show(annotation.id, restored?.id !== undefined ? restored : annotation, { revive: true });
      recount();
      return restored ?? annotation;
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
    const entry = { input_id, undo: () => enqueue(id, async () => restore({ ...before, id: await savedId(id) })), redo: () => remove(id, { undoes: true }) };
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
        await keep_trying(() => deleteAnnotation(real, version, project)).catch(already('already_deleted'));
        recount();
        track('annotation_delete', {}, { project_id: project });
        const group = set_of?.(before);
        const words = `Deleted ${annotation_label(before) || 'the region'}`;
        if (undoes) return real;
        if (group && !group.mine) said_undo(`${words}, in ${whose_set(group)}`, entry, 'trash');
        else say(words, entry);
        return real;
      } catch (error) {
        undos.forget(entry);
        const current = stale_annotation(error);
        if (current !== undefined) {
          deleted.current.delete(id);
          if (current) show(real, current, { revive: true });
          else reload();
          toaster.show({ message: 'Someone changed this region meanwhile: it\'s reloaded, and wasn\'t deleted. Delete it again if you still want to.', intent: Intent.WARNING, icon: 'refresh', timeout: 10000 });
          return null;
        }
        deleted.current.delete(id);
        show(real, { ...before, id: real }, { revive: true });
        toaster.show({ message: `Could not delete the annotation: ${errorMessage(error)}`, intent: Intent.DANGER, icon: 'error', timeout: 8000 });
        return null;
      }
    });
  };

  // -- Several at once, on any image: those ticked (picked.js), [{input, annotation}]. One message, that undoes them all.

  // `task(pick)` for each, a few at a time, after the changes of the same box still on their way. What each answered, but the failures
  const for_each = async (picks, task) => {
    const waiting = [...picks], done = [];
    let failed = 0, error = null;
    await Promise.all(Array.from({ length: 6 }, async () => {
      for (let pick = waiting.shift(); pick; pick = waiting.shift()) {
        try {
          const saved = await enqueue(pick.annotation.id, () => task(pick));
          versions.current.set(saved.id, saved.version);
          saved_states.current.set(saved.id, saved);
          // its image may not be the one shown
          queryClient.setQueryData(inputAnnotationsKey(pick.input.id, project), current => current ? { ...current, annotations: saved.deleted_at
            ? current.annotations.filter(a => a.id !== saved.id)
            : current.annotations.some(a => a.id === saved.id) ? current.annotations.map(a => a.id === saved.id ? saved : a) : [...current.annotations, saved] } : current);
          done.push({ ...pick, saved });
        } catch (err) {
          failed++;
          error = err;
        }
      }
    }));
    queryClient.invalidateQueries({ queryKey: ['input-facts'] });
    recount();
    refresh_inputs(queryClient, { counts: true });
    return { done, failed, error };
  };
  const version_of = annotation => versions.current.get(annotation.id) ?? annotation.version;
  // `verb`: "Deleted". `undo(done)`: how to undo it, `redo(done)`: to do it again
  const together = async (picks, task, { verb, icon, undo, redo }) => {
    const { done, failed, error } = await for_each(picks, task);
    const why = stale_annotation(error) !== undefined ? 'someone changed them meanwhile' : errorMessage(error);
    if (done.length > 0) said_undo(`${verb} ${plural_number(done.length, 'region')}${failed ? `. Not the other ${failed}: ${why}` : ''}`, undos.remember({ undo: () => undo(done), redo: () => redo(done) }), icon);
    else if (failed) toaster.show({ message: `Could not do it for ${plural_number(failed, 'region')}: ${why}`, intent: Intent.DANGER, icon: 'error', timeout: 8000 });
    return done;
  };
  const again = async (done, task, message = 'Undone') => {
    const { failed, error } = await for_each(done, task);
    toaster.show(failed
      ? { message: `Could not do it for ${plural_number(failed, 'region')}: ${errorMessage(error)}`, intent: Intent.WARNING, icon: 'undo', timeout: 8000 }
      : { message, intent: Intent.NONE, icon: message === 'Undone' ? 'undo' : 'redo', timeout: 2000 }, undo_toast);
  };
  const set_labels = labels_of => ({ annotation }) => updateAnnotation(annotation.id, version_of(annotation), { labels: labels_of(annotation) }, project, saved_states.current.get(annotation.id) ?? annotation);
  // `labels_of(annotation)`: its new labels
  const relabelMany = (picks, labels_of) => together(picks.filter(({ annotation }) => !same(annotation.labels, labels_of(annotation))), set_labels(labels_of), {
    verb: 'Changed the labels of', icon: 'tag', undo: done => again(done, set_labels(annotation => annotation.labels)), redo: done => again(done, set_labels(labels_of), 'Done again'),
  });
  const delete_one = ({ annotation }) => deleteAnnotation(annotation.id, version_of(annotation), project);
  const restore_one = ({ annotation }) => restoreAnnotation(annotation.id, project);
  const removeMany = picks => together(picks, delete_one, {
    verb: 'Deleted', icon: 'trash', undo: done => again(done, restore_one), redo: done => again(done, delete_one, 'Done again'),
  });
  const copied = ({ input, saved }) => ({ input, annotation: saved });
  // Copies in the set `group`, that say what they are copies of. `copy_of(pick)`: the fields to create
  const copyMany = (picks, group, copy_of) => together(picks, pick => createAnnotation(pick.input.id, copy_of(pick), project), {
    verb: 'Copied', icon: 'duplicate', undo: done => again(done.map(copied), delete_one), redo: done => again(done.map(copied), restore_one, 'Done again'),
  });

  // Drawn together, e.g. pasted: one thing to undo, and to say (`words`). Their ids
  const createMany = (list, words) => {
    let ids = [];
    const entry = undos.together(input_id, () => { ids = list.map(fields => create(fields, { quiet: true }).id); });
    if (entry) say(words, entry);
    return ids;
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
    can_undo: undos.can_undo(input_id),
    can_redo: undos.can_redo(input_id),
    undoLast: () => {
      const entry = undos.last(input_id);
      return say_after(undos.undo(entry), 'Undone', entry);
    },
    redoLast: () => {
      const entry = undos.last_undone(input_id);
      return say_after(undos.redo(entry), 'Done again', entry);
    },
    createMany,
    say,
    // says what made a region, in other words than "Added"
    say_made: (id, words) => say(words, drawings.current.get(id)),
    // what was just done here, and whether it's saved
    said: said && String(said.input_id) === String(input_id) ? said : null,
    saving: saving_count > 0,
    relabelMany,
    removeMany,
    copyMany,
  };
};
