// Annotations of inputs: regions (a box on an image, a time in a sound, both in a video), with labels, a description and a color, in sets
// named like paths ("review/flare"), with their history (docs/rfcs/input-annotations.md). The API is backend/backend/api/input_annotations.py,
// documented in backend/backend/openapi.yaml.
//
// In the web app, an annotation has its region's fields next to its own, as the viewers and the panel use them: {id, group, input, x, y, w, h,
// image_width, image_height, start, end (seconds), labels, description, color, ...}, null for what it doesn't have (docs/design/annotations-editor.md); the conversion is here (from_annotation, annotation_changes). Sets are "groups"
// in the code, like the groups of regions of the image viewer's providers, and "sets" in what users read.
// Edits send the version they saw: 409 `stale_version` answers the current annotation (`annotation`).
import { queryOptions } from "@tanstack/react-query";

import { http } from "../api/http";
import { is_color } from "../viewers/media/media";
import { box_text, interval_words } from "../utils/runArea";
import { max_name_length } from "./api";


// -- The server's annotations and the app's

// Regions are typed: this app draws those, and skips the types it doesn't know (a newer server's)
const REGION_TYPES = ['bbox', 'interval'];
export const is_region = annotation => !!annotation?.region && REGION_TYPES.includes(annotation.region.type ?? 'bbox');

// What an annotation has: a time, a box in the picture, or both
export const has_time = a => Number.isFinite(a?.start) && Number.isFinite(a?.end);
export const has_box = a => [a?.x, a?.y, a?.w, a?.h].every(Number.isFinite);
const BOX = ['x', 'y', 'w', 'h'], TIME = ['start', 'end'];
export const REGION_FIELDS = [...BOX, ...TIME];

// The server's annotation => the app's annotation. Its set and input are named by `set_id` and `input_id` (with their public
// ids next to them; servers that hide integer ids send the public ones there, as the sets' `id`).
export const from_annotation = annotation => {
  if (!annotation || typeof annotation !== 'object') return annotation;
  const region = annotation.region ?? {};
  return {
    ...annotation,
    group: annotation.set_id ?? annotation.group,
    input: annotation.input_id ?? annotation.input,
    x: region.x ?? null, y: region.y ?? null, w: region.w ?? null, h: region.h ?? null,
    start: region.start ?? null, end: region.end ?? null,
    image_width: region.image_width ?? null, image_height: region.image_height ?? null,
    labels: annotation.labels ?? [],
    description: annotation.description ?? '',
    // null: its set's
    color: is_color(annotation.color) ? annotation.color : null,
  };
};

// A set as the app uses it: `personal` while it isn't shared
export const from_set = set => set && typeof set === 'object' ? { ...set, personal: set.visibility === 'personal' } : set;

// What PATCH /annotations/<id> takes for changes of {x, y, w, h, start, end, labels, description, color}: only those, it keeps the rest
export const annotation_changes = changes => {
  const body = said_fields(changes);
  const region = Object.fromEntries(REGION_FIELDS.filter(k => k in changes).map(k => [k, changes[k]]));
  return Object.keys(region).length ? { region, ...body } : body;
};
// {labels, description, color, attributes}, those in `fields`, as the server has them
export const said_fields = fields => ({
  ...('labels' in fields ? { labels: clean_labels(fields.labels ?? []) } : {}),
  ...('description' in fields ? { description: String(fields.description ?? '').trim() } : {}),
  // null: its set's
  ...('color' in fields ? { color: fields.color || null } : {}),
  // what tools and scripts said about it: the app shows it, and copies it
  ...(fields.attributes ? { attributes: fields.attributes } : {}),
});


// -- Queries

// {groups: [Set], can_create, own_set_name}: the user's sets, those restricted to the project (or a parent), and the ones
// everyone sees that have annotations on the project's inputs. `own_set_name`: where the first box goes (own_group)
// `counts`: each with {count, inputs, elsewhere, changed_at}, for the page that lists them. The server reads all their annotations
export const annotationGroupsQuery = (project, { archived = false, counts = false } = {}) => queryOptions({
  queryKey: ['annotation-sets', project, { archived: !!archived, ...(counts ? { counts: true } : {}) }],
  queryFn: async ({ signal }) => {
    const data = (await http.get('/api/v1/annotation-sets', { params: { project, archived: archived ? 1 : 0, ...(counts ? { counts: 1 } : {}) }, signal })).data;
    return { ...data, groups: (data?.sets ?? []).map(from_set) };
  },
  enabled: !!project,
  staleTime: 60 * 1000,
  // others share, archive and annotate meanwhile: people come back to the tab, and see it
  refetchOnWindowFocus: true,
});

