// What people did to annotations and the server hasn't said yet, laid over what it said last.
//
// TanStack Query's cache only has the server's answers. What's pending is here, by project, for all its inputs: it outlives the viewer
// (closed, then opened again), and an answer that left the server before a change can't undo it on the screen, nor bring back what
// was deleted. `annotations_with` puts both together; everything that shows annotations people edit reads it (useAnnotations.js).
//
// - A region made has a temporary id until the server gives one. `keyOf` knows both, for good: a viewer, an undo, a queue may still
//   have the first.
// - Changes to an annotation go to the server one after the other (`queue`), each from the version the server has: a quick move, then a
//   label, then an undo don't conflict with each other. What the server can't be told is sent again (keepTrying.js).
// - The functions here resolve what the server saved, or throw once what's shown is right again. Who calls them says it to people.
import { createStore } from "zustand";

import { keep_trying } from "./keepTrying";
import {
  annotationGroupsQuery, answer_asked, asked_now, createAnnotation, deleteAnnotation, fetchInputAnnotations, from_annotation, inputAnnotationsKey, inputAnnotationsQuery,
  own_group, OWN_GROUP, REGION_FIELDS, restoreAnnotation, stale_annotation, temporary_id, updateAnnotation,
} from "./annotations";

export const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
const no_region = Object.fromEntries(REGION_FIELDS.map(key => [key, null]));
const without = (object, key) => Object.fromEntries(Object.entries(object).filter(([k]) => k !== String(key)));

export const add_group = (queryClient, project, group) => queryClient.setQueryData(annotationGroupsQuery(project).queryKey, current =>
  current && !current.groups.some(g => g.id === group.id) ? { ...current, groups: [...current.groups, group] } : current);

// Whether `a`, that the server has, is `fields` that `user` just made: `before`, the ids known then
const is_the_one = (a, { fields, user, before }) => (user?.id === undefined || a.created_by?.id === user.id) && (fields.group === OWN_GROUP || a.group === fields.group)
  && !before.has(a.id) && REGION_FIELDS.every(key => (a[key] ?? null) === (fields[key] ?? null)) && same(a.labels, fields.labels ?? []);

const nothing = {
  // {temporary id: the server's}
  ids: {},
  // {id: {input, annotation, made?, restoring?}}: made (`made`: see is_the_one), or brought back, and not saved yet
  added: {},
  // {id: [changes]}: not saved yet, the oldest first
  changes: {},
  // {id: {input, annotation, at}}: what the server answered to our changes. `at`: when (asked_now)
  saved: {},
  // {id: {at}}: deleted; `at` is null until the server did it
  deleted: {},
  // how many are on their way
  saving: 0,
};

// `data`: the server's answer for the input (inputAnnotationsQuery), undefined until it comes. `pending`: the store's state. `asked`: when
// that answer was asked (answer_asked)
export const annotations_with = (data, pending, input_id, asked) => {
  const here = entry => String(entry.input) === String(input_id);
  // asked before we knew, that answer doesn't count. A list asked later says if someone brought it back, or deleted it
  const since = at => at === null || !data || at > asked;
  const added = Object.entries(pending.added).filter(([, entry]) => here(entry));
  // the server has it, and we don't have its answer yet: once is enough
  const making = added.map(([, entry]) => entry.made).filter(made => made?.before);
  const listed = (data?.annotations ?? []).filter(a => !making.some(made => is_the_one(a, made))).map(a => {
    const saved = pending.saved[a.id]?.annotation;
    return saved && saved.version > a.version ? saved : a;
  });
  const known = new Set(listed.map(a => String(a.id)));
  const more = [
    ...Object.entries(pending.saved).filter(([id, entry]) => here(entry) && !known.has(id) && !pending.added[id] && since(entry.at)),
    ...added.filter(([id]) => !known.has(id)),
  ].map(([, entry]) => entry.annotation);
  if (more.length === 0 && Object.keys(pending.deleted).length === 0 && Object.keys(pending.changes).length === 0) return listed;
  return [...listed, ...more]
    .filter(a => !pending.deleted[a.id] || !since(pending.deleted[a.id].at))
    .map(a => pending.changes[a.id] ? Object.assign({}, a, ...pending.changes[a.id]) : a);
};

