// The annotations of the input shown in the Inputs viewer: what the image, audio and video viewers edit (editableRegions and its
// callbacks: the contract is docs/design/annotations-editor.md) and what the Annotations panel lists, in one place.
// - QA-Board's sets ("groups" here, like the image viewer's) first: editable when users write in the set, else read-only
// - then the site's external sources (backend/annotations.py), read-only, like in run viewers (regionProviders.js)
// Region ids: QA-Board annotations keep theirs (a number, or "new-N" while being saved), external ones are "ext:<source>:<id>".
import { useEffect, useRef, useState } from "react";
import { create as createStore } from "zustand";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { Intent } from "@blueprintjs/core";

import { useSiteConfig, useUser } from "../hooks/server";
import { usePrefsStore } from "../stores/prefs";
import { toaster } from "../toaster";
import { errorMessage } from "../api/http";
import { ref } from "../publicIds";
import { centeredRect, clampRect } from "../image-viewer/regionEditing";
import { annotationProvider, isGroupShown, set_color } from "../viewers/images/regionProviders";
import { regionsQuery } from "../viewers/images/regionSearch";
import { useAnnotationGroups, useInputAnnotations } from "./useAnnotations";
import { usePicked } from "./picked";
import { LABEL_COLORS, labelColor } from "../viewers/media/media";
import { plural_number } from "../utils/plural";
import { ctrl_key } from "../utils/keyNames";
import { useLabelKeys } from "./labelKeys";
import { thumbnail_url } from "./api";
import {
  annotation_region, copy_fields, default_draw_group, drawable_groups, input_size, is_group_visible, visibility_key, listed_groups, own_group, to_input_pixels, same_aspect,
  group_owner, is_narrower, annotationGroupQuery, other_annotators, OWN_GROUP, inputAnnotationsQuery,
  annotation_label, clean_labels, has_box, has_time, is_saved_id, REGION_FIELDS,
} from "./annotations";

// The frame annotations are drawn and edited in: the input's own pixels, as shown (EXIF applied).
// - `known`: the input's size the server recorded (it decoded it, or read its header), else null
// - `shown`: the size of the image the viewer shows, `preview`: whether it's the server's preview (1024 px at most)
//   rather than the file itself (null: not known yet), `rendered`: whether an image server made it from a format only it
//   reads, like a raw. It may be smaller, e.g. a pixel per color filter pattern, turned or cropped
// {size, problem}: `size` the input's ({width, height}), null when unknown: then nothing is drawn or moved, and
// `problem` says why. The preview's pixels are never taken for the input's: that saved rectangles in the wrong frame.
export const annotation_frame = ({ known, shown, preview, rendered = false }) => {
  if (known) {
    if (preview && shown && !same_aspect(shown, known))
      return { size: null, problem: `The preview (${shown.width}×${shown.height}) isn't shaped like the input (${known.width}×${known.height}): regions can't be placed on it.` };
    if (rendered && shown && !same_aspect(shown, known))
      return { size: null, problem: `The image server shows ${shown.width}×${shown.height}, which isn't shaped like the input (${known.width}×${known.height}): regions can't be placed on it.` };
    return { size: known, problem: null };
  }
  // the file itself, or all we know of it: its size is the input's
  if (preview === false && shown) return { size: shown, problem: null };
  if (preview) return { size: null, problem: "The input's size isn't known yet (the server records it when it decodes the file): annotations can't be drawn on its preview." };
  return { size: null, problem: null };
};

const unknown_picture = { preview: null, rendered: false };

// What QA-Board's groups are called in the preferences that remember which groups users see (shared with run viewers)
export const QABOARD_SOURCE = 'qaboard';

export const external_id = (source, id) => `ext:${source}:${id}`;
export const is_external_id = id => typeof id === 'string' && id.startsWith('ext:');

// The run-like context the external sources' providers expect (regionProviders.js)
const input_context = input => ({
  output_new: {
    test_input_database: input?.database,
    test_input_path: input?.path,
    test_input_metadata: input?.metadata ?? {},
    deleted: false,
  },
});