// A set, with `annotators`: [{user, count}], who annotated in it, the most first
export const annotationGroupQuery = (id, project) => queryOptions({
  queryKey: ['annotation-sets', 'one', id, project ?? null],
  queryFn: async ({ signal }) => from_set((await http.get(`/api/v1/annotation-sets/${id}`, { params: { project }, signal })).data),
  enabled: is_saved_id(id),
});

// The public ids of the project's inputs with annotations the user sees (a Set), null when there are too many to list:
// run viewers only ask for the annotations of those (regionProviders.js), one request per page
export const annotatedInputsQuery = project => queryOptions({
  queryKey: ['annotated-inputs', project],
  queryFn: async ({ signal }) => {
    const { inputs } = (await http.get('/api/v1/inputs/annotated', { params: { project }, signal })).data ?? {};
    return Array.isArray(inputs) ? new Set(inputs) : null;
  },
  enabled: !!project,
  staleTime: 5 * 60 * 1000,
});

// {annotations: [Annotation], groups: [Set], image_width, image_height}: an input's regions, in the sets seen from the
// project, the sets that have some, and the input's size when the server knows it (boxes are in its pixels)
export const inputAnnotationsKey = (input_id, project) => ['input-annotations', String(input_id), project ?? null];
// When the server's answer about an input was asked, to compare with when we learnt that it saved something (pendingAnnotations.js):
// a count, as clocks can go back. Not in the answer: the same one again must be the same object
let asks = 0;
export const asked_now = () => ++asks;
const asked = new Map();
export const answer_asked = (input_id, project) => asked.get(inputAnnotationsKey(input_id, project).join('/')) ?? 0;
export const fetchInputAnnotations = async (input_id, project, signal) => {
  const data = (await http.get(`/api/v1/inputs/${input_id}/annotations`, { params: { project }, signal })).data;
  return {
    // regions only: annotations about the whole input (later) aren't drawn
    annotations: (data?.annotations ?? []).filter(is_region).map(from_annotation), groups: (data?.sets ?? []).map(from_set),
    image_width: data?.image_width ?? null, image_height: data?.image_height ?? null,
  };
};
export const inputAnnotationsQuery = (input_id, project) => queryOptions({
  queryKey: inputAnnotationsKey(input_id, project),
  queryFn: async ({ signal }) => {
    const now = asked_now();
    const answer = await fetchInputAnnotations(input_id, project, signal);
    asked.set(inputAnnotationsKey(input_id, project).join('/'), now);
    return answer;
  },
  enabled: input_id !== undefined && input_id !== null && !!project,
  staleTime: 30 * 1000,
  refetchOnWindowFocus: true,
});

// {changes: [{version, action, changed_by, changed_at, before, after}]}, the latest first, `before` and `after` as
// annotations ({x, y, w, h, labels, description, color}).
// `version`: the annotation's, so that the history follows its changes. `project`: where it's seen from (every request
// says it: a set of a parent project is written from a subproject, without reading the parent)
export const annotationHistoryQuery = (id, version, project) => queryOptions({
  queryKey: ['annotation-history', id, version ?? null, project ?? null],
  queryFn: async ({ signal }) => ((await http.get(`/api/v1/annotations/${id}/history`, { params: { project: project || undefined }, signal })).data?.changes ?? [])
    .map(change => ({ ...change, before: change.before ? from_annotation(change.before) : null, after: change.after ? from_annotation(change.after) : change.after })),
  // not for annotations being created
  enabled: is_saved_id(id),
  staleTime: 30 * 1000,
});

