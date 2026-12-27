// Annotations of inputs: boxes on inputs, with labels and a note, in sets named like paths ("review/flare"), with their
// history. On the server they are facts about inputs in sets (docs/rfcs/input-facts.md): a box is a fact whose
// `region` is the box, whose `key` is its main label and whose `value` holds its other labels and a note. The API is
// backend/backend/api/input_facts.py, documented in backend/backend/openapi.yaml.
//
// In the web app, an annotation is the box as the image viewer and the panel use it: {id, group, input, x, y, w, h,
// image_width, image_height, labels, note, ...}; the conversion is here (from_fact, fact_changes). Sets are "groups"
// in the code, like the groups of regions of the image viewer's providers, and "sets" in what users read.
// Edits send the version they saw: 409 `stale_version` answers the current fact (`fact`).
import { queryOptions } from "@tanstack/react-query";

import { http } from "../api/http";
import { max_name_length } from "./api";


// -- Facts and annotations

// A box's labels: its key (the main one), then its value's
const labels_of_fact = fact => [fact?.key, ...(Array.isArray(fact?.value?.labels) ? fact.value.labels : [])].filter(Boolean);

// Regions are typed: this app draws boxes, and skips the types it doesn't know (a newer server's)
export const is_box = fact => !!fact?.region && (fact.region.type ?? 'bbox') === 'bbox';

// The server's fact => the app's annotation. Its set and input are named by `set_id` and `input_id` (with their public
// ids next to them; servers that hide integer ids send the public ones there, as the sets' `id`).
export const from_fact = fact => {
  if (!fact || typeof fact !== 'object') return fact;
  const region = fact.region ?? {};
  return {
    ...fact,
    group: fact.set_id ?? fact.group,
    input: fact.input_id ?? fact.input,
    x: region.x, y: region.y, w: region.w, h: region.h,
    image_width: region.image_width ?? null, image_height: region.image_height ?? null,
    labels: labels_of_fact(fact),
    note: typeof fact.value?.note === 'string' ? fact.value.note : '',
  };
};
// kept for the tests and callers that read annotations from older answers
export const normalize_annotation = from_fact;

// A set as the app uses it: `personal` while it isn't shared
export const from_set = set => set && typeof set === 'object' ? { ...set, personal: set.shared === false } : set;

// An annotation's labels and note => the fact's key and value: the first label is the key ('' without labels)
// `attributes`: what tools and scripts said about it, that the app doesn't edit: kept
export const key_value = ({ labels = [], note = '', attributes } = {}) => {
  const [key = '', ...rest] = clean_labels(labels);
  const text = String(note ?? '').trim();
  const value = { ...(rest.length ? { labels: rest } : {}), ...(text ? { note: text } : {}), ...(attributes ? { attributes } : {}) };
  return { key, value: Object.keys(value).length ? value : null };
};

// What PATCH /facts/<id> takes for changes of {x, y, w, h, labels, note}. `base`: the annotation they apply to, for the
// labels and note sent together (the server keeps what isn't sent of key and value, but value is one object)
export const fact_changes = (changes, base = {}) => {
  const body = {};
  const region = Object.fromEntries(['x', 'y', 'w', 'h'].filter(k => k in changes).map(k => [k, changes[k]]));
  if (Object.keys(region).length) body.region = region;
  if ('labels' in changes || 'note' in changes) {
    Object.assign(body, key_value({ labels: changes.labels ?? base.labels ?? [], note: 'note' in changes ? changes.note : base.note ?? '', attributes: base.value?.attributes }));
  }
  return body;
};


// -- Queries

// {groups: [Set], can_create, can_share}: the sets seen from the project (its own and its ancestors' shared sets, the
// user's personal ones)
export const annotationGroupsQuery = (project, { archived = false } = {}) => queryOptions({
  queryKey: ['fact-sets', project, { archived: !!archived }],
  queryFn: async ({ signal }) => {
    const data = (await http.get('/api/v1/fact-sets', { params: { project, archived: archived ? 1 : 0 }, signal })).data;
    return { ...data, groups: (data?.sets ?? []).map(from_set) };
  },
  enabled: !!project,
  staleTime: 60 * 1000,
});

