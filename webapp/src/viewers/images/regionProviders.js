// Where the image viewer's regions of interest come from.
//
// A provider gives a set of regions for an image of a run:
//   {
//     id: 'presets',
//     label: 'Presets',
//     description: 'shown on hover',
//     // Regions known right away, e.g. from the run's metadata: an array, or null when it has none for this image
//     regions: context => [{ x, y, w, h, label?, color?, imageWidth?, imageHeight? }] | null,
//     // ...or regions found on demand, when users pick the set, e.g. by a server. The signal aborts when users stop
//     // the search.
//     find: async (context, { signal }) => [...regions],
//     // Whether to offer it for this image (by default, always)
//     available: context => boolean,
//     // What the viewer says when there are none, e.g. "No difference found" (by default "No regions")
//     empty: 'No difference found',
//     // Optional: its section in the regions menu (by default "Regions of interest"). `auto`: `find` runs as soon as
//     // the viewer shows, not when users pick the set (for cheap ones: the regions button says how many there are).
//     // `overview`: picking the set shows the whole image with its regions outlined, not the first region.
//     // `on_input`: its regions are in the input's pixels: who shows them places them on the run's image, with regions_on_image.
//     // `key(context)`: what its regions depend on, if not the image pair, `staleTime`: when to find them again.
//     section: 'Annotations', auto: true, overview: true,
//   }
// `label` can be a function of the context.
// context: { output_new, output_ref, path, path_ref, diff_size, boxes, boxes_ref, names }, diff_size: the size of the differences users look for,
// { min, max } in pixels (either can be null), for the providers that compare the images. Regions are in the pixels of the image shown, or of an image of
// size imageWidth x imageHeight, e.g. the input's: the viewer scales them. boxes: the regions logged with the image. A region's `value` (optional) says how
// interesting it is, e.g. how much the images differ there: searches over all the runs of a page rank runs with it.
// Results of `find` are kept by the page (regionSearch.js), for every viewer of the same files.
//
// Sites can add theirs, e.g. the regions of the test charts from an internal API, with registerRegionProvider()
// before the viewers show:
//   registerRegionProvider({
//     id: 'charts',
//     label: 'Test charts',
//     find: async ({ output_new }, { signal }) => (await http.get('/charts/api/rois', { params: { input: output_new.test_input_path }, signal })).data,
//   })
import { http } from '../../api/http';
import { colorAt } from '../../image-viewer/colormaps';
import { is_time_region, run_view } from '../runView';
import { place_on_image } from './regionPlacement';
import { is_box, labels_text } from '../../utils/runArea';
import { LABEL_COLORS, colorIndex } from '../media/media';
import { resetAfterEachTest } from '../../testState';
import { inputs_path } from '../../inputs/api';
import { group_owner } from '../../inputs/annotations';