// [{label, count}]: the labels of a set, the most used first. `limit`: the server gives 20 by default, enough for the autocomplete, and 200 at most
export const max_labels_listed = 200;
export const groupLabelsQuery = (group_id, q = '', project, { limit } = {}) => queryOptions({
  queryKey: ['annotation-labels', group_id, q.trim(), project ?? null, ...(limit ? [limit] : [])],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/annotation-sets/${group_id}/labels`, { params: { q: q.trim() || undefined, project: project || undefined, limit }, signal })).data?.labels ?? [],
  // not the set that the first region makes (OWN_GROUP)
  enabled: is_saved_id(group_id),
  staleTime: 60 * 1000,
});


// -- Changes: they answer what the server saved. `project`: the project they're made from (see annotationHistoryQuery)

const region_of = ({ x, y, w, h, start, end, image_width, image_height }) => ({
  ...(has_time({ start, end }) ? { type: 'interval', start, end } : {}),
  ...(has_box({ x, y, w, h }) ? { x, y, w, h, ...(image_width && image_height ? { image_width, image_height } : {}) } : {}),
});
export const createAnnotation = async (input_id, { group, labels, description, color, attributes, method = 'manual', ...region }, project) =>
  from_annotation((await http.post(`/api/v1/inputs/${input_id}/annotations`, {
    // without a set, the server makes the user's own
    set: group === OWN_GROUP ? undefined : group,
    region: region_of(region),
    ...said_fields({ labels, description, color, attributes }),
    method,
    project: project || undefined,
  })).data);
// changes: some of {x, y, w, h, start, end, labels, description, color}
export const updateAnnotation = async (id, version, changes, project) =>
  from_annotation((await http.patch(`/api/v1/annotations/${id}`, { ...annotation_changes(changes), version, project: project || undefined })).data);
// in the query string: proxies may drop the body of DELETEs
export const deleteAnnotation = async (id, version, project) =>
  from_annotation((await http.delete(`/api/v1/annotations/${id}`, { params: { version, project: project || undefined } })).data);
export const restoreAnnotation = async (id, project) =>
  from_annotation((await http.post(`/api/v1/annotations/${id}/restore`, { project: project || undefined })).data);
// visibility: who sees it (SEEN_BY). editors: who edits its annotations, its `creator` or `everyone` who sees it. The set itself stays its creator's
export const createAnnotationGroup = async ({ project, name, description, color, visibility, editors }) => from_set((await http.post('/api/v1/annotation-sets', {
  project, name: normalize_group_name(name), description: description || undefined, color: color || undefined, visibility, editors,
})).data);
// fields: some of {name, description, visibility, editors, archived}
export const updateAnnotationGroup = async (id, fields, project) => from_set((await http.patch(`/api/v1/annotation-sets/${id}`, { ...fields, project: project || undefined })).data);

// 409 stale_version: someone changed the box meanwhile. The server answers the current one (`annotation`):
// null when it didn't (we reload the input's boxes), undefined when it's another error
export const stale_annotation = error => {
  if (error?.response?.status !== 409) return undefined;
  const data = error.response.data ?? {};
  if (data.reason && data.reason !== 'stale_version') return undefined;
  const current = data.annotation ?? data.current ?? null;
  return current ? from_annotation(current) : null;
};


// -- Ids: annotations being created have a temporary id until the server answers

let next_temporary = 1;
export const temporary_id = () => `new-${next_temporary++}`;
// saved: an integer id, or a public id (servers that hide integer ids), not a temporary "new-N"
export const is_saved_id = id => typeof id === 'number' || (typeof id === 'string' && (/^\d+$/.test(id) || /^[a-z2-7]{16}$/.test(id)));


// -- Set names: like collections' (segments of [A-Za-z0-9._ -] joined by "/"), unique on the server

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

// -- Sets in the viewer

// Who sees a set, the widest first. `project`: the one a set is restricted to, or would be
export const SEEN_BY = [
  { visibility: 'everyone', icon: 'globe', label: () => 'Everyone who can open the input, from any project' },
  { visibility: 'project', icon: 'projects', label: project => `People on this project (${project})` },
  { visibility: 'personal', icon: 'person', label: () => 'Only me' },
];
// Whether fewer people would see the set
export const is_narrower = (visibility, group) => SEEN_BY.findIndex(s => s.visibility === visibility) > SEEN_BY.findIndex(s => s.visibility === group?.visibility);

// Whose set it is, for sets of others: "Bob B"
export const group_owner = group => group?.mine ? null : person(group?.created_by) ?? 'someone who left';

// "Dana Levi's set", for sets of others
export const whose_set = group => person(group?.created_by) ? `${group_owner(group)}'s set` : 'the set of someone who left';

// Who annotated in a set besides who made it (annotationGroupQuery)
export const other_annotators = group => (group?.annotators ?? []).filter(a => !a.user || String(a.user.id) !== String(group.created_by?.id));

// "Everyone who can open the input sees it. Only you edit it."
export const sharing_words = group => {
  if (group.visibility === 'personal') return 'Only you see it.';
  const seen = group.visibility === 'project' ? `Only seen from ${group.project}` : 'Everyone who can open the input sees it';
  if (group.editors !== 'everyone') return `${seen}. Only ${group.mine ? 'you edit' : `${group_owner(group)} edits`} it.`;
  return group.visibility === 'project' ? `${seen}. Everyone who sees it can edit its annotations.` : `${seen}, and can edit its annotations.`;
};

// The same in a few words, for lists: "Everyone · only you edit it"
export const sharing_summary = group => {
  const seen = { everyone: 'Everyone', project: `People on ${group.project}`, personal: 'Only you' }[group.visibility];
  return group.visibility === 'personal' ? seen : `${seen} · ${group.editors === 'everyone' ? 'they can edit it' : `only ${group.mine ? 'you edit' : `${group_owner(group)} edits`} it`}`;
};

// The set of their own that users draw into before they have one: the server makes it with the first box
export const OWN_GROUP = 'own';
export const own_group = (name, user) => name ? from_set({
  id: OWN_GROUP, name, description: '', visibility: 'everyone', editors: 'creator', project: null,
  mine: true, can_edit: true, can_share: true, archived: false, inherited: false, created_by: user,
}) : null;

// Theirs first, then by name
const by_owner = (a, b) => !!b.mine - !!a.mine || a.name.localeCompare(b.name);

// The sets users draw into: theirs, then the others' that they can edit, not archived
export const drawable_groups = groups => (groups ?? []).filter(group => group.can_edit && !group.archived).sort(by_owner);

// The set to draw into: the one used last (`last`: its id, or several to try in order) if users still write in it, else one of theirs. Never someone
// else's that they didn't pick: then null, and the first box makes them one (own_group)
export const default_draw_group = (groups, last) => {
  const drawable = drawable_groups(groups);
  const lasts = [last].flat().filter(id => id !== null && id !== undefined).map(String);
  const by_ref = id => drawable.find(group => String(group.id) === id || group.public_id === id);
  return lasts.map(by_ref).find(Boolean)
    ?? drawable.find(group => group.mine)
    ?? null;
};

// The sets listed: those with annotations of the input, and the user's own, which come first
export const listed_groups = (groups, annotations) => {
  const counts = {};
  for (const a of annotations ?? []) counts[a.group] = (counts[a.group] ?? 0) + 1;
  return (groups ?? [])
    .map(group => ({ ...group, shown_count: counts[group.id] ?? 0 }))
    .filter(group => group.shown_count > 0 || (group.mine && !group.archived))
    .sort((a, b) => !!b.mine - !!a.mine || (b.shown_count > 0) - (a.shown_count > 0) || by_owner(a, b));
};

// QA-Board's sets show unless users hid them; archived ones only when users turned them on since: a choice made before
// they were archived doesn't count
export const visibility_key = group => group.archived ? `archived:${group.id}` : group.id;
export const is_group_visible = (group, choices) => choices?.[visibility_key(group)] ?? !group.archived;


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
  ...(has_box(annotation) ? {
    x: annotation.x,
    y: annotation.y,
    w: annotation.w,
    h: annotation.h,
    imageWidth: annotation.image_width ?? fallback_size?.width ?? undefined,
    imageHeight: annotation.image_height ?? fallback_size?.height ?? undefined,
  } : {}),
  ...(has_time(annotation) ? { start: annotation.start, end: annotation.end } : {}),
  label: annotation_label(annotation),
  description: annotation.description || undefined,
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

// Copies say what they are copies of, in the attributes that tools and scripts also use: {copied_from: {id, set, by}}
export const copy_fields = (annotation, from_group, group) => ({
  group: group.id, method: 'manual', x: annotation.x, y: annotation.y, w: annotation.w, h: annotation.h, start: annotation.start, end: annotation.end,
  image_width: annotation.image_width, image_height: annotation.image_height,
  labels: annotation.labels, description: annotation.description, color: annotation.color,
  attributes: { ...annotation.attributes, copied_from: { id: annotation.public_id ?? annotation.id, ...(from_group ? { set: from_group.name } : {}), ...(person(annotation.created_by) ? { by: person(annotation.created_by) } : {}) } },
});
// "Copied from truth/objects, by Dana Levi", else how it was made
export const made_words = annotation => {
  const from = annotation?.attributes?.copied_from;
  if (!from || typeof from !== 'object') return method_label(annotation?.method);
  return ['Copied', typeof from.set === 'string' && ` from ${from.set}`, typeof from.by === 'string' && `, by ${from.by}`].filter(Boolean).join('');
};

export const person = user => user?.full_name || user?.user_name || (typeof user === 'string' ? user : null);

// What people just did, for the message that undoes it: "Moved car", "Labels of car: +night, in Dana Levi's set". null for the
// changes that aren't made by mistake (a description, a color). `group`: its set, said when it's someone else's
export const change_done = (before, after, group) => {
  const name = annotation_label(before) || 'the region';
  const labels = describe_labels(before, after);
  const { moved, resized } = region_change(before, after);
  const words = resized ? `Resized ${name}`
    : moved ? `Moved ${name}`
    : labels && !before.labels?.length ? `Labeled ${annotation_label(after)}`
    : labels && !after.labels?.length ? `Removed the label ${before.labels.join(', ')}`
    : labels && before.labels.length === 1 && after.labels.length === 1 ? `Labeled ${after.labels[0]}, was ${before.labels[0]}`
    : labels ? `Labels of ${name}: ${labels}` : null;
  return words && group && !group.mine ? `${words}, in ${whose_set(group)}` : words;
};

// Another size, or length; else another place. A microsecond isn't a change: seconds are floats
const length_of = a => has_time(a) ? a.end - a.start : 0;
const region_change = (before, after) => {
  const resized = before.w !== after.w || before.h !== after.h || Math.abs(length_of(before) - length_of(after)) > 2e-6;
  return { resized, moved: resized || before.x !== after.x || before.y !== after.y || before.start !== after.start };
};

// "0:12.4–0:15", "800×600 at (20, 10)", or both
export const place_words = a => [has_time(a) && interval_words(a), has_box(a) && box_text(a)].filter(Boolean).join(', ');
// Shorter, for lists: "0:12.4–0:15", "800×600"
export const size_words = a => has_time(a) ? interval_words(a) : `${a.w}×${a.h}`;
// "+street −day", '' for the same labels
const describe_labels = (before, after) => {
  const old_labels = new Set(before.labels ?? []), new_labels = new Set(after.labels ?? []);
  return [...[...new_labels].filter(l => !old_labels.has(l)).map(l => `+${l}`), ...[...old_labels].filter(l => !new_labels.has(l)).map(l => `−${l}`)].join(' ');
};
// What a change did: ['Created 120×80 at (10, 20), labels night'] ['Moved to (12, 20)', 'Labels: +street −day']
export const describe_change = ({ action, before, after }) => {
  if (action === 'create') return [`Created ${after ? place_words(after) : ''}${after?.labels?.length ? `, labels ${after.labels.join(', ')}` : ''}`.trim()];
  if (action === 'delete') return ['Deleted'];
  if (action === 'restore') return ['Restored'];
  if (!before || !after) return ['Changed'];
  const lines = [];
  const { moved, resized } = region_change(before, after);
  if (resized) lines.push(`Resized to ${place_words(after)}`);
  else if (moved) lines.push(`Moved to ${has_time(after) ? place_words(after) : `(${after.x}, ${after.y})`}`);
  const labels = describe_labels(before, after);
  if (labels) lines.push(`Labels: ${labels}`);
  if ((before.color ?? null) !== (after.color ?? null)) lines.push(after.color ? `Color: ${after.color}` : 'Color: automatic');
  if ((before.description ?? '') !== (after.description ?? '')) lines.push(after.description ? `Description: ${after.description.length > 60 ? `${after.description.slice(0, 60)}…` : after.description}` : 'Description removed');
  return lines.length ? lines : ['Changed'];
};
