// The image viewer in QA-Board: compares an image of a run with the same image of its reference run, or with another
// image of the run (e.g. its ground truth) or of its reference run.
// It maps runs, their files and the site's image servers to the viewer's props (src/image-viewer/README.md).
import { useContext, useEffect, useRef, useState } from 'react';
import { Tag } from '@blueprintjs/core';
import { useQueries, useQueryClient } from '@tanstack/react-query';
import { create, useStore } from 'zustand';

import { ImageViewer } from '../../image-viewer';
import { compareTag } from '../../image-viewer/compareWith';
import { run_view } from '../runView';
import { errorMessage, http, isAbort } from '../../api/http';
import { track } from '../../telemetry/analytics';
import { useComparisonStore, useLabels, usePage, useSides } from '../../comparison/useComparison';
import { useInputBuckets, useServerReadsFolders, useSiteConfig, useUser } from '../../hooks/server';
import { resolved_selection, set_base } from '../../comparison/references';
import { updateSelected } from '../../routing/selection';
import { usePrefsStore } from '../../stores/prefs';
import { setRunsLayout, useContactSheet } from '../../layouts/layout';
import { at_most } from '../../utils/atMost';
import { is_same_data, same_pixels_only } from '../../utils/sameData';
import { doneAgainInPlace, STALE_WARNING } from '../../utils/attempts';
import { ImageViewerOutside } from './outside';
import { run_image_urls } from './utils';
import { asked_file, asked_images } from './askedView';
import {
  candidatesGroup, COMPARE_SCOPES, comparedChoice, compareCandidates, INPUT, inputChoice, notReadCandidate, parse_reference_file, REFERENCE,
  reference_file, resolve_reference_file, useComparedStore, useNewPageKey,
} from './compareWith';
import { useAnnotationLayers } from './annotationLayers';
import { regionProviders, regions_on_image } from './regionProviders';
import { OWN_LAYERS, changeLayerChoices, useLayerChoices, useLayersOfLink } from './layerChoices';
import { filters_of, is_layer_on, layers_words, logged_layers, missing_layers, shown_groups, with_choice, with_filters } from './runLayers';
import { nb_pairs_with, regionsQuery, sizeKey } from './regionSearch';
import { useRegionSetStore } from './regionSetStore';
import { DiffSizeFilter, describeDiffSize, useDiffSize } from './DiffSize';
import { useLoggedBoxes } from '../media/loggedBoxes';
import { differenceProviders, RegionsTriage } from './RegionsTriage';
import { input_page_of } from '../../inputs/runInput';
import { goToRun } from '../../routing/currentRun';
import { ref as run_ref } from '../../publicIds';
import './image-viewer-theme.css';


// An image of a run, served by the site's IIIF image server, else as browsers decode it (run_image_urls)
const runImage = (output, path, manifest, image_servers, label, color) => {
  const { iiif, url, href, file, levelsFromValues } = run_image_urls(output.output_dir_url, path, manifest, image_servers);
  return {
    iiif,
    url,
    // raws a site's own image server renders: no levels from their values, which show another image
    ...(levelsFromValues ? {} : { levelsFromValues }),
    label,
    // which file it is: the viewer says it when it also shows another one
    name: path,
    color: color?.hex,
    textColor: color?.text,
    href,
    // for the server's pixel values
    file,
  };
};

// What the image is compared with: the same image in the reference run...
const referenceImage = ({ output_ref, path_ref, manifests, image_servers, label = 'reference', color }) => {
  const available = !!output_ref && !output_ref.deleted && !!output_ref.output_dir_url && manifests?.reference?.[path_ref] !== undefined;
  return available ? { ...runImage(output_ref, path_ref, manifests.reference, image_servers, label, color), detail: 'The same file in the reference run' } : null;
};

// ...and the same image in the other references shown together (`others`, from the run's card): they keep their tile
// while their runs load, or when they don't have the file, so that the tiles don't move when the data comes.
// `shown`: the sides before it, with their file's metadata: an identical file says so in its name, e.g. "release = ref"
export const otherReferenceImage = ({ other, path, image_servers, shown }) => {
  const { label, color, output, manifest } = other;
  const placeholder = fields => ({ label, color: color?.hex, textColor: color?.text, ...fields });
  if (other.error) return { image: placeholder({ missing: `Can't load ${label}: ${other.error}` }) };
  if (other.loading) return { image: placeholder({ loading: true }) };
  if (!output) return { image: placeholder({ missing: `No run of ${label} matches this one` }) };
  if (output.deleted || !output.output_dir_url) return { image: placeholder({ missing: `The run of ${label} was deleted` }) };
  if (manifest === undefined) return { image: placeholder({ loading: true }) };
  const path_other = reference_path(path, manifest);
  if (path_other === null) return { image: placeholder({ missing: `No ${path.split('/').pop()} in ${label}` }) };
  const meta = manifest[path_other];
  const same = shown.find(side => is_same_data(path, side.meta, meta));
  return {
    image: runImage(output, path_other, manifest, image_servers, same ? `${label} = ${same.label}` : label, color),
    meta,
  };
};