// {annotations: [Annotation], groups: [Set], image_width, image_height}: an input's boxes, in the sets seen from the
// project, and the input's size when the server knows it (boxes are in its pixels)
export const inputAnnotationsKey = (input_id, project) => ['input-facts', String(input_id), project ?? null];
export const inputAnnotationsQuery = (input_id, project) => queryOptions({
  queryKey: inputAnnotationsKey(input_id, project),
  queryFn: async ({ signal }) => {
    const data = (await http.get(`/api/v1/inputs/${input_id}/facts`, { params: { project }, signal })).data;
    return {
      // boxes only: facts about the whole input (later) aren't drawn
      annotations: (data?.facts ?? []).filter(is_box).map(from_fact), groups: (data?.sets ?? []).map(from_set),
      image_width: data?.image_width ?? null, image_height: data?.image_height ?? null,
    };
  },
  enabled: input_id !== undefined && input_id !== null && !!project,
  staleTime: 30 * 1000,
});

// {changes: [{version, action, changed_by, changed_at, before, after}]}, the latest first, `before` and `after` as
// annotations ({x, y, w, h, labels, note}).
// `version`: the annotation's, so that the history follows its changes. `project`: where it's seen from (every request
// says it: a set of a parent project is written from a subproject, without reading the parent)
export const annotationHistoryQuery = (id, version, project) => queryOptions({
  queryKey: ['fact-history', id, version ?? null, project ?? null],
  queryFn: async ({ signal }) => ((await http.get(`/api/v1/facts/${id}/history`, { params: { project: project || undefined }, signal })).data?.changes ?? [])
    .map(change => ({ ...change, before: change.before ? from_fact(change.before) : null, after: change.after ? from_fact(change.after) : change.after })),
  // not for annotations being created
  enabled: is_saved_id(id),
  staleTime: 30 * 1000,
});