// The presets of the input (in its metadata), and of the configurations: `roi`, or `view.images.roi` (../runView.js).
// Those of sounds are for the audio viewer
export const presetRegions = output => {
  const regions = run_view(output).images.roi.filter(roi => !is_time_region(roi));
  // they are given in the coordinates of the input, which may not have the size of the images shown
  const { width, height } = output.test_input_metadata ?? {};
  const seen = new Set();
  return regions
    .map(({ image_width, image_height, ...roi }) => ({
      ...roi,
      imageWidth: image_width ?? roi.imageWidth ?? width,
      imageHeight: image_height ?? roi.imageHeight ?? height,
    }))
    .filter(roi => {
      const key = [roi.x, roi.y, roi.w, roi.h, roi.label].join(' ');
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
};

const presets = {
  id: 'presets',
  label: 'Presets',
  description: "The regions of the input's metadata (roi), and of the configurations",
  on_input: true,
  regions: ({ output_new }) => {
    const regions = presetRegions(output_new);
    return regions.length > 0 ? regions : null;
  },
};

// The regions the run logged with the image (run.log() in Python, ../media/), e.g. a detector's boxes: shown first,
// outlined on the whole image. The viewer draws a set over every image it shows: with the reference's image, its boxes
// are a set of their own (boxes_ref), and the labels say whose they are. `names`: { new, reference }
const logged = {
  id: 'logged',
  label: ({ boxes_ref, output_ref, names }) => boxes_ref?.length || output_ref ? `Boxes of ${names?.new ?? 'new'}` : 'Logged with the image',
  description: 'The boxes the run logged with this image, drawn over every image shown',
  overview: true,
  available: ({ boxes }) => !!boxes?.length,
  regions: ({ boxes }) => boxes?.length ? boxes : null,
};
const logged_ref = {
  id: 'logged-ref',
  label: ({ names }) => `Boxes of ${names?.reference ?? 'reference'}`,
  description: "The boxes the reference run logged with its image, drawn over every image shown",
  overview: true,
  available: ({ boxes_ref }) => !!boxes_ref?.length,
  regions: ({ boxes_ref }) => boxes_ref?.length ? boxes_ref : null,
};


// How the server measures each difference, for labels
const FORMATS = {
  yiq: value => `${(100 * value).toFixed(1)}%`,
  ssim: value => `1−SSIM ${value.toFixed(2)}`,
  ciede2000: value => `ΔE ${value.toFixed(1)}`,
};
export const formatDifference = (diff_type, value) => (FORMATS[diff_type] ?? (v => v.toFixed(2)))(value);

// A region where the server found the images differ: { x, y, w, h, value, diff, spot }, diff relative to the largest
// (1), spot: the difference itself, the region adds context around it
export const differenceToRegion = diff_type => ({ x, y, w, h, value, diff, spot }, index) => {
  const amount = Math.max(0, Math.min(1, diff));
  const [red, green, blue] = colorAt('inferno', 1 - amount);
  return {
    x, y, w, h,
    label: `#${index + 1} · ${formatDifference(diff_type, value)}${spot ? ` · ${spot.w}×${spot.h} px` : ''}`,
    color: `rgb(${red}, ${green}, ${blue})`,
    value,
  };
};

// The server compares the full images, and finds where they differ most
const autoRegions = (diff_type, label, description) => ({
  id: `auto-${diff_type}`,
  diff_type,
  label,
  description,
  empty: 'No difference found',
  available: ({ output_ref }) => !!output_ref && !output_ref.deleted && !!output_ref.output_dir_url,
  // it finds the differences of the size users look for (context.diff_size)
  sized: true,
  find: async ({ output_new, output_ref, path, path_ref, diff_size }, { signal }) => {
    const { data } = await http.post('/api/v1/output/image/diff', {
      output_dir_url_new: output_new.output_dir_url,
      output_dir_url_ref: output_ref.output_dir_url,
      path,
      path_ref: path_ref ?? path,
      diff_type,
      count: 20,
      min_size: diff_size?.min ?? null,
      max_size: diff_size?.max ?? null,
    }, { signal });
    return (data ?? []).map(differenceToRegion(diff_type));
  },
});

// QA-Board's own annotations of the run's input (docs/rfcs/input-facts.md): the sets seen from the project, read-only
// here (they're drawn and edited in the Inputs viewer: each region links there). On the run's input and its outputs:
// they're in the input's pixels, scaled to the images shown. Runs say their input's public id (`test_input_public_id`).
// Only asked for when the input has some that the user sees (`annotated_inputs` in the context, QaboardImageViewer.jsx: their
// public ids, null when there are too many to list): else every viewer of every run would ask for nothing.
export const QABOARD_ANNOTATIONS = 'qaboard';
const qaboard_annotations = {
  id: 'annotations-qaboard',
  source: QABOARD_ANNOTATIONS,
  label: 'QA-Board annotations',
  group_noun: 'set',
  description: "The annotations of the run's input in QA-Board's sets. Draw and edit them in the Inputs page's viewer",
  section: 'Annotations',
  noun: 'annotations',
  on_input: true,
  auto: true,
  overview: true,
  staleTime: 60 * 1000,
  empty: 'No QA-Board annotations of this input',
  // older servers don't say the input's public id
  available: ({ output_new, annotated_inputs }) => !output_new.deleted && !!output_new.test_input_public_id
    && (annotated_inputs === null || !!annotated_inputs?.has(output_new.test_input_public_id)),
  key: ({ output_new, project }) => [output_new.test_input_public_id, project ?? null],
  find: async ({ output_new, project }, { signal }) => {
    const input_id = output_new.test_input_public_id;
    try {
      const { data } = await http.get(`/api/v1/inputs/${input_id}/facts`, { params: { project: project ?? undefined }, signal });
      return qaboardAnnotationsToRegions(data, { project, input_id });
    } catch (error) {
      // a server without facts, or the input isn't seen from this project: none
      if (error?.response?.status === 404) return { groups: [], regions: [] };
      throw error;
    }
  },
};

// What the viewer draws of an annotation's region, by its type: boxes. null for a type this version doesn't know, and for facts
// about the whole input
const drawn_region = region => {
  switch (region?.type ?? 'bbox') {
    case 'bbox': return is_box(region) ? { x: region.x, y: region.y, w: region.w, h: region.h } : null;
    default: return null;
  }
};

// {facts, sets} (GET /inputs/<id>/facts) as {groups, regions}: the sets with boxes on the input, shown unless users hid
// them (in the Inputs viewer too), each region linking to the input in the Inputs page.
// Boxes are in the input's pixels: their own size, else the input's (`image_width`, `image_height` of the answer).
// Without either they aren't drawn: the image shown may be any size. A box's labels: its key, then its value's.
export const qaboardAnnotationsToRegions = ({ facts = [], sets = [], image_width, image_height } = {}, { project, input_id } = {}) => {
  const boxes = facts.filter(f => drawn_region(f?.region))
    .map(f => ({ ...f, ...f.region, group: f.set_id, labels: [f.key, ...(f.value?.labels ?? [])].filter(Boolean), note: f.value?.note }))
    .filter(a => (a.image_width && a.image_height) || (image_width && image_height));
  const counts = {};
  for (const a of boxes) counts[a.group] = (counts[a.group] ?? 0) + 1;
  // the user's own first
  const annotated = sets.filter(set => counts[set.id] > 0).sort((a, b) => !!b.mine - !!a.mine);
  const colors = groupColors(annotated);
  const href = project && input_id !== undefined && input_id !== null ? inputs_path(project, { input: input_id }) : undefined;
  const by_id = Object.fromEntries(annotated.map(set => [set.id, set]));
  return {
    groups: annotated.map(set => ({
      id: set.id,
      label: set.name,
      detail: set.kind === 'personal' ? 'only you' : group_owner(set) ? `by ${group_owner(set)}` : undefined,
      mine: !!set.mine,
      count: counts[set.id],
      color: colors[set.id],
      shown: true,
      url: href,
    })),
    regions: boxes.filter(a => by_id[a.group]).map(a => ({
      id: a.id,
      public_id: a.public_id,
      group: a.group,
      x: a.x, y: a.y, w: a.w, h: a.h,
      imageWidth: a.image_width ?? image_width,
      imageHeight: a.image_height ?? image_height,
      label: a.labels.join(', ') || by_id[a.group].name,
      tags: a.labels.length ? a.labels : undefined,
      fields: a.note ? { note: a.note } : undefined,
      color: colors[a.group],
      detail: by_id[a.group].name,
      href,
      hrefLabel: href ? 'Edit in Inputs' : undefined,
    })),
  };
};

// The annotations a run says it used (`data.annotations`), as it used them: no need to ask the server
const used_annotations = output => (Array.isArray(output?.data?.annotations) ? output.data.annotations : []).filter(a => drawn_region(a?.region));
export const USED_GROUP = 'used';

// QA-Board's annotations for a run: those it used first, as a group of their own, then the sets' (`found`, undefined until the
// server answers). By default a run shows those it used, and the sets its `view` asks for (`asked`, askedView.js). A run that used
// none and asks for nothing shows the sets, like the Inputs viewer.
// Where someone redrew the box since, both say it: the set's is where it is now, not what the run used.
export const run_annotations = (found, output, asked) => {
  const used = used_annotations(output);
  const says = used.length > 0 || Array.isArray(asked);
  if (!says) return found;
  const names = new Set((asked || []).map(({ set }) => set));
  const now = new Map((found?.regions ?? []).flatMap(region => [[String(region.id), region], [String(region.public_id), region]]));
  const same = (a, b) => ['x', 'y', 'w', 'h'].every(key => a[key] === b[key]);
  const color = LABEL_COLORS[colorIndex(USED_GROUP)];
  // the sets' regions by the annotation the run used: 'same' isn't drawn twice
  const since = new Map();
  const regions = used.map(({ id, set, labels, region }) => {
    const current = now.get(String(id));
    const redrawn = !!current && !same(current, region);
    if (current) since.set(current, redrawn ? 'redrawn' : 'same');
    const label = labels_text({ labels }) || set || 'Annotation';
    return {
      id: `${USED_GROUP}:${id}`,
      group: USED_GROUP,
      ...drawn_region(region),
      imageWidth: region.image_width,
      imageHeight: region.image_height,
      label: redrawn ? `${label} (redrawn since)` : label,
      tags: labels?.length ? labels : undefined,
      detail: redrawn ? 'As this run used it: someone redrew it since' : set,
      color,
      href: current?.href,
      hrefLabel: current?.hrefLabel,
    };
  });
  const groups = (found?.groups ?? []).map(group => ({ ...group, shown: names.has(group.label) }));
  return {
    groups: used.length ? [{ id: USED_GROUP, label: 'Used by this run', count: used.length, color, shown: true }, ...groups] : groups,
    regions: [...regions, ...(found?.regions ?? []).filter(region => since.get(region) !== 'same')
      .map(region => since.has(region) ? { ...region, label: `${region.label} (now)` } : region)],
  };
};
// Whether a run's images open on its annotations: when it used some, or asks for sets, unless it asks for none
export const opens_on_annotations = (output, asked) => asked !== false && (Array.isArray(asked) || used_annotations(output).length > 0);

const providers = [
  logged,
  logged_ref,
  presets,
  autoRegions('yiq', 'Where they differ: perceptual', 'The server compares the full images by perceived color difference (YIQ, like the viewer\'s), pixel by pixel, and finds where they differ most'),
  autoRegions('ssim', 'Where they differ: structure (SSIM)', 'The server compares the full images by structural similarity (SSIM), about 1000 pixels wide, and finds where they differ most'),
  autoRegions('ciede2000', 'Where they differ: ΔE 2000', 'The server compares the full images by CIEDE2000 color difference, about 1000 pixels wide, and finds where they differ most'),
  qaboard_annotations,
];


// The absolute path of the run's input, or null (e.g. pipelines, inputs relative to the working directory)
export const inputPath = output => {
  const { test_input_database: database, test_input_path: path } = output ?? {};
  if (!database?.startsWith('/') || !path || path === 'PIPELINE') return null;
  return `${database.replace(/\/+$/, '')}/${path.replace(/^\/+/, '')}`;
};

// The annotations people made on the run's input in another app, from the site's sources
// (backend/backend/annotations.py): read-only, in groups, e.g. the app's workspaces. Fetched as soon as the viewer
// shows (the server keeps them a few minutes, and runs of the same input share them): the regions button says how many
// there are. They're in the input's pixels: scaled to the images shown, whatever their size.
// source: { id, label, description, group_noun } (site config's annotation_sources)
export const annotationProvider = ({ id, label, description, group_noun }) => ({
  id: `annotations-${id}`,
  source: id,
  label,
  // what its groups are, e.g. "workspace"
  group_noun: group_noun ?? 'group',
  description: description ?? `The annotations of the run's input in ${label}`,
  section: 'Annotations',
  noun: 'annotations',
  on_input: true,
  auto: true,
  overview: true,
  staleTime: 5 * 60 * 1000,
  empty: `No annotations of this input in ${label}`,
  available: ({ output_new }) => !output_new.deleted && !!inputPath(output_new),
  key: ({ output_new }) => [inputPath(output_new)],
  find: async ({ output_new }, { signal }) => {
    const { data } = await http.get(`/api/v1/output/image/annotations/${encodeURIComponent(id)}`, {
      params: { path: inputPath(output_new) },
      signal,
    });
    // the input's size: the viewer scales the annotations to the images shown, e.g. downscaled outputs
    const metadata = output_new.test_input_metadata ?? {};
    const width = data?.width ?? metadata.width;
    const height = data?.height ?? metadata.height;
    return annotationsToRegions(data, label, width && height ? { imageWidth: width, imageHeight: height } : {});
  },
});

// Outlines of the groups, distinct on an image, and the same on most images: from a hash of the group, else the next
// (the colors of the labels of logged boxes, media/media.js)
export const groupColors = groups => {
  const used = new Set();
  return Object.fromEntries(groups.map(({ id }) => {
    let i = colorIndex(id);
    for (let tries = 0; used.has(i) && tries < LABEL_COLORS.length; tries++) i = (i + 1) % LABEL_COLORS.length;
    used.add(i);
    return [id, LABEL_COLORS[i]];
  }));
};

// { groups, annotations } (from the server) as { groups, regions } (for the viewer). Groups get a color, their count,
// and the user's first (mine), then the largest
export const annotationsToRegions = ({ groups = [], annotations = [] }, source_label, size = {}) => {
  const counts = {};
  for (const a of annotations) counts[a.group] = (counts[a.group] ?? 0) + 1;
  const sorted = [...groups].sort((a, b) => (b.mine === true) - (a.mine === true) || (counts[b.id] ?? 0) - (counts[a.id] ?? 0));
  const colors = groupColors(sorted);
  const group_of = Object.fromEntries(sorted.map(group => [group.id, group]));
  return {
    groups: sorted.map(group => ({ ...group, count: counts[group.id] ?? 0, color: colors[group.id] })),
    regions: annotations.map(({ id, group, x, y, w, h, label, tags, fields, url }) => ({
      id, group, x, y, w, h, label, tags, fields, ...size,
      color: colors[group],
      detail: group_of[group]?.label,
      href: url,
      hrefLabel: `Open in ${source_label}`,
    })),
  };
};

// The groups users see: what they picked, else those shown by default (QA-Board's), else theirs
export const isGroupShown = (group, choices) => choices?.[group.id] ?? group.shown ?? !!group.mine;

// A provider's regions on the run's image: `size` is the image's, null when it isn't known (regionPlacement.js)
export const regions_on_image = (provider, regions, output, size) => provider.on_input ? place_on_image(regions, output, size) : regions;

export const registerRegionProvider = provider => {
  const index = providers.findIndex(p => p.id === provider.id);
  if (index === -1) providers.push(provider);
  else providers[index] = provider;
};

export const regionProviders = () => providers;

// tests' providers don't outlive them
const defaults = [...providers];
resetAfterEachTest(() => providers.splice(0, Infinity, ...defaults));