// What Ctrl+C copied, for Ctrl+V on this input or another: {items: [the fields to create], from: the input's id, pasted: how many times there}
const useClipboard = createStore()(() => ({ items: [], from: null, pasted: 0 }));

// a field opened again is another one: it doesn't keep what was typed in the one before
let opened = 0;
const next_key = () => ++opened;

const same_region = (a, b) => REGION_FIELDS.every(key => (a[key] ?? null) === (b[key] ?? null));

// `media`: 'image', 'video' or 'audio', whose viewers differ in what a region is (a box, a time, or both)
export const useAnnotationEditor = ({ project, input, media = 'image' }) => {
  const user = useUser();
  const { annotation_sources } = useSiteConfig();
  const [selected_id, setSelected] = useState(null);
  // (ids people selected, labeled... may be the temporary one of a region saved since: `saved_id`)
  // stays on from input to input
  const [drawing, setDrawingState] = useState(false);
  // the label of the next regions, picked with its key: they're drawn with it
  const [active_label, setActiveLabel] = useState(null);
  // the last one drawn with it: the keys then change the next region's label, not its own, until people select it
  const [drawn_labeled_id, setDrawnLabeled] = useState(null);
  // the region whose label field is open next to it: {id, key}
  const [labeling_field, setLabeling] = useState(null);
  const [hovered_id, setHovered] = useState(null);
  // {id}: shown large, or played from its start. A new object each time
  const [focus, setFocus] = useState(null);
  // the image the viewer shows: its size, and whether it's the server's preview or an image server's (InputPicture says it)
  const [image_size, setImageSize] = useState(null);
  const [{ preview, rendered }, setPicture] = useState(unknown_picture);
  // of a sound or a video, once its viewer knows it: { duration, snap(time), frameAt(time) }
  const [playing, setPlaying] = useState(null);
  // a start was marked, and waits for its end: Esc is for it
  const [marking, setMarking] = useState(false);
  // 'new-group' while the dialog shows
  const [dialog, setDialog] = useState(null);
  // the set drawn into last: here, else in another project. It follows people to their other browsers
  const drawn_into = usePrefsStore(state => state.annotationDrawInto);
  const rememberGroup = usePrefsStore(state => state.setAnnotationDrawInto);
  // another input: nothing selected. Those who were drawing still are
  const [shown_input, setShownInput] = useState(input?.id);
  if (shown_input !== input?.id) {
    setShownInput(input?.id);
    setSelected(null);
    setLabeling(null);
    setHovered(null);
    setImageSize(null);
    setPicture(unknown_picture);
    setPlaying(null);
    setMarking(false);
  }

  const group_info = useAnnotationGroups(project);
  const me = user?.is_logged ? { id: user.user_id, user_name: user.user_name, full_name: user.full_name } : null;
  const store = useInputAnnotations(project, input?.id, {
    user: me,
    own_set_name: group_info.own_set_name,
    set_of: a => group_of(a.group),
    onSaved: (temporary, saved, made) => {
      if (!made) return;
      label_keys.move(made);
      // unless they picked another one meanwhile
      if (usePrefsStore.getState().annotationDrawInto?.[project] === drawn_into?.[project]) pickGroup(made.id);
    },
  });
  const saved_id = id => store.ids[id] ?? id;
  const labeling = labeling_field && { ...labeling_field, id: saved_id(labeling_field.id) };
  const hovered = saved_id(hovered_id);
  const drawn_labeled = saved_id(drawn_labeled_id);
  const now_selected = saved_id(selected_id);
  // a box that isn't there anymore (undone, deleted by someone else) isn't selected
  const selected = is_external_id(now_selected) || store.annotations.some(a => a.id === now_selected) ? now_selected : null;

  // QA-Board's groups: the input's (with their counts), and the others users can draw into
  const own = own_group(group_info.own_set_name, me);
  const known_groups = [...store.groups, ...group_info.groups.filter(g => !store.groups.some(s => s.id === g.id))];
  // the group the first box will make, while users have none
  const new_group = group_info.isPending || known_groups.some(g => g.mine && !g.archived) ? null : own;
  const all_groups = new_group ? [...known_groups, new_group] : known_groups;
  const colors = Object.fromEntries(all_groups.map(group => [group.id, set_color(group)]));
  // the one that isn't made yet, once there's a box in it
  const listed = listed_groups(all_groups, store.annotations).filter(group => group.id !== OWN_GROUP || group.shown_count > 0).map(group => ({ ...group, shown_color: colors[group.id] }));
  const choices = usePrefsStore(state => state.annotationGroups?.[QABOARD_SOURCE]);
  const setChoices = usePrefsStore(state => state.setAnnotationGroups);
  const visible = group => is_group_visible(group, choices);
  const setVisible = (group, shown) => {
    setChoices(QABOARD_SOURCE, { [visibility_key(group)]: shown });
    // a hidden group's annotation isn't selected anymore
    if (!shown && store.annotations.some(a => a.id === selected && a.group === group.id)) setSelected(null);
  };
  const setAllVisible = (groups, shown) => {
    setChoices(QABOARD_SOURCE, Object.fromEntries(groups.map(group => [visibility_key(group), shown])));
    if (!shown && store.annotations.some(a => a.id === selected && groups.some(group => group.id === a.group))) setSelected(null);
  };
  const group_of = id => listed.find(group => group.id === id) ?? all_groups.find(group => group.id === id) ?? null;
  const shown_groups = new Set(listed.filter(visible).map(group => group.id));

  // Drawing into: the group picked (remembered for the project), else one of the user's, else the one their first box makes
  const drawable = drawable_groups(all_groups);
  const can_create_groups = !!group_info.can_create && !!user?.is_logged;
  const draw_group = default_draw_group(all_groups, [drawn_into?.[project], drawn_into?.['']]) ?? new_group;
  const known = store.image_size ?? input_size(input);
  // the frame of the annotations: the input's pixels, or null when they're unknown (on a preview)
  // sounds have no frame; a video's is the one it plays in, which the viewer knows
  const frame = annotation_frame({ known, shown: image_size, preview: media === 'image' ? preview : null, rendered: media === 'image' && rendered });
  const can_write = !!draw_group || can_create_groups;
  // (not before we know what's there: the regions copied would be there twice)
  const can_draw = !!input && can_write && !store.isPending && (media !== 'image' || !!frame.size);
  const label_keys = useLabelKeys(project, draw_group);
  // Whose each region is, or what it is. Labels on the keys each have a color; the others', from their name, may be the same as another's
  const color_by = usePrefsStore(state => state.annotationColorBy);
  const setColorBy = usePrefsStore(state => state.setAnnotationColorBy);
  const label_color = label => label ? LABEL_COLORS[label_keys.keys.indexOf(label)] ?? labelColor(label) : null;
  // The server learns the size of a file browsers can't decode (a raw, a TIFF) when it makes the preview: often after
  // it said it doesn't know it, as both are asked for together. Asked again once the image shows.
  const { refetch, isPending } = store;
  const learns_size = !!input && media === 'image' && (preview === true || rendered) && !!image_size && !isPending && !known && can_write;
  const preview_url = learns_size ? thumbnail_url(project, input, 1024) : null;
  useEffect(() => {
    if (!preview_url) return undefined;
    let alive = true;
    (async () => {
      const { data } = await refetch();
      if (!alive || data?.image_width) return;
      // the preview came from the browser's cache, from before the server recorded sizes: the server looks at the file
      await fetch(preview_url, { cache: 'no-cache' });
      if (alive) await refetch();
    })().catch(() => {});  // the panel says that the size isn't known
    return () => { alive = false; };
    // oxlint-disable-next-line react/exhaustive-deps -- once per preview shown
  }, [preview_url]);
  function pickGroup(value) {
    const group = all_groups.find(g => String(g.id) === String(value)) ?? null;
    rememberGroup(project, ref(group) ?? value);
    if (group && !visible(group)) setChoices(QABOARD_SOURCE, { [visibility_key(group)]: true });
  }
  // Draws into a set they can edit that the project doesn't list yet
  const drawInto = group => {
    group_info.add(group);
    pickGroup(group.id);
  };
  // A set they archived, whose name they want again
  const bringBack = async group => drawInto(await group_info.update(group, { archived: false }));
  // Who sees a set and who edits it (`fields`: {kind} or {others_can_edit}). Told first when others annotated in it, and
  // wouldn't see it anymore. The set that isn't made yet is made, as asked.
  const queryClient = useQueryClient();
  const share = async (group, fields, { told = false } = {}) => {
    if (group.id === OWN_GROUP) {
      const made = await group_info.create({ name: group.name, kind: 'everyone', ...fields });
      return pickGroup(made.id);
    }
    if (!told && fields.kind && is_narrower(fields.kind, group)) {
      const known = await queryClient.fetchQuery(annotationGroupQuery(group.id, project));
      if (other_annotators(known).length > 0) return setDialog({ narrow: known, fields });
    }
    await group_info.update(group, fields);
  };
  const share_or_say = (...args) => share(...args).catch(error => {
    toaster.show({ message: errorMessage(error), intent: Intent.WARNING, timeout: 10000 });
  });
  const setDrawing = value => {
    setDrawingState(value);
    if (value !== drawing) store.say(value ? 'Drawing: drag where the region goes' : 'Not drawing anymore');
    if (value) return;
    setActiveLabel(null);
    setDrawnLabeled(null);
  };

  // The site's external sources, read-only: the same queries as run viewers, so they share their cache
  const context = input_context(input);
  const providers = (annotation_sources ?? []).map(annotationProvider).filter(provider => !!input && provider.available(context));
  const found = useQueries({ queries: providers.map(provider => ({ ...regionsQuery(provider, context, 'high'), enabled: !!input })) });
  const external_choices = usePrefsStore(state => state.annotationGroups);
  const external = providers.map((provider, i) => {
    const { data, error, isPending } = found[i];
    const shown = new Set((data?.groups ?? []).filter(group => isGroupShown(group, external_choices?.[provider.source])).map(group => group.id));
    return {
      provider,
      source: provider.source,
      label: provider.label,
      group_noun: provider.group_noun,
      groups: data?.groups ?? [],
      regions: (data?.regions ?? []).map(region => ({ ...region, color: region.color ?? data.groups.find(group => group.id === region.group)?.color, id: external_id(provider.source, region.id), source_id: region.id })),
      shown,
      loading: isPending,
      error,
    };
  });

  const can_edit = a => a.can_edit !== false && !!group_of(a.group)?.can_edit && (media !== 'image' || !!frame.size);
  // (viewers may still say the temporary id of a region just saved)
  const find = id => store.annotations.find(a => a.id === saved_id(id));
  const editable = id => {
    const a = find(id);
    return !!a && can_edit(a);
  };

  // What the viewer shows and edits
  // Annotations without their size are in the input's: not placed when it's unknown (never in the preview's pixels)
  const fallback_size = frame.size;
  const placeable = a => !has_box(a) || media === 'video' || !!(a.image_width && a.image_height) || !!fallback_size;
  const ticks = usePicked(project);
  const color_of = a => a.color ?? ((color_by === 'label' && label_color(a.labels[0])) || colors[a.group]);
  const qaboard_regions = store.annotations
    .filter(a => (shown_groups.has(a.group) || a.id === selected) && placeable(a))
    .map(a => {
      const group = group_of(a.group);
      return {
        ...annotation_region(a, { color: color_of(a), fallback_size, editable: can_edit(a) }),
        ticked: ticks.has(a.id),
        // whose it is, when people point at it: like the layers of run viewers
        layer: group ? { label: group.name, owner: group.mine ? 'yours' : `by ${group_owner(group)}` } : undefined,
      };
    });
  const external_regions = external.flatMap(source => source.regions
    .filter(region => source.shown.has(region.group))
    .map(region => ({ ...region, readOnly: true, label: region.label ?? source.label, layer: { label: source.groups.find(group => group.id === region.group)?.label ?? source.label, owner: source.label } })));
  const regions = [...qaboard_regions, ...external_regions];

  const annotation = !is_external_id(selected) ? store.annotations.find(a => a.id === selected) ?? null : null;
  const external_selected = is_external_id(selected) ? (() => {
    for (const source of external) {
      const region = source.regions.find(r => r.id === selected);
      if (region) return { source, region, group: source.groups.find(g => g.id === region.group) ?? null };
    }
    return null;
  })() : null;

  // Selected by people: its label field is closed, and the keys are for it
  const select = id => {
    setSelected(id);
    setLabeling(current => current && saved_id(current.id) === id ? current : null);
    setDrawnLabeled(null);
  };
  const editLabel = id => {
    if (!editable(id)) return;
    select(id);
    setLabeling({ id, key: next_key() });
  };

  // drawn into without being picked: it's the last one too. The set the first box makes: once it's made (onSaved)
  const remember_used = group => {
    if (group.id !== OWN_GROUP && drawn_into?.[project] !== String(ref(group))) rememberGroup(project, ref(group));
  };
  // What viewers draw, in the input's pixels, and seconds
  const region_fields = rect => {
    const { image_width, image_height, ...box } = has_box(rect) ? to_input_pixels(rect, same_aspect({ width: rect.imageWidth, height: rect.imageHeight }, frame.size) ? frame.size : null) : {};
    return { ...box, ...(image_width && image_height ? { image_width, image_height } : {}), ...(has_time(rect) ? { start: rect.start, end: rect.end } : {}) };
  };
  // `label`: whether its label field opens. Not when people mark while they listen (`by: 'keys'`): they'd type in it
  const create = (rect, { label = rect.by !== 'keys' } = {}) => {
    if (!draw_group) return null;
    if (media === 'image' && !frame.size) {
      toaster.show({ message: frame.problem ?? "The image isn't loaded yet.", intent: Intent.WARNING, timeout: 6000 });
      return null;
    }
    remember_used(draw_group);
    const { id } = store.create({ group: draw_group.id, method: 'manual', ...region_fields(rect), labels: active_label ? [active_label] : [] });
    setSelected(id);
    setDrawnLabeled(active_label ? id : null);
    setLabeling(label && !active_label ? { id, key: next_key(), drawn: true } : null);
    return id;
  };
  // Without a pointer: a rectangle in the middle of the image, to adjust with its fields or the arrows
  const addRectangle = () => {
    const size = frame.size;
    if (!size) return toaster.show({ message: frame.problem ?? "The image isn't loaded yet: its size is needed to add a region.", intent: Intent.WARNING, timeout: 4000 });
    create({ ...centeredRect(size), imageWidth: size.width, imageHeight: size.height });
  };
  // A box as it is, for the set users draw into. `size`: its image's
  const copy_of = (a, size) => {
    const fields = copy_fields(a, group_of(a.group), draw_group);
    return { ...fields, image_width: fields.image_width ?? size?.width, image_height: fields.image_height ?? size?.height };
  };
  // Someone else's box, in the set users draw into
  const copy = a => {
    if (!draw_group || !can_draw) return;
    remember_used(draw_group);
    const { id } = store.create(copy_of(a, frame.size), { quiet: true });
    store.say_made(id, `Copied to ${draw_group.name}`);
    select(id);
  };
  const update = (id, changes) => editable(id) ? store.update(id, changes) : null;

  // of those ticked, on any image: in the sets they can edit
  const can_change = ({ annotation: a }) => a.can_edit !== false && (group_of(a.group)?.can_edit ?? true);

  // -- Labels
  // `fields`: {labels, description?}. Only what changed is sent
  const label = (id, fields, { finishes = false } = {}) => {
    const a = find(id);
    if (!a || !editable(id)) return;
    const labels = clean_labels(fields.labels ?? a.labels);
    const changes = {
      ...(labels.join() !== a.labels.join() ? { labels } : {}),
      ...(fields.description !== undefined && fields.description !== a.description ? { description: fields.description } : {}),
    };
    if (changes.labels?.length) label_keys.used(labels);
    if (Object.keys(changes).length) store.update(id, changes, { finishes });
  };
  // Its main label: in the place of the one it has. The others stay
  const with_main_label = (labels, main) => [main, ...labels.slice(1).filter(l => l !== main)];
  // Those ticked on the input shown, that they can change: what the keys act on, rather than on what people don't see
  const ticked_here = ticks.picked.filter(pick => String(pick.input.id) === String(input?.id) && can_change(pick));
  // The keys 1-9, and a click on a label in the panel: of the regions ticked, of the one selected, else of the next ones. Twice the same is
  // the same: people press again when they aren't sure. `toggle`: a click on the label of the next ones stops it
  const pickLabel = (main, { toggle = false } = {}) => {
    if (!main) return false;
    if (ticked_here.length > 0) {
      setLabeling(null);
      label_keys.used([main]);
      relabelMany(ticked_here, labels => with_main_label(labels, main));
      return true;
    }
    if (selected !== null && editable(selected) && selected !== drawn_labeled) {
      setLabeling(null);
      label(selected, { labels: with_main_label(find(selected).labels, main) });
      return true;
    }
    if (!can_draw) return false;
    const next = toggle && active_label === main ? null : main;
    setActiveLabel(next);
    store.say(next ? `The next regions are ${next}` : 'The next regions have no label');
    if (next) {
      label_keys.used([next]);
      setDrawingState(true);
    }
    return true;
  };

  // -- Copies: to another place, another input, or from the input before
  const plain_copy = a => ({
    group: can_edit(a) ? a.group : draw_group?.id, method: 'manual', labels: a.labels, description: a.description, color: a.color,
    ...Object.fromEntries([...REGION_FIELDS, 'image_width', 'image_height'].filter(key => a[key] !== null && a[key] !== undefined).map(key => [key, a[key]])),
  });
  const duplicate = (id, rect) => {
    const a = find(id);
    if (!a || !can_draw) return null;
    const copied = can_edit(a) ? plain_copy(a) : copy_of(a, frame.size);
    const made = store.create({ ...copied, ...Object.fromEntries(REGION_FIELDS.filter(key => Number.isFinite(rect?.[key])).map(key => [key, rect[key]])) });
    select(made.id);
    return made.id;
  };
  const copySelected = id => {
    const ticked = store.annotations.filter(a => ticks.has(a.id));
    const chosen = ticked.some(a => a.id === id) ? ticked : [find(id)].filter(Boolean);
    if (chosen.length === 0) return;
    useClipboard.setState({ items: chosen.map(plain_copy), from: input.id, pasted: 0 });
    store.say(`Copied ${chosen.length > 1 ? plural_number(chosen.length, 'region') : annotation_label(chosen[0]) || 'the region'}: ${ctrl_key}+V pastes, on other inputs too`);
  };
  // A time in the file, on its frames
  const fit_time = ({ start, end }) => {
    if (!playing) return { start, end };
    const fit = time => playing.snap(Math.max(0, Math.min(time, playing.duration)));
    return { start: fit(start), end: fit(end) };
  };
  // Where a copy goes on this input: at the same place, inside it. On the input it's from, a bit further, to see it
  const placed = (fields, { shift = 0, time } = {}) => {
    const size = frame.size ?? (fields.image_width ? { width: fields.image_width, height: fields.image_height } : null);
    // at another time of a video, it's at the same place: people follow an object
    const elsewhere = has_time(fields) && Number.isFinite(time) && time !== fields.start;
    const step = size && !elsewhere ? Math.max(4, Math.round(Math.max(size.width, size.height) / 60)) * shift : 0;
    const length = fields.end - fields.start;
    const start = Number.isFinite(time) ? time : fields.start;
    return {
      ...fields,
      ...(has_box(fields) ? { ...clampRect({ x: fields.x + step, y: fields.y + step, w: fields.w, h: fields.h }, size), image_width: size?.width, image_height: size?.height } : {}),
      ...(has_time(fields) ? fit_time({ start: playing ? Math.max(0, Math.min(start, playing.duration - length)) : start, end: start + length }) : {}),
    };
  };
  // a box is for a picture, a time for what plays
  const fits = fields => media === 'audio' ? has_time(fields) && !has_box(fields) : media === 'image' ? has_box(fields) && !has_time(fields) : true;
  const paste = ({ time } = {}) => {
    const { items: copied, from, pasted } = useClipboard.getState();
    const items = copied.filter(fits);
    if (items.length === 0 || !can_draw || !draw_group) return false;
    const here = String(from) === String(input.id);
    if (here) useClipboard.setState({ pasted: pasted + 1 });
    remember_used(draw_group);
    const ids = store.createMany(items.map(fields => placed({ ...fields, group: draw_group.id }, { shift: here ? pasted + 1 : 0, time: items.length === 1 ? time : undefined })), `Pasted ${plural_number(items.length, 'region')}`);
    select(ids.length === 1 ? ids[0] : null);
    return true;
  };
  // The regions of another input, the one before, in the set drawn into: for a camera that doesn't move
  const copying = useRef(false);
  const copyFrom = async other => {
    if (!other || !can_draw || !draw_group || copying.current) return;
    copying.current = true;
    try {
      await queryClient.fetchQuery(inputAnnotationsQuery(other.id, project));
      // with what isn't saved yet: people were just there
      const theirs = store.latest(other.id).filter(a => String(a.group) === String(draw_group.id) && fits(plain_copy(a)));
      const here = store.latest();
      const missing = theirs.map(a => placed({ ...plain_copy(a), group: draw_group.id })).filter(fields => !here.some(a => a.group === draw_group.id && same_region(a, fields)));
      if (missing.length === 0) return store.say(theirs.length ? 'It already has the regions of the previous input' : `The previous input has no regions in ${draw_group.name}`);
      store.createMany(missing, `Copied ${plural_number(missing.length, 'region')} from the previous input`);
    } catch (error) {
      toaster.show({ message: `Could not copy the regions of the previous input: ${errorMessage(error)}`, intent: Intent.WARNING, timeout: 8000 });
    } finally {
      copying.current = false;
    }
  };
  // -- Those ticked, on any image
  const copyMany = async picks => {
    remember_used(draw_group);
    await store.copyMany(picks, draw_group, pick => copy_of(pick.annotation, pick.frame));
  };
  const relabelMany = (picks, labels_of) => store.relabelMany(picks, a => labels_of(a.labels));
  const removeMany = async picks => {
    if (picks.some(pick => pick.annotation.id === selected)) setSelected(null);
    ticks.remove((await store.removeMany(picks)).map(pick => pick.annotation.id));
  };
  // What's ticked on the input shown goes together
  const removeTicked = () => {
    if (ticked_here.length === 0) return false;
    removeMany(ticked_here);
    return true;
  };
  const remove = id => {
    if (ticks.has(id) && removeTicked()) return null;
    if (!editable(id)) return null;
    if (selected === id) setSelected(null);
    return store.remove(id);
  };

  return {
    project,
    input,
    user,
    // QA-Board's groups
    groups: listed,
    all_groups,
    group_of,
    visible,
    setVisible,
    setAllVisible,
    drawable,
    draw_group,
    pickGroup,
    drawInto,
    bringBack,
    share: share_or_say,
    copy,
    can_create_groups,
    group_info,
    // the annotations
    annotations: store.annotations,
    // how many: not those of archived sets, unless they show
    count: store.annotations.filter(a => shown_groups.has(a.group) || !group_of(a.group)?.archived).length,
    isPending: store.isPending,
    error: store.error,
    refetch: store.refetch,
    external,
    annotation,
    external_selected,
    // the same before and after the region selected gets its id: its fields keep what's typed, and the focus
    selected_key: Object.keys(store.ids).find(id => store.ids[id] === selected) ?? selected,
    selected,
    // the arrows move it, Delete deletes it: only then do they not go to the viewer's other uses
    selected_editable: !is_external_id(selected) && selected !== null && editable(selected),
    setSelected: select,
    media,
    playing,
    fit_time,
    // pointed at, in the list or the viewer
    hovered,
    setHovered,
    // shows it large, or plays it from its start
    focusOn: id => { select(id); setFocus({ id }); },
    // labels
    label_keys,
    active_label,
    pickLabel,
    label,
    // people see which label is which: `color_of(label)`, by label or by set
    color_by,
    setColorBy,
    label_color,
    labeling,
    // just drawn with the label of a key, while they go on: nothing shows next to it, that would be in the way of the next one
    quiet: drawing && drawn_labeled !== null && drawn_labeled === selected,
    removeTicked,
    editLabel,
    stopLabeling: () => setLabeling(null),
    copyFrom,
    // what was just done, and whether it's saved
    said: store.said,
    saving: store.saving,
    undoLast: store.undoLast,
    redoLast: store.redoLast,
    drawing,
    setDrawing,
    can_draw,
    // whether they have a set to draw in: `can_draw` is also false while the image loads
    can_write,
    create,
    addRectangle,
    update,
    remove,
    ticks,
    can_change,
    copyMany,
    relabelMany,
    removeMany,
    image_size,
    // the input's size annotations are in ({width, height}, null when unknown), why it's unknown, and the image shown
    frame: frame.size,
    frame_problem: frame.problem,
    preview,
    rendered,
    setPicture,
    unplaced: store.annotations.filter(a => !placeable(a)).length,
    dialog,
    setDialog,
    // Esc is for the viewer (stop drawing, unselect) or the dialog, not to close the Inputs viewer
    captures_escape: marking || (drawing && can_draw) || selected !== null || dialog !== null,
    // the viewers' props
    viewer: {
      editableRegions: regions,
      selectedRegion: selected,
      onRegionSelect: select,
      hoveredRegion: hovered,
      onRegionHover: setHovered,
      drawing: drawing && can_draw,
      // people go on drawing until they stop
      keepDrawing: true,
      onDrawingChange: setDrawing,
      drawingLabel: active_label ? { text: active_label, color: (color_by === 'label' && label_color(active_label)) || colors[draw_group?.id] } : null,
      onRegionCreate: can_draw ? create : undefined,
      onRegionChange: (id, changes) => update(id, Object.fromEntries(REGION_FIELDS.filter(key => key in changes).map(key => [key, changes[key]]))),
      onRegionDelete: id => remove(id),
      onRegionDuplicate: can_draw ? duplicate : undefined,
      onRegionCopy: copySelected,
      onRegionPaste: paste,
      onRegionToggle: user?.is_logged ? id => {
        const a = find(id);
        if (!a) return;
        if (ticks.has(id)) ticks.remove([id]);
        else if (is_saved_id(id)) ticks.add([{ input, annotation: a, frame: frame.size, set_name: group_of(a.group)?.name }]);
      } : undefined,
      onRegionEdit: editLabel,
      onRegionLabelKey: digit => pickLabel(label_keys.keys[digit - 1]),
      canUndo: store.can_undo,
      canRedo: store.can_redo,
      onUndo: store.undoLast,
      onRedo: store.redoLast,
      focusRegion: focus,
      ...(media === 'image' ? { onImageSize: setImageSize } : { onImageSize: setImageSize, onMedia: setPlaying, onMarkingChange: setMarking, pageKeys: true }),
    },
  };
};