// [{label, count}]: the labels of a set, for the autocomplete
export const groupLabelsQuery = (group_id, q = '', project) => queryOptions({
  queryKey: ['fact-labels', group_id, q.trim(), project ?? null],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/fact-sets/${group_id}/labels`, { params: { q: q.trim() || undefined, project: project || undefined }, signal })).data?.labels ?? [],
  enabled: group_id !== undefined && group_id !== null,
  staleTime: 60 * 1000,
});


// -- Changes: they answer what the server saved. `project`: the project they're made from (see annotationHistoryQuery)

export const createAnnotation = async (input_id, { group, x, y, w, h, labels, note, method = 'manual', image_width, image_height }, project) =>
  from_fact((await http.post(`/api/v1/inputs/${input_id}/facts`, {
    set: group,
    region: { x, y, w, h, ...(image_width && image_height ? { image_width, image_height } : {}) },
    ...key_value({ labels, note }),
    method,
    project: project || undefined,
  })).data);
// changes: some of {x, y, w, h, labels, note}; `base`: the annotation they apply to (fact_changes)
export const updateAnnotation = async (id, version, changes, project, base) =>
  from_fact((await http.patch(`/api/v1/facts/${id}`, { ...fact_changes(changes, base), version, project: project || undefined })).data);
// in the query string: proxies may drop the body of DELETEs
export const deleteAnnotation = async (id, version, project) =>
  from_fact((await http.delete(`/api/v1/facts/${id}`, { params: { version, project: project || undefined } })).data);
export const restoreAnnotation = async (id, project) =>
  from_fact((await http.post(`/api/v1/facts/${id}/restore`, { project: project || undefined })).data);
// shared: with the project (developers write in it); else personal, the user's only
export const createAnnotationGroup = async ({ project, name, description, shared = false }) => from_set((await http.post('/api/v1/fact-sets', {
  project, name: normalize_group_name(name), description: description || undefined, shared: !!shared,
})).data);
// fields: some of {name, description, shared, archived}
export const updateAnnotationGroup = async (id, fields, project) => from_set((await http.patch(`/api/v1/fact-sets/${id}`, { ...fields, project: project || undefined })).data);

// 409 stale_version: someone changed the box meanwhile. The server answers the current one (`fact`):
// null when it didn't (we reload the input's boxes), undefined when it's another error
export const stale_annotation = error => {
  if (error?.response?.status !== 409) return undefined;
  const data = error.response.data ?? {};
  if (data.reason && data.reason !== 'stale_version') return undefined;
  const current = data.fact ?? data.current ?? null;
  return current ? from_fact(current) : null;
};


// -- Ids: annotations being created have a temporary id until the server answers

let next_temporary = 1;
export const temporary_id = () => `new-${next_temporary++}`;
// saved: an integer id, or a public id (servers that hide integer ids), not a temporary "new-N"
export const is_saved_id = id => typeof id === 'number' || (typeof id === 'string' && (/^\d+$/.test(id) || /^[a-z2-7]{16}$/.test(id)));


// -- Set names: like collections' (segments of [A-Za-z0-9._ -] joined by "/"), unique in the project, personal sets included

export const normalize_group_name = name => {
  const parts = String(name ?? '').split('/').map(part => part.trim().replace(/\s+/g, ' ')).filter(Boolean);
  return parts.join('/');
};
// Why a set can't have this name, else null
export const group_name_problem = name => {
  const normalized = normalize_group_name(name);
  if (!normalized) return 'Give the set a name.';
  if (normalized.length > max_name_length) return `Names have at most ${max_name_length} characters.`;
  const wrong = [...new Set(normalized.replace(/[A-Za-z0-9._ /-]/g, ''))];
  if (wrong.length > 0) return `Names can have letters, digits, spaces, “.”, “_” and “-”, and “/” for folders, not ${wrong.map(c => `“${c}”`).join(' ')}.`;
  return null;
};
// "review/flare" seen from a subproject of its project: "a/b:review/flare"
export const group_ref = group => group?.inherited ? `${group.project}:${group.name}` : group?.name ?? '';


// -- Sets in the viewer

// The sets users draw into: those they write in, not archived
export const drawable_groups = groups => (groups ?? []).filter(group => group.can_edit && !group.archived);

// The set to draw into: the one picked last for the project if users still write in it, else their personal ones first
export const default_draw_group = (groups, last) => {
  const drawable = drawable_groups(groups);
  return drawable.find(group => last !== null && last !== undefined && String(group.id) === String(last))
    ?? drawable.find(group => group.personal)
    ?? drawable[0]
    ?? null;
};

// The sets listed: those with annotations of the input first, then the others users can draw into, by name
export const listed_groups = (groups, annotations) => {
  const counts = {};
  for (const a of annotations ?? []) counts[a.group] = (counts[a.group] ?? 0) + 1;
  return (groups ?? [])
    .map(group => ({ ...group, shown_count: counts[group.id] ?? 0 }))
    .filter(group => group.shown_count > 0 || (group.can_edit && !group.archived))
    .sort((a, b) => (b.shown_count > 0) - (a.shown_count > 0) || a.name.localeCompare(b.name));
};

// QA-Board's sets show unless users hid them
export const is_group_visible = (group, choices) => choices?.[group.id] ?? true;


// -- Annotations as the image viewer's editable regions

// The input's size as the server recorded it (image_width, image_height: it decoded the input, or read its header), as
// shown (EXIF orientation applied), else null. Annotations are in these pixels, whatever the size of the image shown.
// Never the image shown's size: on a preview (a raw decoded by the server, 1024 px at most) that's another frame.
export const input_size = input => {
  const width = Number(input?.image_width), height = Number(input?.image_height);
  return width > 0 && height > 0 ? { width, height } : null;
};

// Whether a preview of `shown` size is the input of `size` scaled (the same aspect ratio, within a pixel of rounding)
export const same_aspect = (shown, size) => {
  if (!shown?.width || !shown?.height || !size?.width || !size?.height) return false;
  const scale = shown.width / size.width;
  return Math.abs(size.height * scale - shown.height) <= Math.max(1.5, scale);
};

// "night, street" or nothing
export const annotation_label = annotation => (annotation?.labels ?? []).join(', ');

// An annotation as the viewer draws it. `fallback_size`: its image's size when it doesn't say (the input's)
export const annotation_region = (annotation, { color, fallback_size, editable = true } = {}) => ({
  id: annotation.id,
  x: annotation.x,
  y: annotation.y,
  w: annotation.w,
  h: annotation.h,
  imageWidth: annotation.image_width ?? fallback_size?.width ?? undefined,
  imageHeight: annotation.image_height ?? fallback_size?.height ?? undefined,
  label: annotation_label(annotation),
  color,
  readOnly: !editable || annotation.can_edit === false,
});

// A rectangle drawn on the image shown ({x, y, w, h, imageWidth, imageHeight}) in the input's pixels, when the image
// shown isn't the input itself (e.g. the server's preview) and its size is known. Else as it is.
export const to_input_pixels = (rect, size) => {
  if (!size?.width || !rect.imageWidth || (rect.imageWidth === size.width && rect.imageHeight === size.height)) {
    return { x: rect.x, y: rect.y, w: rect.w, h: rect.h, image_width: rect.imageWidth ?? null, image_height: rect.imageHeight ?? null };
  }
  const sx = size.width / rect.imageWidth;
  const sy = size.height / rect.imageHeight;
  const x0 = Math.round(rect.x * sx), y0 = Math.round(rect.y * sy);
  const x1 = Math.min(size.width, Math.round((rect.x + rect.w) * sx)), y1 = Math.min(size.height, Math.round((rect.y + rect.h) * sy));
  return { x: x0, y: y0, w: Math.max(1, x1 - x0), h: Math.max(1, y1 - y0), image_width: size.width, image_height: size.height };
};

// Labels as users type them: trimmed, once each, in order
export const clean_labels = labels => [...new Set((labels ?? []).map(label => String(label).trim()).filter(Boolean))];


// -- How an annotation was made, and its history, in words

export const method_label = method => {
  if (!method || method === 'manual') return 'Drawn by hand';
  if (method === 'script') return 'From a script';
  if (method === 'import') return 'Imported';
  if (method.startsWith('model:')) return `Model ${method.slice('model:'.length)}`;
  return method;
};

export const person = user => user?.full_name || user?.user_name || (typeof user === 'string' ? user : null);

const rect_text = r => `${r.w}×${r.h} at (${r.x}, ${r.y})`;
// What a change did: ['Created 120×80 at (10, 20), labels night'] ['Moved to (12, 20)', 'Labels: +street −day']
export const describe_change = ({ action, before, after }) => {
  if (action === 'create') return [`Created ${after ? rect_text(after) : ''}${after?.labels?.length ? `, labels ${after.labels.join(', ')}` : ''}`.trim()];
  if (action === 'delete') return ['Deleted'];
  if (action === 'restore') return ['Restored'];
  if (!before || !after) return ['Changed'];
  const lines = [];
  const moved = before.x !== after.x || before.y !== after.y;
  const resized = before.w !== after.w || before.h !== after.h;
  if (resized) lines.push(`Resized to ${rect_text(after)}`);
  else if (moved) lines.push(`Moved to (${after.x}, ${after.y})`);
  const old_labels = new Set(before.labels ?? []);
  const new_labels = new Set(after.labels ?? []);
  const added = [...new_labels].filter(l => !old_labels.has(l));
  const removed = [...old_labels].filter(l => !new_labels.has(l));
  if (added.length || removed.length) lines.push(`Labels: ${[...added.map(l => `+${l}`), ...removed.map(l => `−${l}`)].join(' ')}`);
  if ((before.note ?? '') !== (after.note ?? '')) lines.push(after.note ? `Note: ${after.note.length > 60 ? `${after.note.slice(0, 60)}…` : after.note}` : 'Note removed');
  return lines.length ? lines : ['Changed'];
};