const all = new WeakMap();
export const pending_annotations = (queryClient, project) => {
  const projects = all.get(queryClient) ?? all.set(queryClient, new Map()).get(queryClient);
  if (!projects.has(project)) projects.set(project, make_pending(queryClient, project));
  return projects.get(project);
};

const make_pending = (queryClient, project) => {
  const store = createStore(() => nothing);
  const get = store.getState;
  const set = change => store.setState(change);
  const keyOf = id => get().ids[id] ?? id;
  const answer = input_id => queryClient.getQueryData(inputAnnotationsKey(input_id, project));
  const annotations = input_id => annotations_with(answer(input_id), get(), input_id, answer_asked(input_id, project));
  const find = (input_id, id) => annotations(input_id).find(a => a.id === keyOf(id));
  // as the server has it: without what's pending
  const latest = (input_id, id) => {
    const listed = answer(input_id)?.annotations.find(a => a.id === id), saved = get().saved[id]?.annotation;
    return saved && !(listed?.version > saved.version) ? saved : listed;
  };
  const in_cache = (input_id, change) => queryClient.setQueryData(inputAnnotationsKey(input_id, project), data => data ? { ...data, annotations: change(data.annotations) } : data);
  // what the server answered. The cache has it too, for who reads it alone (the runs' viewers)
  const keep = (input_id, annotation) => {
    in_cache(input_id, list => list.some(a => a.id === annotation.id) ? list.map(a => a.id === annotation.id ? annotation : a) : [...list, annotation]);
    set(state => ({ saved: { ...state.saved, [annotation.id]: { input: input_id, annotation, at: asked_now() } } }));
  };
  // One they have at hand (ticked) of an input we didn't ask about: shown as they have it until the server says
  const adopt = (input_id, annotation) => {
    if (!answer(input_id) && !find(input_id, annotation.id) && !get().deleted[keyOf(annotation.id)])
      set(state => ({ saved: { ...state.saved, [annotation.id]: { input: input_id, annotation, at: asked_now() } } }));
  };
  const reload = input_id => queryClient.invalidateQueries({ queryKey: inputAnnotationsKey(input_id, project) });

  // closing the page would lose what isn't sent, or answered: browsers ask
  const count = change => {
    set(state => ({ saving: state.saving + change }));
    if (get().saving > 0) window.addEventListener('beforeunload', ask_before_leaving);
    else window.removeEventListener('beforeunload', ask_before_leaving);
  };
  const ask_before_leaving = event => event.preventDefault();

  // One after the other, for each annotation
  const queues = new Map();
  const queue = (id, task) => {
    const key = keyOf(id);
    count(1);
    const next = (queues.get(key) ?? Promise.resolve()).catch(() => {}).then(task).finally(() => count(-1));
    queues.set(key, next);
    return next;
  };
  // A few requests at a time: hundreds of regions change together. Not while one waits for another try
  let sending = 0;
  const turns = [];
  const send = task => keep_trying(async again => {
    if (sending >= 6) await new Promise(resolve => turns.push(resolve));
    else sending++;
    try {
      return await task(again);
    } finally {
      if (turns.length > 0) turns.shift()();
      else sending--;
    }
  });
  // regions being made: temporary id => the promise of the saved one
  const making = new Map();
  const id_saved = async id => making.has(id) ? (await making.get(id)).id : keyOf(id);

  // ids that the regions made here got
  const claimed = new Set();
  // The one that a try made although we didn't get its answer
  const made_already = async (input_id, made) => {
    const found = (await fetchInputAnnotations(input_id, project)).annotations.find(a => !claimed.has(a.id) && is_the_one(a, made)) ?? null;
    if (found) claimed.add(found.id);
    return found;
  };

  // `fields`: {group, x, y, w, h, image_width, image_height, start, end, labels?, description?, color?}, without what it doesn't have.
  // `user`: who makes it. {id, saving}: its temporary id, and the promise of {saved, made?}, `made` being the set the server made for it
  const make = (input_id, fields, { user, own_set_name } = {}) => {
    const id = temporary_id();
    const now = new Date().toISOString();
    const ids_of = data => data ? new Set(data.annotations.map(a => a.id)) : null;
    const making_it = { fields, user, before: ids_of(answer(input_id)) };
    set(state => ({ added: { ...state.added, [id]: { input: input_id, made: making_it, annotation: {
      id, input: input_id, ...no_region, labels: [], description: '', color: null, method: 'manual', created_by: user, created_at: now, updated_by: user,
      updated_at: now, version: 0, can_edit: true, saving: true, ...fields,
    } } } }));
    const saving = queue(id, async () => {
      try {
        const saved = await send(async again => {
          making_it.before ??= ids_of(await queryClient.ensureQueryData(inputAnnotationsQuery(input_id, project)));
          return (again && await made_already(input_id, making_it)) || createAnnotation(input_id, fields, project);
        });
        claimed.add(saved.id);
        // the server made the user's own set: what's being made after this goes there too
        const groups = queryClient.getQueryData(annotationGroupsQuery(project).queryKey)?.groups;
        const made = fields.group === OWN_GROUP && !groups?.some(g => g.id === saved.group) ? { ...own_group(own_set_name, user), id: saved.group, public_id: saved.set_public_id } : null;
        if (made) add_group(queryClient, project, made);
        // what people did to it meanwhile is waiting in the queue of its temporary id
        queues.set(saved.id, queues.get(id));
        in_cache(input_id, list => list.some(a => a.id === saved.id) ? list : [...list, saved]);
        set(state => {
          const { [id]: added, ...others } = state.added;
          const moved = object => object[id] ? { ...without(object, id), [saved.id]: object[id] } : object;
          return {
            ids: { ...state.ids, [id]: saved.id },
            added: {
              ...(fields.group === OWN_GROUP ? Object.fromEntries(Object.entries(others).map(([key, entry]) => [key, entry.annotation.group === OWN_GROUP ? { ...entry, annotation: { ...entry.annotation, group: saved.group } } : entry])) : others),
              // undone, then done again meanwhile: it shows until that's saved
              ...(added?.restoring ? { [saved.id]: { ...added, annotation: { ...added.annotation, id: saved.id, group: saved.group } } } : {}),
            },
            changes: moved(state.changes),
            deleted: moved(state.deleted),
            saved: { ...state.saved, [saved.id]: { input: input_id, annotation: saved, at: asked_now() } },
          };
        });
        return { saved, made };
      } catch (error) {
        set(state => ({ added: without(state.added, id), changes: without(state.changes, id), deleted: without(state.deleted, id) }));
        throw error;
      }
    });
    making.set(id, saving.then(({ saved }) => saved));
    // who doesn't wait for it doesn't get an unhandled rejection
    making.get(id).catch(() => {});
    saving.catch(() => {});
    return { id, saving };
  };

  // `changes`: some of {x, y, w, h, start, end, labels, description, color}. Shown at once. Resolves what's saved, or null when there was
  // nothing to save: it couldn't be made, or a conflict before it dropped this one too.
  const change = (input_id, given_id, changes) => {
    const id = keyOf(given_id);
    set(state => ({ changes: { ...state.changes, [id]: [...(state.changes[id] ?? []), changes] } }));
    const waiting = () => (get().changes[keyOf(id)] ?? []).includes(changes);
    const done = () => set(state => {
      const left = (state.changes[keyOf(id)] ?? []).filter(c => c !== changes);
      return { changes: left.length ? { ...state.changes, [keyOf(id)]: left } : without(state.changes, keyOf(id)) };
    });
    return queue(id, async () => {
      if (!waiting()) return null;
      const real = await id_saved(id).catch(() => null);
      if (real === null) return null;
      const base = latest(input_id, real) ?? find(input_id, real);
      try {
        const saved = await send(() => updateAnnotation(real, base?.version, changes, project)).catch(error => {
          // it's what we wanted already: our own change, whose answer got lost
          const current = stale_annotation(error);
          if (current && Object.keys(changes).every(key => same(current[key], changes[key]))) return current;
          throw error;
        });
        keep(input_id, saved);
        done();
        return saved;
      } catch (error) {
        const current = stale_annotation(error);
        if (current) keep(input_id, current);
        else reload(input_id);
        // theirs wins: ours, and what was waiting behind it, were made on what they changed
        if (current !== undefined) {
          const waiting_erase = get().deleted[real];
          if (waiting_erase?.at === null) dropped.add(waiting_erase);
          set(state => ({ changes: without(state.changes, real), ...(waiting_erase?.at === null ? { deleted: without(state.deleted, real) } : {}) }));
        } else done();
        throw error;
      }
    });
  };

  // the deletes that a conflict before them stopped, and when others were done
  const dropped = new Set();
  const erased = new Map();
  // Hidden at once. Resolves its id, null when it couldn't be made, or someone else changed it before
  const erase = (input_id, given_id) => {
    const id = keyOf(given_id);
    const version = find(input_id, id)?.version;
    // brought back meanwhile, it isn't ours to hide
    const mine = { at: null };
    set(state => ({ deleted: { ...state.deleted, [id]: mine } }));
    const settle = at => set(state => state.deleted[keyOf(id)] !== mine ? {} : { deleted: at === undefined ? without(state.deleted, keyOf(id)) : { ...state.deleted, [keyOf(id)]: { at } } });
    return queue(id, async () => {
      const real = await id_saved(id).catch(() => null);
      if (real === null || dropped.delete(mine)) return null;
      try {
        await send(() => deleteAnnotation(real, latest(input_id, real)?.version ?? version, project)).catch(already('already_deleted'));
      } catch (error) {
        const current = stale_annotation(error);
        if (current) keep(input_id, current);
        else reload(input_id);
        settle(undefined);
        throw error;
      }
      const at = asked_now();
      erased.set(real, at);
      settle(at);
      set(state => ({ saved: without(state.saved, real) }));
      in_cache(input_id, list => list.filter(a => a.id !== real));
      return real;
    });
  };

  // Shows at once, as it was (`annotation`)
  const bring_back = (input_id, annotation) => {
    const id = keyOf(annotation.id);
    const token = {};
    const mine = { input: input_id, annotation: { ...annotation, id }, restoring: token };
    set(state => ({ deleted: without(state.deleted, id), added: { ...state.added, [id]: mine } }));
    const settle = more => set(state => {
      const entry = state.added[keyOf(id)];
      return { ...(entry?.restoring === token ? { added: without(state.added, keyOf(id)) } : {}), ...more?.(state) };
    });
    return queue(id, async () => {
      const real = await id_saved(id).catch(() => null);
      if (real === null) return settle() ?? null;
      try {
        const restored = await send(() => restoreAnnotation(real, project)).catch(already('not_deleted'));
        if (restored) keep(input_id, restored);
        // it's there, but we don't know its version
        else await queryClient.refetchQueries({ queryKey: inputAnnotationsKey(input_id, project) });
        erased.delete(real);
        settle();
        return restored ?? { ...annotation, id: real };
      } catch (error) {
        // (it's still there when it couldn't be deleted either)
        settle(state => erased.has(real) ? { deleted: { ...state.deleted, [real]: { at: erased.get(real) } } } : {});
        throw error;
      }
    });
  };

  return { store, keyOf, find, annotations, is_deleted: id => !!get().deleted[keyOf(id)], adopt, make, change, erase, bring_back };
};

// A 409 that says it's done: by a try whose answer got lost, or by someone else
const already = reason => error => {
  const data = error?.response?.data;
  if (data?.reason !== reason) throw error;
  return data.annotation ? from_annotation(data.annotation) : null;
};