// The file of a reference to compare with: the same path, or for PNGs their TIFF or BMP version, so that projects that
// changed formats still compare with older references (like the run's card does for the reference)
const reference_path = (path, manifest) => {
  if (manifest?.[path] !== undefined) return path;
  if (!path.endsWith('.png')) return null;
  return [path.replace(/\.png$/i, '.tiff'), path.replace(/\.png$/, '.bmp')].find(candidate => manifest?.[candidate] !== undefined) ?? null;
};

// ...or another image, picked in the viewer's "vs" menu: of the run, e.g. its ground truth, or of the reference runs shown.
// The run's input comes first. When QA-Board can't read it (`not_read`: on the machines that run only, a bucket that
// isn't connected), the menu says so.
// `references`: [{ id, label, color, output, path, manifest }], path: the file the viewer shows of theirs already
// => candidates, with `output` and `path`: the run and the file they are
export const otherImages = ({ output_new, path, manifests, image_servers, input, not_read, labels, references }) => {
  const own_input = !input ? notReadCandidate(not_read) : [{
    id: INPUT,
    image: runImage({ output_dir_url: input.dir_url }, input.name, null, image_servers, 'input'),
    group: 'Suggested',
    detail: `The run's input: ${input.name}`,
    title: input.file,
  }];
  const files_of = ({ id, label, color, output, path: shown, manifest, is_new = false }) => !output || output.deleted || !output.output_dir_url ? []
    : compareCandidates(shown, manifest, image_servers).map(({ path: other, suggested, reason }) => ({
      id: is_new ? other : reference_file(id, other),
      label: other,
      source: { id, label, color: color?.hex, textColor: color?.text },
      image: runImage(output, other, manifest, image_servers, other),
      group: candidatesGroup(suggested, label),
      detail: reason,
      output,
      path: other,
    }));
  return [
    ...own_input,
    ...files_of({ id: 'new', label: labels.new, color: labels.colors.new, output: output_new, path, manifest: manifests?.new, is_new: true }),
    // a run compared with itself has the same files
    ...references.filter(({ output }) => output?.id !== output_new.id).flatMap(files_of),
  ];
};
// What was picked for every run, when this run's reference doesn't have it: the menu and the viewer say so
export const missingFile = (compared, references) => {
  const file = parse_reference_file(compared);
  if (!file) return [];
  const reference = references.find(({ id }) => id === file.side);
  if (!reference) return [{ id: compared, label: file.path, group: 'Not shown', unavailable: true, loading: false, detail: "It's from a reference that isn't shown" }];
  const { id, label, color, output, manifest, loading } = reference;
  return [{
    id: compared,
    label: file.path,
    source: { id, label, color: color?.hex, textColor: color?.text },
    group: candidatesGroup(false, label),
    unavailable: true,
    loading: !!loading || (!!output && !output.deleted && !!output.output_dir_url && manifest === undefined),
    detail: output ? `Not in this run of ${label}` : `No run of ${label} matches this one`,
  }];
};

// The image's own values (e.g. 16-bit, raw...), read by the server, as binary: the viewer asks for tiles of 64x64, and
// a patch of 256x256 to guess the sensor of the analysis panel
const TYPED_ARRAYS = {
  uint8: Uint8Array, int8: Int8Array, uint16: Uint16Array, int16: Int16Array,
  uint32: Uint32Array, int32: Int32Array, float32: Float32Array, float64: Float64Array,
};
const getPixels = async (image, { x, y, w, h }, { signal }) => {
  const { data, headers } = await http.get('/api/v1/output/image/pixels', {
    params: { image_url: image.file, x, y, w, h, format: 'binary' },
    responseType: 'arraybuffer',
    signal,
  });
  const [height, width, channels = 1] = headers.get('X-Pixels-Shape').split(',').map(Number);
  const TypedArray = TYPED_ARRAYS[headers.get('X-Pixels-Dtype')] ?? Float64Array;
  return { data: new TypedArray(data), width, height, channels, mode: headers.get('X-Pixels-Mode') ?? undefined, sensor: sensorOf(headers.get('X-Pixels-Sensor')) };
};

// Binary answers: an error's body is JSON ({ error }) all the same, for users to read why
const binaryGet = async (url, params, responseType, signal) => {
  try {
    return await http.get(url, { params, responseType, signal });
  } catch (error) {
    const body = error?.response?.data;
    if (body instanceof ArrayBuffer || body instanceof Blob) {
      const text = body instanceof Blob ? await body.text() : new TextDecoder().decode(body);
      let message = null;
      try {
        message = JSON.parse(text)?.error;
      } catch {
        // not JSON: the status says it
      }
      if (typeof message === 'string' && message) throw new Error(message, { cause: error });
    }
    throw error;
  }
};
// Tiles the server computes from the images' own values (backend/backend/api/value_tiles.py): the display
// adjustments' tone, as a PNG, and the difference of two images, as log codes (image-viewer/serverTiles.js): in each
// cell the largest of its pixels, or their RMS or mean (`aggregation`). 'max' is what servers answer without being
// asked, so we don't ask: a server from before the aggregations ignores the parameter and answers the largest.
const getLevelsTile = async (image, { scale, x, y, tone }, { signal }) => {
  const { data } = await binaryGet('/api/v1/output/image/levels-tile', { image_url: image.file, scale, x, y, ...tone }, 'blob', signal);
  return createImageBitmap(data);
};
const inflate = async data => new Uint8Array(await new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate'))).arrayBuffer());
export const diffTileParams = (image, other, { scale, x, y, aggregation }) => ({
  image_url: image.file, image_url_ref: other.file, scale, x, y,
  ...(aggregation && aggregation !== 'max' ? { aggregation } : {}),
});
const getDiffTile = async (image, other, tile, { signal }) => {
  const { data, headers } = await binaryGet('/api/v1/output/image/diff-tile', diffTileParams(image, other, tile), 'arraybuffer', signal);
  const [height, width] = headers.get('X-Tile-Shape').split(',').map(Number);
  return { width, height, codes: await inflate(data) };
};

// The analysis of an image's own values over a region, computed by the server over all its pixels
// (backend/backend/image_analysis.py): the viewer doesn't read them all
const layoutParams = layout => layout.kind === 'channels'
  ? { layout: 'channels', count: layout.count }
  : { layout: 'cfa', period: layout.period, cells: layout.cells.join(','), plane: layout.plane };
const levelParams = ({ black, white }) => ({ ...(black != null ? { black } : {}), ...(white != null ? { white } : {}) });
const getImageAnalysis = async (image, { region, layout, ...levels }, { signal }) => {
  try {
    const { data } = await http.get('/api/v1/output/image/analysis', {
      params: { image_url: image.file, ...region, ...layoutParams(layout), ...levelParams(levels) },
      signal,
    });
    return data;
  } catch (error) {
    // a server without it: the viewer reads the pixels
    if (error?.response?.status === 404) return null;
    throw error;
  }
};

// The pixels of a region in a range of values: a mask, downsampled to about maxPixels cells
const getImageHighlight = async (image, { region, layout, lo, hi, shown, maxPixels }, { signal }) => {
  const { data, headers } = await http.get('/api/v1/output/image/highlight', {
    params: { image_url: image.file, ...region, ...layoutParams(layout), lo, hi, shown: shown.map(Number).join(','), max_pixels: maxPixels },
    responseType: 'arraybuffer',
    signal,
  });
  const [h, w] = headers.get('X-Mask-Shape').split(',').map(Number);
  const [x, y] = headers.get('X-Mask-Region').split(',').map(Number);
  const bytes = new Uint8Array(data);
  return {
    x, y, w, h,
    scale: Number(headers.get('X-Mask-Scale')),
    inside: bytes.subarray(0, w * h),
    outside: bytes.subarray(w * h, 2 * w * h),
    selected: Number(headers.get('X-Mask-Selected')),
    total: Number(headers.get('X-Mask-Total')),
  };
};

// What the image's reader on the server says about its sensor (backend/backend/sensor.py), for the viewer's analysis
export const sensorOf = header => {
  if (!header) return undefined;
  let info;
  try {
    info = JSON.parse(header);
  } catch {
    return undefined;
  }
  const crop = info.crop && { x: info.crop.x, y: info.crop.y, fullWidth: info.crop.full_width, fullHeight: info.crop.full_height };
  return {
    cfa: info.cfa ?? undefined,
    bitDepth: info.bit_depth ?? undefined,
    blackLevel: info.black_level ?? undefined,
    whiteLevel: info.white_level ?? undefined,
    mono: info.mono ?? undefined,
    crop: crop ?? undefined,
    source: "the file's metadata, from the server's image reader",
    fields: info.fields,
  };
};

// Display adjustments are shared by the viewers of the same visualization, so that the runs stay comparable.
// They're not saved: they're only a way to look.
const useAdjustmentsStore = create(set => ({
  by_path: {},
  set: (path, adjustments) => set(state => ({ by_path: { ...state.by_path, [path]: adjustments } })),
}));

// Which image shows first, and the blind test, are the same for every viewer of the page: swapping or flipping one
// swaps them all, so that it's clear what we're looking at. During a blind test, each viewer shows its images in a
// random order (from the test's seed and the viewer), called A and B, until users reveal them.
const usePageComparisonStore = create(set => ({
  swapped: false,
  // with several references shown together: the one shown alone in single mode, 'new' or the reference's id: the same
  // in every viewer of the page, wherever its tab is
  shown: null,
  setShown: shown => set({ shown }),
  // { seed, swapped: when it started, revealed }
  blind: null,
  swap: () => set(state => ({ swapped: !state.swapped })),
  blindTest: action => set(state => {
    if (action === 'start') return { blind: { seed: Math.floor(Math.random() * 2 ** 31), swapped: state.swapped, revealed: false } };
    if (action === 'reveal') return state.blind ? { blind: { ...state.blind, revealed: true } } : {};
    // the end: new first again
    return { blind: null, swapped: false };
  }),
}));

// Heads or tails, the same for a seed and a key (FNV-1a, then mixed)
export const coin = (seed, key) => {
  let h = (2166136261 ^ seed) >>> 0;
  for (let i = 0; i < key.length; i++) h = Math.imul(h ^ key.charCodeAt(i), 16777619);
  h ^= h >>> 15;
  h = Math.imul(h, 2246822507);
  h ^= h >>> 13;
  return (h & 1) === 1;
};

// The page, for the searches: the commits, batches... it compares
const usePageKey = () => usePage()?.key ?? window.location.pathname;

// The server reads the images' values and compares them for signed-in users only
const SIGN_IN_VALUES = "Sign in (in the sidebar) to read the images' own values: raw, 16-bit…";
const SIGN_IN_SEARCH = 'Sign in (in the sidebar) to find where the images differ';

// The layers over the image (runLayers.js), and the searches for regions, picked one at a time. What searches find is shared by the page
// (regionSearch.js): a search for all the runs fills each viewer.
// `size`: the image's, once it's known: where the input's regions are on it. `asked`: the run's `view.images.annotations`
// Returns { layers, sets, shown, onShownChange, groups, filters, onFiltersChange, reset, reset_text }
const useRunLayers = (context, signed_in, onDiffSizeChange, size, asked) => {
  const queryClient = useQueryClient();
  const { project, output_new } = context;
  const choices = useLayerChoices(project);
  const of_link = useLayersOfLink();
  const annotations = useAnnotationLayers(context, asked);
  const providers = regionProviders().filter(provider => !provider.auto);
  const available = provider => !provider.available || provider.available(context);
  const finders = providers.filter(provider => !provider.regions && provider.find && available(provider));
  // what's found, without searching: only when users pick the set
  const found = useQueries({ queries: finders.map(provider => ({ ...regionsQuery(provider, context), enabled: false })) });
  const load = provider => queryClient.fetchQuery(regionsQuery(provider, context, 'high')).catch(() => {});
  const placed = (provider, regions) => regions_on_image(provider, regions, output_new, size) ?? [];

  const layers = logged_layers(context);
  const sets = [];
  for (const provider of providers) {
    const i = finders.indexOf(provider);
    const label = typeof provider.label === 'function' ? provider.label(context) : provider.label;
    if (provider.regions) {
      const regions = available(provider) ? placed(provider, provider.regions(context)) : [];
      if (regions.length) layers.push({ id: provider.id, section: 'This run', label, description: provider.description, color: undefined, regions, by_default: false, focus: true });
      continue;
    }
    if (i === -1) continue;
    const { data, error, fetchStatus } = found[i];
    const problem = error && !isAbort(error) ? errorMessage(error) : undefined;
    const sized = provider.sized && onDiffSizeChange;
    sets.push({
      id: provider.id, label, description: provider.description, section: provider.section, overview: provider.overview, difference: !!provider.diff_type,
      empty: sized && context.diff_size ? `No difference of that size (${describeDiffSize(context.diff_size)})` : provider.empty,
      settings: sized ? <DiffSizeFilter size={context.diff_size} onChange={onDiffSizeChange} /> : undefined,
      regions: data,
      loading: fetchStatus === 'fetching',
      error: !signed_in ? SIGN_IN_SEARCH : problem,
      load: signed_in ? () => load(provider) : undefined,
    });
  }
  layers.push(...annotations.layers.map(({ provider: _provider, ...layer }, i) => ({ ...layer, regions: annotations.on_image(annotations.layers[i], output_new, size) })));
  const failed = annotations.failed.map(source => ({ ...source, section: 'Annotations', error: `${source.error}. Check it to ask again` }));
  // the regions the settings give show when there's nothing about the run itself
  const about_the_run = layers.some(layer => layer.by_default && layer.regions?.length);
  // what shows by default is what people look for: hidden, the viewer says it
  const listed = layers.map(layer => ({ ...layer, expected: layer.by_default, ...(layer.id === 'presets' ? { by_default: !about_the_run } : {}) }));
  const all = [...listed, ...missing_layers(listed, choices, asked), ...failed];
  return {
    layers: all,
    sets,
    shown: all.filter(layer => is_layer_on(layer, choices)).map(layer => layer.id),
    groups: shown_groups(choices),
    onShownChange: (_, change) => {
      const retried = failed.find(layer => change.layers.includes(layer.id));
      if (retried) return retried.retry();
      changeLayerChoices(project, latest => with_choice(latest, all, change));
    },
    filters: filters_of(choices),
    onFiltersChange: filters => changeLayerChoices(project, latest => with_filters(latest, filters)),
    reset: of_link || Object.keys(choices).length ? () => changeLayerChoices(project, () => null) : undefined,
    reset_text: of_link ? OWN_LAYERS : undefined,
  };
};

const no_others = [];

const ImageViewerForRuns = ({
  output_new,
  output_ref,
  // the other references shown together with the reference: [{ key, label, color, output, manifest, loading }]
  others = no_others,
  path,
  path_ref = path,
  manifests,
  label,
  // what to call the new and reference images, e.g. their milestones' names (useLabels)
  labels: labels_,
  style,
  fullscreen,
  // the visual controls, see ../controls.js
  image_mode,
  image_diff,
  diff,
  // false: users turned off what runs ask to show
  run_views,
  onControlsChange,
  // the regions the run logged with the image, e.g. a detector's boxes (../media/): shown outlined. boxes_ref: the
  // reference's, with its image. By default those it logged on this very image (loggedBoxes.js)
  boxes: given_boxes,
  boxes_ref: given_boxes_ref,
  // pages about one run (../../simulation/): all the tools always show, and the values and the size are under the images
  one_run = false,
}) => {
  const own_boxes = useLoggedBoxes(given_boxes ? undefined : output_new, path, manifests?.new);
  const own_boxes_ref = useLoggedBoxes(given_boxes_ref || output_ref?.id === output_new.id ? undefined : output_ref, path_ref, manifests?.reference);
  const boxes = given_boxes ?? own_boxes, boxes_ref = given_boxes_ref ?? own_boxes_ref;
  const labels = useLabels(labels_);
  const outside = useContext(ImageViewerOutside);
  // What the run asks for its images (its `view.images`, askedView.js): the comparison mode, the analysis panel, what
  // to compare with and how the difference shows. It's where the viewer starts: what people pick wins.
  const asked = asked_images(run_views !== false ? run_view(output_new).images : null);
  const { mode: asked_mode, analysis: asked_analysis } = asked;
  // the panel's view is a preference shared by the viewers: this viewer keeps its own when the run asked for one
  const [own_analysis, setOwnAnalysis] = useState(asked_analysis);
  const { image_servers } = useSiteConfig();
  const pixel_values = usePrefsStore(state => state.imagePixelValues);
  const setPixelValues = usePrefsStore(state => state.setImagePixelValues);
  const analysis = usePrefsStore(state => state.imageAnalysis);
  const setAnalysis = usePrefsStore(state => state.setImageAnalysis);
  const analysis_values = usePrefsStore(state => state.imageAnalysisValues);
  const setAnalysisValues = usePrefsStore(state => state.setImageAnalysisValues);
  // what users said of the sensor of the project's raw images
  const project = usePage()?.project;
  // Usage analytics: each feature once per viewer, so that holding a key doesn't send hundreds of events
  const used_features = useRef(new Set());
  const use = feature => {
    if (used_features.current.has(feature)) return;
    used_features.current.add(feature);
    track('image_viewer_use', { feature }, { project_id: project });
  };
  const sensor = usePrefsStore(state => state.imageSensor[project]);
  const setSensor = usePrefsStore(state => state.setImageSensor);
  const adjustments = useAdjustmentsStore(state => state.by_path[path]);
  const setAdjustments = useAdjustmentsStore(state => state.set);

  // Without onControlsChange (e.g. in History's previews), each viewer has its own mode
  const [local_mode, setLocalMode] = useState(undefined);
  const [local_diff, setLocalDiff] = useState(undefined);
  // `diff` is how the URL said "difference mode" before there were modes
  // A target shows in the difference: a run that asks for one opens on it
  const mode = (onControlsChange ? image_mode : local_mode) ?? (diff ? 'difference' : asked_mode ?? (asked.as === 'target' ? 'difference' : 'side-by-side'));
  const diff_settings = (onControlsChange ? image_diff : local_diff) ?? asked.diff;

  const image = runImage(output_new, path, manifests?.new, image_servers, labels.new, labels.colors.new);
  // Identical files: we show one. When a run is compared with itself it's obvious, else we say it.
  const identical = is_same_data(path, manifests?.new?.[path], manifests?.reference?.[path_ref]);
  const same_data = identical && output_ref?.id !== output_new.id;
  const pixels_only = same_data && same_pixels_only(path, manifests?.new?.[path], manifests?.reference?.[path_ref]);
  const together = others.length > 0;
  const reference_image = referenceImage({ output_ref, path_ref, manifests, image_servers, label: labels.reference, color: labels.colors.reference });
  const reference = identical ? null : reference_image;
  const has_reference = together ? !!reference_image : !!reference;
  // With other references shown together: the references in the order of their rows, each in its tile after the new
  // image. They keep their tile whatever happens (identical, missing, loading), so that the images keep their place.
  // Who is shown, in which order, and which is the anchor (the others are compared with it) are the page's sides
  // (useComparison().sides). Without a comparison (e.g. History's previews): the reference, then the others given.
  const page_sides = useSides();
  const comparison_store = useComparisonStore();
  const sides = [];
  if (together) {
    const tabs = page_sides
      ? page_sides.filter(side => !side.is_new).map(side => side.is_compared
        ? { id: side.id, index: side.index, label: labels.reference, primary: true, is_anchor: side.is_base }
        : { id: side.id, index: side.index, label: side.label, other: others.find(other => other.key === side.key) }
      ).filter(tab => tab.primary || tab.other)
      : [{ id: 'reference', label: labels.reference, primary: true }, ...others.map(other => ({ id: other.id ?? other.key, label: other.label, other }))];
    const shown_sides = [{ label: labels.new, meta: manifests?.new?.[path] }];
    for (const tab of tabs) {
      let side_image, meta;
      if (!tab.primary) {
        const of_other = otherReferenceImage({ other: tab.other, path, image_servers, shown: shown_sides });
        side_image = of_other.image;
        meta = of_other.meta;
      } else if (reference_image) {
        meta = manifests?.reference?.[path_ref];
        const same = shown_sides.find(side => is_same_data(path, side.meta, meta));
        side_image = same ? { ...reference_image, label: `${labels.reference} = ${same.label}` } : reference_image;
      } else {
        side_image = {
          label: labels.reference, color: labels.colors.reference?.hex, textColor: labels.colors.reference?.text,
          missing: output_ref ? `No ${path.split('/').pop()} in ${labels.reference}` : `No run of ${labels.reference} matches this one`,
        };
      }
      sides.push({ ...tab, image: side_image });
      if (meta) shown_sides.push({ label: tab.label, meta });
    }
  }
  // the images' places in the viewer: new, then the references. The anchor is new unless a reference is.
  const anchor = 1 + sides.findIndex(side => side.is_anchor);
  const side_ids = ['new', ...sides.map(side => side.id)];
  // clicking an image's name makes it the anchor, like its row's ⚓ in the header does
  const selectSide = index => {
    // one reference: the anchor is this viewer's (an image next to them), not the page's
    const comparison = comparison_store.getState();
    if (!together || !page_sides || !comparison) return;
    const key = index === 0 ? 'new' : sides[index - 1]?.index;
    if (key !== undefined) updateSelected(set_base(resolved_selection(comparison), key));
  };
  const show_details = usePrefsStore(state => state.imageDetails);
  const setShowDetails = usePrefsStore(state => state.setImageDetails);
  const contact_sheet = useContactSheet();
  const page_shown = usePageComparisonStore(state => state.shown);
  const setPageShown = usePageComparisonStore(state => state.setShown);
  const reads_folders = useServerReadsFolders();
  const input_buckets = useInputBuckets(project, output_new?.test_input_database);
  const { input, not_read } = inputChoice(output_new, image_servers, undefined, { reads_folders, buckets: input_buckets });
  // the references shown, whose files can be picked too
  const primary = { label: labels.reference, color: labels.colors.reference, output: output_ref, path: path_ref, manifest: manifests?.reference };
  const references = together
    ? sides.map(({ id, other }) => other ? { ...other, id, path: reference_path(path, other.manifest) ?? path } : { ...primary, id })
    : [{ ...primary, id: REFERENCE }];
  const candidates = otherImages({ output_new, path, manifests, image_servers, input, not_read, labels, references });
  const compared_entry = useComparedStore(state => state.by_path[path]);
  const compared_page = useNewPageKey();
  // what was picked in the page, else what the run asks for: a file, or its input
  const asked_compared = asked.file ? { file: asked_file(asked.file, path, !!input), as: asked.as } : null;
  const { compared: chosen_compared, as: chosen_as, alone, from_run } = comparedChoice(compared_entry, output_new.id, compared_page, asked_compared);
  // where there is room, images are added one by one, next to those compared: the one picked isn't one more
  const can_add = !!outside && !together;
  const [added, setAdded] = useState([]);
  const compared_as = can_add && chosen_as === 'beside' ? 'image' : chosen_as;
  const compared = resolve_reference_file(chosen_compared, references.map(({ id }) => id), together ? sides.find(side => side.primary)?.id : REFERENCE);
  const setCompared = useComparedStore(state => state.set);
  const setComparedAs = useComparedStore(state => state.setAs);
  const compare_scope = useComparedStore(state => state.scope);
  const setCompareScope = useComparedStore(state => state.setScope);
  // when the run has it: else the viewer says so, and shows the reference
  const picked = candidates.find(candidate => candidate.id === compared && !candidate.unavailable) ?? null;
  // As the target, it replaces nothing: the image and its reference are both compared with it (the viewer's
  // comparedAs, which needs a reference). The pair compared stays the image and its reference, for all that follows.
  const is_target = !!picked && compared_as === 'target' && !!(together ? sides[0]?.image : reference);
  const other = is_target ? null : picked;
  // with the reference, or the references, it's one more image: not one users can make the page's anchor
  const is_beside = !!other && (together || (compared_as === 'beside' && !!reference));
  // ...and what compares two images (where they differ...) still compares new with the reference
  const instead = is_beside ? null : other;
  const compare_with = [
    ...candidates.map(candidate => together && candidate.image ? { ...candidate, image: { ...candidate.image, canAnchor: false } } : candidate),
    ...(compared !== null && !picked ? missingFile(compared, references) : []),
  ];
  if (is_beside) side_ids.push(...(together ? [] : [REFERENCE]), 'other');
  // by their place: flipping through the images goes through them too
  if (added.length > 0) side_ids.push('added-1', 'added-2', 'added-3');
  const manifest_of_other = other?.output && (other.source.id === 'new' ? manifests?.new : references.find(({ id }) => id === other.source.id)?.manifest);
  const same_as_other = !!manifest_of_other && is_same_data(path, manifests?.new?.[path], manifest_of_other[other.path]);
  const signed_in = useUser().is_logged;
  // the regions where the images differ: of the image and the other image of the run, or its reference
  const [diff_size, setDiffSize] = useDiffSize();
  const names = { new: labels?.new ?? 'new', reference: labels?.reference ?? 'reference' };
  // project: what QA-Board's annotation groups are seen from. The input is in its own folder: the server compares the files of two folders
  const shared_context = { output_new, path, diff_size, boxes, names, colors: { new: labels.colors.new?.hex, reference: labels.colors.reference?.hex }, project };
  const region_context = instead?.id === INPUT
    ? { ...shared_context, output_ref: { id: INPUT, output_dir_url: input.dir_url }, path_ref: input.name }
    : instead
    ? { ...shared_context, output_ref: instead.output, path_ref: instead.path }
    : { ...shared_context, output_ref: has_reference ? output_ref : null, path_ref, boxes_ref: reference_image ? boxes_ref : undefined };
  const [image_size, setImageSize] = useState(null);
  const { layers, sets: region_sets, shown: shown_layers, groups: shown_namespaces, onShownChange: onShownLayersChange, filters: layer_filters, onFiltersChange: onLayerFiltersChange, reset: resetLayers, reset_text } = useRunLayers(region_context, signed_in, setDiffSize, image_size?.path === path ? image_size : null, asked.annotations);
  const page = usePageKey();
  const chosen = useRegionSetStore(state => state.by_path[path]);
  const setChosen = useRegionSetStore(state => state.set);
  const setRegionSet = id => setChosen(path, id, page);
  // searches are opt-in on each page
  const region_set = chosen?.page === page ? chosen.id : null;
  // another size of differences: the set shown searches again
  const size_key = JSON.stringify(sizeKey(diff_size));
  const shown_set = region_sets.find(set => set.id === region_set);
  const searchAgain = shown_set?.settings && !shown_set.regions && !shown_set.loading ? shown_set.load : null;
  useEffect(() => {
    searchAgain?.();
    // oxlint-disable-next-line react/exhaustive-deps -- when the size changes, not when the set is reloaded
  }, [size_key]);
  const page_swapped = usePageComparisonStore(state => state.swapped);
  const page_blind = usePageComparisonStore(state => state.blind);
  const swapPage = usePageComparisonStore(state => state.swap);
  const blindTestPage = usePageComparisonStore(state => state.blindTest);
  // during a blind test, this viewer's images in a random order
  const shuffled = !!page_blind && coin(page_blind.seed, `${output_new.id} ${path}`);
  // what shows first when the test started is A
  const blind_test = page_blind ? { a: page_blind.swapped !== shuffled ? 'B' : 'A', revealed: page_blind.revealed } : null;

  // Where the images differ, for all the runs of the page: from the viewers of the page's runs
  const nb_pairs = useStore(comparison_store, comparison => nb_pairs_with(comparison, output_new.id));
  const [triage, setTriage] = useState(null);
  const comparing = differenceProviders()[0];
  const input_page = input_page_of(output_new, project);
  const input_actions = input_page ? [{
    id: 'input', icon: 'draw-rectangle', label: input_page.text, title: input_page.title,
    onClick: () => {
      if (document.fullscreenElement) document.exitFullscreen?.();
      input_page.open();
    },
  }] : [];
  const region_actions = signed_in && has_reference && !instead && comparing && nb_pairs > 1 ? [{
    id: 'all-runs',
    icon: 'search',
    label: `Where they differ, in all ${nb_pairs} runs…`,
    title: 'Compare the images of every run of the page with their reference, and rank the runs by how much they differ',
    onClick: () => {
      // the dialog shows over the page
      if (document.fullscreenElement) document.exitFullscreen?.();
      const is_automatic = region_set?.startsWith?.('auto-');
      setTriage(is_automatic ? region_set : comparing.id);
    },
  }] : [];
  const showRun = id => {
    setRegionSet(triage);
    setTriage(null);
    const found = comparison_store.getState()?.new_batch?.outputs?.[id];
    if (found) goToRun(run_ref(found));
  };

  const reference_shown = instead ? (instead.output?.id !== output_new.id ? instead.output : null) : has_reference ? output_ref : null;
  const stale_ref = !!reference_shown && doneAgainInPlace(reference_shown);
  const maybe_stale = doneAgainInPlace(output_new) ? 'This run' : (stale_ref ? 'The reference run' : null);

  const staleTag = whose => <Tag minimal icon="warning-sign" intent="warning" title={`${whose} ${STALE_WARNING}`}>may be stale</Tag>;
  // with the tools outside, above each image it's about
  const each_stale = !!outside && !together && has_reference;
  const with_note = (shown, stale, whose) => each_stale && stale && shown ? { ...shown, note: staleTag(whose) } : shown;

  return <ImageViewer
    className="qaboard-image-viewer"
    style={{ width: fullscreen ? '100%' : at_most(style?.width), maxWidth: '100%' }}
    image={with_note(image, doneAgainInPlace(output_new), 'This run')}
    reference={together ? sides[0].image : with_note(reference, doneAgainInPlace(output_ref), 'The reference run')}
    more={sides.slice(1).map(side => side.image)}
    // the page's, else the viewer's own (an image next to new and the reference)
    anchor={together ? anchor : undefined}
    onAnchorChange={value => { use('anchor'); selectSide(value); }}
    shown={side_ids.includes(page_shown) ? side_ids.indexOf(page_shown) : anchor}
    onShownChange={value => setPageShown(side_ids[value])}
    details={show_details}
    onDetailsChange={setShowDetails}
    compact={contact_sheet && !fullscreen}
    onCompactChange={on => setRunsLayout(on ? 'sheet' : 'cards')}
    // many viewers on a page: their tools show on hover
    quietToolbar={!one_run}
    valuesBelow={one_run}
    outside={outside}
    showAnalysis={outside?.showAnalysis}
    onShowAnalysisChange={outside?.onShowAnalysisChange}
    compareWith={compare_with}
    compared={compared}
    onComparedChange={value => { use('compare'); setCompared(path, output_new.id, value, compared_page); }}
    maxImages={can_add ? 4 : null}
    withoutReference={outside?.withoutReference}
    onWithoutReferenceChange={can_add ? outside.onWithoutReferenceChange : undefined}
    added={added}
    onAddedChange={setAdded}
    comparedAs={compared_as}
    onComparedAsChange={value => { use('compare-target'); setComparedAs(path, output_new.id, value, compared_page); }}
    compareScopes={COMPARE_SCOPES}
    compareScope={compare_scope}
    onCompareScopeChange={setCompareScope}
    comparedNote={alone ? 'this run' : from_run && picked ? "the test's view" : undefined}
    mode={mode}
    onModeChange={value => onControlsChange ? onControlsChange({ image_mode: value, diff: undefined }) : setLocalMode(value)}
    diff={diff_settings}
    onDiffChange={value => onControlsChange ? onControlsChange({ image_diff: value }) : setLocalDiff(value)}
    adjustments={adjustments}
    onAdjustmentsChange={value => { const is_colormap = value?.falseColor !== adjustments?.falseColor; use(is_colormap ? 'colormap' : 'adjustments'); setAdjustments(path, value); }}
    pixelValues={pixel_values}
    onPixelValuesChange={setPixelValues}
    analysis={own_analysis ?? analysis}
    onAnalysisChange={value => { if (own_analysis) setOwnAnalysis(value); setAnalysis(value); }}
    defaultShowAnalysis={!!asked_analysis}
    analysisValues={analysis_values}
    onAnalysisValuesChange={setAnalysisValues}
    sensor={sensor}
    onSensorChange={value => setSensor(project, value)}
    sensorRemembered="for the project, in this browser"
    // the same input's images are synced, e.g. the other runs', or the other visualizations of a run
    syncKey={output_new.test_input_path ?? null}
    layers={layers}
    shownLayers={shown_layers}
    onShownLayersChange={(ids, change) => { use('layers'); onShownLayersChange(ids, change); }}
    layerGroupsKept={shown_namespaces}
    onLayersReset={resetLayers}
    layersResetText={reset_text}
    layersText={layers_words(layers, shown_layers)}
    layerFilters={layer_filters}
    onLayerFiltersChange={filters => { use('layers'); onLayerFiltersChange(filters); }}
    regionSets={region_sets}
    onImageSize={size => setImageSize({ ...size, path })}
    regionSet={region_set}
    onRegionSetChange={value => { if (value) use('region'); setRegionSet(value); }}
    regionActions={[...input_actions, ...region_actions]}
    swapped={page_swapped !== shuffled}
    onSwappedChange={swapPage}
    blindTest={blind_test}
    onBlindTestChange={blindTestPage}
    getPixels={signed_in ? getPixels : undefined}
    getImageAnalysis={signed_in ? getImageAnalysis : undefined}
    getImageHighlight={signed_in ? getImageHighlight : undefined}
    getLevelsTile={signed_in ? getLevelsTile : undefined}
    getDiffTile={signed_in ? getDiffTile : undefined}
    imageValuesUnavailable={signed_in ? undefined : SIGN_IN_VALUES}
    onUse={use}
    // (a number: other values, like "none", are for the viewers of documents)
    maxHeight={!fullscreen && typeof style?.maxHeight === 'number' ? style.maxHeight : height => height - (fullscreen ? 120 : 260)}
    notice={<>
      {label && <span className="qaboard-image-viewer-label">{label}</span>}
      {/* no tooltips: they wouldn't show in full screen */}
      {same_data && !other && !together && (pixels_only
        ? <Tag minimal icon="duplicate" title="Same pixels as the reference, but the files differ (e.g. their metadata): bit-accuracy checks report a difference">same pixels as the reference</Tag>
        : <Tag minimal icon="duplicate" title="The new and reference files have the same hash. What the runs found on them can differ">same image as the reference</Tag>)}
      {same_as_other && <Tag minimal icon="duplicate" title={`${path} and ${compareTag(other)} have the same hash`}>same data as {other.source.id === 'new' ? '' : `${other.source.label}'s `}{other.path.split('/').pop()}</Tag>}
      {/* runs done again in place keep their paths: the browser, the viewer and the image server cache images by path */}
      {maybe_stale && !each_stale && staleTag(maybe_stale)}
      {triage && <RegionsTriage path={path} path_ref={path_ref} provider={triage} onProviderChange={setTriage} onShow={showRun} onClose={() => setTriage(null)} />}
    </>}
  />;
};

export default ImageViewerForRuns;
