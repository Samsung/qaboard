// Compares an image with a reference: side by side, with a wipe, one at a time (single), or as their difference.
// With more images (`more`), each shows in a tile, compared with the anchor: see tiles.jsx.
// See README.md for the props.
import { useEffect, useEffectEvent, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';

import { Comparison, touchFirst } from './comparison';
import { CompareLine, ComparePanel, useDistances } from './comparePanel';
import { formatDistance, formatSize, gridLayout, hasSource, nextShown, addedColor, otherColor, sizesDiffer, tileColor, tileName } from './grid';
import { Tile } from './tiles';
import { compareTag, CompareWithMenu, IMAGE_ALONE, ImageName, normalizeComparedAs, pickedImage } from './compareWith';
import { describeAdjustments, filterPrimitives, normalizeAdjustments, changedAdjustments, toneOf } from './adjustments';
import { DEFAULT_DIFF, normalizeDiff } from './metrics';
import { NO_FILTERS, coloredLayers, hiddenRegions, layerRegions } from './layers';
import { clipRegion, regionAsYaml } from './regions';
import { NUDGE, copyRect, nudgeRect, regionFrame, sameRect } from './regionEditing';
import { RegionEditor, useHeld } from './regionEditor';
import { imageSurface } from './surface';
import { DEFAULT_MODE, MODES } from './modes';
import { imageColors, imageKey, normalizeImage } from './sources';
import { PixelTiles } from './pixelTiles';
import { ALL_CHANNELS, CLIPPED, formatShare, histogram } from './histogram';
import { ANALYSES, normalizeAnalysis } from './analysis';
import { AnalysisPanel, SensorTool } from './analysisPanel';
import { normalizeSensorSetting } from './imageAnalysis';
import { ExportMenu, copied } from './exportMenu';
import { Placeholder } from './placeholder';
import { Crosshair, DiffLayer, GuideLine, HighlightLayer, ImageHighlightLayer, Minimap, PixelValues, RegionOutlines } from './overlays';
import { AdjustmentsPanel, DiffLegend, DiffSettings, Readout, HiddenRegions, LayersMenu, RegionDetails, RegionsMenu, RegionsPage, RegionsStrip, Shortcuts, ValuesBadge, ValuesPanel, useEightBitDisplay } from './panels';
import { DiffValuesLayer, LevelsLayer, levelsCandidates, NumericDifferenceLayer } from './serverLayers';
import { Button, FilterPrimitive, Icon, OwnIcons, Popover, Segmented, Spinner, useControllable } from './ui';
import { drawView } from './viewPicture';
import './image-viewer.css';

const GAP = 4;
const NO_LAYERS = [];
const NO_REGIONS = [];
// the layers' regions, among the lists of regions users step through
const LAYERS = Symbol('layers');
const ZOOM_STEP = 1.5;
// With quietToolbar: the tools that show only when the pointer is over the viewer or it has the focus (image-viewer.css).
// Not the ones that say what's on, e.g. a blind test or adjusted colors
const SECONDARY = 'qiv-secondary';
// With valuesBelow, the line under the images (.qiv-footer)
const FOOTER_HEIGHT = 26;
// The keyboard shortcuts work all over the page: they go to the viewer in full screen, else the one whose tools show in the
// app's elements (`outside`: the keys do what those buttons do), else the one under the mouse, else
// the one with the focus, else the one used last if it's in view, else the first in view
const viewers = new Set();
const viewers_with_tools = new Set();
let hovered_viewer = null;
let last_viewer = null;
const in_view = element => {
  // e.g. in the card of a run that isn't shown now
  if (element.closest('[inert]')) return false;
  const rect = element.getBoundingClientRect();
  return rect.width > 0 && rect.bottom > 0 && rect.top < window.innerHeight;
};
const keyboardViewer = () => {
  if (viewers.has(document.fullscreenElement)) return document.fullscreenElement;
  const with_tools = [...viewers_with_tools].find(in_view);
  if (with_tools) return with_tools;
  if (hovered_viewer) return hovered_viewer;
  const focused = [...viewers].find(viewer => viewer.contains(document.activeElement));
  if (focused) return focused;
  if (viewers.has(last_viewer) && in_view(last_viewer)) return last_viewer;
  return [...viewers].filter(in_view).sort((a, b) => a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1)[0] ?? null;
};
// each viewer listens to the keys: they agree on the one that handles a key
const keyboard_viewers = new WeakMap();
const keyboardViewerOf = event => {
  if (!keyboard_viewers.has(event)) keyboard_viewers.set(event, keyboardViewer());
  return keyboard_viewers.get(event);
};

const ANALYSIS_ICONS = Object.fromEntries(ANALYSES.map(a => [a.value, a.icon]));
// What the modes do with more than two images
const N_WAY_TITLES = {
  'side-by-side': 'Every image in its tile (1)',
  wipe: 'Wipe: the baseline against each image, drag a divider (2)',
  single: 'Single: one image at a time, in place. t or a click on the image shows the next, Shift+t the previous, Shift+1 to 9 the image of that number (3)',
  difference: 'Difference: the baseline, and its difference with each image (4)',
};
const N_WAY_MODES = MODES.map(m => ({ ...m, label: m.value === 'side-by-side' ? 'Grid' : m.label, title: N_WAY_TITLES[m.value] }));
// Without `analysis`, the view of the analysis panel users picked last, for the next viewers of the page
let last_analysis;

const clamp = (x, min, max) => Math.min(max, Math.max(min, x));
const CTRL = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '') ? '⌘' : 'Ctrl';
const NUDGE_KEYS = new Set(Object.keys(NUDGE));
const MODIFIERS = new Set(['Shift', 'Control', 'Alt', 'Meta', 'AltGraph', 'CapsLock']);
// Ctrl+C is for the text people selected
const isTextSelected = () => {
  const selection = window.getSelection?.();
  return !!selection && !selection.isCollapsed && selection.toString() !== '';
};
// The letter or the digit of a key, wherever keyboards write others there, e.g. Cyrillic letters, or the French digits' row
const plainKey = event => {
  if (/^[a-z0-9]$/i.test(event.key)) return event.key.toLowerCase();
  const code = /^(?:Key([A-Z])|Digit([0-9]))$/.exec(event.code ?? '');
  return code && !event.shiftKey && event.key.length === 1 ? (code[1] ?? code[2]).toLowerCase() : event.key.toLowerCase();
};

// the toolbars of the page stay in view
const DEFAULT_MAX_HEIGHT = window_height => window_height - 160;
const ANALYSIS_BELOW = { histogram: 'Histogram below', profiles: 'Profiles below', stats: 'Statistics below' };

// One state for several layers of tiles ({ status, error }: serverLayers.jsx): loading while one is, failed when one
// did, else shown, with the first error. null without any.
const summarizeStates = states => {
  const known = states.filter(state => state && state.status !== 'off');
  if (!known.length) return null;
  // what's on its way first, then what failed (it says the rest shows 8-bit steps)
  const status = ['loading', 'failed', 'shown'].find(value => known.some(state => state.status === value));
  return { status, error: known.map(state => state.error).find(Boolean) ?? null };
};

export const ImageViewer = ({
  image,
  reference: given_reference = null,
  more = [],
  anchor: anchor_prop,
  defaultAnchor = 0,
  onAnchorChange,
  shown: shown_prop,
  defaultShown = 0,
  onShownChange,
  details: details_prop,
  defaultDetails = true,
  onDetailsChange,
  compact = false,
  onCompactChange,
  quietToolbar = false,
  valuesBelow = false,
  // { tools, values, analysis, icons }: elements of the app where the toolbar (in groups, with captions), the values under
  // the pointer and the analysis show, instead of around the images. null: not now, e.g. another viewer of the page has them.
  // `gap`: between the images, for apps that frame them, at least when `evenly`: then the room left at the sides of the
  // images is also between them; `onStageSize(width, height)`: of them all
  outside = null,
  compareWith = [],
  compared: compared_prop,
  defaultCompared = null,
  onComparedChange,
  // Users can also add images of compareWith next to those compared, up to this many in all: the ids of those added
  maxImages = null,
  added: added_prop,
  onAddedChange,
  // Whether the image shows alone, without its reference: with onWithoutReferenceChange, the menu of what it's compared
  // with offers it
  withoutReference = false,
  onWithoutReferenceChange,
  // What the image picked is when there's a reference too: 'image' (it takes the reference's place) or 'target' (the
  // image and its reference are both compared with it: see compareWith.jsx)
  comparedAs: compared_as_prop,
  defaultComparedAs = 'image',
  onComparedAsChange,
  compareScopes = [],
  compareScope: compare_scope_prop,
  onCompareScopeChange,
  comparedNote,
  mode: mode_prop,
  defaultMode = DEFAULT_MODE,
  onModeChange,
  diff: diff_prop,
  defaultDiff = DEFAULT_DIFF,
  onDiffChange,
  adjustments: adjustments_prop,
  defaultAdjustments,
  onAdjustmentsChange,
  pixelValues: pixel_values_prop,
  defaultPixelValues = 'image',
  onPixelValuesChange,
  analysis: analysis_prop,
  defaultAnalysis,
  showAnalysis: show_analysis_prop,
  defaultShowAnalysis = false,
  onShowAnalysisChange,
  onAnalysisChange,
  analysisValues: analysis_values_prop,
  defaultAnalysisValues = 'display',
  onAnalysisValuesChange,
  sensor: sensor_prop,
  defaultSensor,
  onSensorChange,
  sensorRemembered,
  syncKey = null,
  regionSets = [],
  regionSet: region_set_prop,
  defaultRegionSet = null,
  onRegionSetChange,
  regionActions = [],
  // Layers: regions that show together, each layer on or off (layers.js). See README.md.
  layers: given_layers = NO_LAYERS,
  shownLayers: shown_layers_prop,
  defaultShownLayers = NO_LAYERS,
  onShownLayersChange,
  layerGroupsKept,
  onLayersReset,
  layersResetText,
  layersText,
  // the labels and the scores users hide, in all the layers
  layerFilters: layer_filters_prop,
  defaultLayerFilters = NO_FILTERS,
  onLayerFiltersChange,
  // Editable regions (opt-in): drawn, selected, moved and resized on the first image (regionEditor.jsx). See README.md.
  editableRegions,
  selectedRegion: selected_region_prop,
  defaultSelectedRegion = null,
  onRegionSelect,
  hoveredRegion = null,
  onRegionHover,
  drawing: drawing_prop,
  defaultDrawing = false,
  onDrawingChange,
  keepDrawing = false,
  drawingLabel = null,
  onRegionCreate,
  onRegionChange,
  onRegionDelete,
  onRegionDuplicate,
  onRegionCopy,
  onRegionPaste,
  onRegionToggle,
  onRegionEdit,
  onRegionLabelKey,
  renderSelectedRegion,
  focusRegion = null,
  onUndo,
  onRedo,
  canUndo = true,
  canRedo = true,
  onImageSize,
  onImageError,
  swapped: swapped_prop,
  defaultSwapped = false,
  onSwappedChange,
  blindTest: blind_prop,
  onBlindTestChange,
  getPixels,
  // The analysis of the image's own values over a region, and the pixels in a range, computed by the app (e.g. on its
  // server, over all the pixels). Without them, the viewer reads the region with getPixels.
  getImageAnalysis,
  getImageHighlight,
  // Tiles computed by the app from the images' own values (see serverTiles.js, README.md): the display adjustments'
  // tone applied to images with more than 8 bits, and the largest difference of their values for the difference.
  // The viewer shows its own rendering at once, then theirs once they arrive.
  getLevelsTile,
  getDiffTile,
  imageValuesUnavailable,
  // For images drawn from numbers (their `tiles`), whose colors only stand for them: { getDifferenceTile, differenceKey,
  // refused, renderHeader }. The difference is then the app's, of the numbers, or `refused`, why there's none. The tools
  // about colors (adjustments, measures of the difference, analysis) go; renderHeader(...) shows in place of the values
  // under the pointer.
  numeric = null,
  // Told when users use a feature: 'pixel_pin', 'histogram' or 'analysis' (the panel opens). Apps count usage with it.
  onUse,
  // Told the region of the image in view ({ x, y, w, h } in its pixels, with its width and height) once users stop
  // zooming and panning, e.g. for apps that say or save where users look.
  onViewChange,
  maxHeight = DEFAULT_MAX_HEIGHT,
  theme,
  notice,
  toolbarExtra,
  className = '',
  style,
}) => {
  // What the image is compared with: the reference, or one of the app's other images, e.g. another file of the same
  // run (compareWith.jsx). Controlled with onComparedChange, e.g. the same for several viewers, or not.
  const [compared_setting, setCompared] = useControllable(compared_prop, defaultCompared, onComparedChange);
  // Users can ask for the image alone: it's then as if it had no reference, but the menu still has it
  const can_be_alone = !!onWithoutReferenceChange && !!given_reference && more.length === 0;
  const without = can_be_alone && !!withoutReference;
  const reference = without ? null : given_reference;
  const compared_id = without ? null : compared_setting;
  const chosen = compared_id != null ? compareWith.find(candidate => candidate.id === compared_id) ?? null : null;
  const alternative = chosen && !chosen.unavailable ? chosen : null;
  const alternative_name = alternative ? compareTag(alternative) : null;
  // e.g. a file the other viewers' runs have, but not this one's: we show the reference and say it
  const missing = compared_id == null || alternative || chosen?.loading ? null : chosen ? compareTag(chosen) : compared_id;
  const reference_name = normalizeImage(given_reference)?.label ?? 'reference';
  // "the reference", or its own name, e.g. "ISP v1": as everywhere else
  const the_reference = reference_name === 'reference' ? 'the reference' : reference_name;
  // All the images compared, in order: the image, its reference, then `more`. With more than two, one is the anchor:
  // the others are compared with it. The image users picked to compare with instead takes the reference's place. Or it
  // shows next to them (`beside`), always so with more than two images: it would hide one, maybe the anchor.
  const [anchor_setting, setAnchor] = useControllable(anchor_prop, defaultAnchor, onAnchorChange);
  const sources = [normalizeImage(image), normalizeImage(reference), ...more.map(normalizeImage)];
  // ...or, as the target, nobody's: the images are all compared with it, e.g. the input they come from. The
  // difference shows how far each is from it, and for two images which is further.
  const [compared_as_setting, setComparedAs] = useControllable(compared_as_prop, defaultComparedAs, onComparedAsChange);
  const compared_as = normalizeComparedAs(compared_as_setting);
  // More of the app's images, that users added next to those, one by one (maxImages: up to how many in all)
  const [added_ids, setAdded] = useControllable(added_prop, [], onAddedChange);
  const added = maxImages ? added_ids.map(id => compareWith.find(candidate => candidate.id === id)).filter(candidate => candidate && !candidate.unavailable && candidate.id !== compared_id) : [];
  const target = alternative && compared_as === 'target' && sources[1] ? pickedImage(alternative) : null;
  const several = sources.filter(Boolean).length > 2;
  const beside = !!alternative && !target && (several || (compared_as === 'beside' && !!sources[1]));
  const compared_images = (!alternative || target ? sources
    : beside ? [...sources, otherColor(pickedImage(alternative))]
    : [sources[0], pickedImage(alternative)]).filter(Boolean);
  const given = [...compared_images, ...added.slice(0, Math.max(0, (maxImages ?? 0) - compared_images.length)).map((candidate, i) => addedColor(pickedImage(candidate), i))];
  // the images aren't all the same file: each says which it is
  const files = (!!alternative && !target) || added.length > 0;
  // more than two: each has its name and its color, also when two of them show alone
  const everything = given.length > 2 ? given.map((entry, index) => ({ ...entry, label: tileName(entry, index), ...(outside?.tileColors?.[index] ?? tileColor(entry, index)) })) : given;
  // Users can look at two of them alone, e.g. from how far apart they are (pair: the images, by their key: they stay
  // the same two when the app reorders the images)
  const [pair, setPair] = useState(null);
  const pair_indexes = pair && everything.length > 2 ? pair.map(key => everything.findIndex(entry => hasSource(entry) && imageKey(entry) === key)) : null;
  const alone = pair_indexes && pair_indexes.every(i => i >= 0) && pair_indexes[0] !== pair_indexes[1] ? pair_indexes : null;
  const list = alone ? alone.map(i => everything[i]) : everything;
  // More than two: each image in its tile, compared with the anchor, by default the first. The viewer's own two panes
  // show the anchor (a) and keep the first of the others (b, hidden: it has its tile like the others), for what
  // compares two images: the values' difference, the analysis.
  const n_way = list.length > 2;
  const anchor_index = n_way && !alone && Number.isInteger(anchor_setting) && hasSource(list[anchor_setting]) ? anchor_setting : 0;
  const others = list.map((other, index) => ({ image: other, index })).filter(other => other.index !== anchor_index);
  const second_index = others.find(other => hasSource(other.image))?.index ?? null;
  const images = {
    a: list[anchor_index] ?? null,
    b: second_index !== null ? list[second_index] : null,
  };
  const comparing = !!images.b;
  const labels = { a: images.a?.label ?? 'new', b: images.b?.label ?? 'reference' };

  const [controller] = useState(() => new Comparison({ syncKey }));
  useEffect(() => () => controller.dispose(), [controller]);
  const snapshot = useSyncExternalStore(controller.subscribe, controller.getSnapshot);

  const [stored_mode, setMode] = useControllable(mode_prop, defaultMode, onModeChange);
  const mode = comparing || n_way ? (MODES.some(m => m.value === stored_mode) ? stored_mode : 'side-by-side') : 'no-reference';
  const [diff_setting, setDiff] = useControllable(diff_prop, defaultDiff, onDiffChange);
  const diff = normalizeDiff(diff_setting);
  // In difference mode, the images show on each side of the difference ('between', new | difference | reference), or not
  const diff_layout = diff_setting?.layout === 'alone' ? 'alone' : 'between';
  const toggleDiffLayout = () => setDiff({ ...diff, layout: diff_layout === 'alone' ? 'between' : 'alone' });
  const [adjustments_setting, setAdjustments] = useControllable(adjustments_prop, defaultAdjustments, onAdjustmentsChange);
  const adjustments = normalizeAdjustments(adjustments_setting);
  // Which values are written on the pixels: the images' own ('image', with getPixels), the displayed ones, or 'off'
  const [values_setting, setValuesSetting] = useControllable(pixel_values_prop, defaultPixelValues, onPixelValuesChange);
  const pixel_source = values_setting === 'off' ? 'off' : numeric ? 'image' : (values_setting === 'display' || !getPixels) ? 'display' : 'image';
  const last_values = useRef('image');
  const [values_drawn, setValuesDrawn] = useState(null);
  const [tiles] = useState(() => new PixelTiles());
  useLayoutEffect(() => tiles.setGetPixels(getPixels));
  useEffect(() => () => tiles.dispose(), [tiles]);
  // The reference first (on the left, or shown in single mode): controlled with onSwappedChange, e.g. for all the viewers
  // of a page, or not
  const [swapped_setting, setSwapped] = useControllable(swapped_prop, defaultSwapped, onSwappedChange);
  // with more than two images, they keep their order
  const swapped = !n_way && swapped_setting;
  // A blind test: the images are called A and B ({ a: 'A' | 'B', revealed }), in a random order. Controlled with
  // blindTest and onBlindTestChange('start' | 'reveal' | 'end'), e.g. for all the viewers of a page, or not.
  const [own_blind, setOwnBlind] = useState(null);
  const blind = n_way ? null : blind_prop !== undefined ? blind_prop : own_blind;
  const blindTest = action => {
    if (blind_prop !== undefined) return onBlindTestChange?.(action);
    if (action === 'start') {
      const coin = Math.random() < 0.5;
      setSwapped(coin);
      setOwnBlind({ a: coin ? 'B' : 'A', revealed: false });
    } else if (action === 'reveal') {
      setOwnBlind(b => b && { ...b, revealed: true });
    } else {
      setOwnBlind(null);
      setSwapped(false);
    }
  };
  const nextBlindStep = () => blindTest(!blind ? 'start' : blind.revealed ? 'end' : 'reveal');
  // What the images are called: new and reference, A and B during a blind test, both once revealed
  const hidden = !!blind && !blind.revealed;
  const other_letter = letter => letter === 'A' ? 'B' : 'A';
  const names = !blind ? labels
    : blind.revealed ? { a: `${labels.a} · ${blind.a}`, b: `${labels.b} · ${other_letter(blind.a)}` }
    : { a: blind.a, b: other_letter(blind.a) };
  const [wipe, setWipe] = useState(0.5);
  const [base, setBase] = useState(10);
  // The analysis panel, under the images: its view ('histogram', 'profiles' or 'stats') is remembered, by the app or for
  // the page, and whether it shows is for each viewer
  const [fullscreen, setFullscreen] = useState(false);
  const [show_analysis_setting, setShowAnalysis] = useControllable(show_analysis_prop, !!defaultShowAnalysis, onShowAnalysisChange);
  // not for the viewers whose tools don't show
  // Outside, the regions have pages in the place of the analysis, 'presets' and 'differences': one or the other. Not in full screen
  const [show_regions_setting, setShowRegions] = useControllable(outside?.showRegions, false, outside?.onShowRegionsChange);
  const show_regions = !!outside?.analysis && !fullscreen && show_regions_setting;
  const show_analysis = show_analysis_setting && !(outside && !outside.analysis) && !show_regions;
  const [analysis_setting, setAnalysisSetting] = useControllable(analysis_prop, defaultAnalysis ?? last_analysis, onAnalysisChange);
  const analysis = normalizeAnalysis(analysis_setting);
  const setAnalysis = value => {
    last_analysis = value;
    setAnalysisSetting(value);
  };
  // Opened by users, the panel comes into view (see useRevealAnalysis)
  const reveal_analysis = useRef(false);
  const toggleAnalysis = () => {
    if (!show_analysis) onUse?.(analysis === 'histogram' ? 'histogram' : 'analysis');
    reveal_analysis.current = !show_analysis;
    if (show_regions) setShowRegions(false);
    setShowAnalysis(!show_analysis);
  };
  // The channels the analysis shows, and the range of values the histogram highlights on the images (with the channels shown)
  const [histogram_channels, setHistogramChannels] = useState(ALL_CHANNELS);
  const [highlight_range, setHighlightRange] = useState(null);
  // What it measures: the displayed values, or the image's own ('image', with getPixels), per channel of its sensor,
  // e.g. R, Gr, Gb, B. What users say of the sensor (its CFA, black level...): controlled to remember it, e.g. per project.
  const [analysis_values, setAnalysisValues] = useControllable(analysis_values_prop, defaultAnalysisValues, onAnalysisValuesChange);
  const analysis_image_values = analysis_values === 'image' && !!getPixels;
  // or the pixels burned to white
  const [clipped, setClipped] = useState(false);
  const highlight = clipped ? CLIPPED
    : show_analysis && analysis === 'histogram' && !analysis_image_values && highlight_range ? { ...highlight_range, channels: histogram_channels } : null;
  // On the image's own values: the range picked on their histogram, and the pixels in it, by image (see highlightMask)
  const [image_range, setImageRange] = useState(null);
  const [image_masks, setImageMasks] = useState(null);
  const [sensor_setting, setSensorSetting] = useControllable(sensor_prop, defaultSensor, onSensorChange);
  const sensor = normalizeSensorSetting(sensor_setting);
  // The row or column hovered on its profile, shown on the images: { axis: 'x' | 'y', value }
  const [guide, setGuide] = useState(null);
  const [diff_error, setDiffError] = useState(null);
  const [message, setMessage] = useState(null);
  // compact: the toolbar shows when users ask for it
  const [chrome, setChrome] = useState(false);
  // The values of every image under the pointer, and how far apart the images are: users can hide them. With two
  // images, it hides the values under the pointer.
  const [details_setting, setDetails] = useControllable(details_prop, defaultDetails, onDetailsChange);
  const show_details = details_setting !== false;
  const diff_canvas = useRef(null);
  // where the images' own values differ, from the app (DiffValuesLayer): the difference draws it (DiffLayer)
  const diff_mask = useRef(null);

  // Layout: as wide as we can, as high as the window allows. The header (toolbar, regions, values) is as wide as we can be.
  const root = useRef(null);
  const header = useRef(null);
  const [available, setAvailable] = useState(0);
  const [header_height, setHeaderHeight] = useState(0);
  const [window_height, setWindowHeight] = useState(() => window.innerHeight);
  useLayoutEffect(() => {
    const element = header.current;
    const measure = () => {
      setAvailable(element.clientWidth);
      setHeaderHeight(element.offsetHeight);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const onResize = () => setWindowHeight(window.innerHeight);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const size_a = snapshot.a.width ? snapshot.a : null;
  const size_b = snapshot.b.width ? snapshot.b : null;
  // The region in view, for onViewChange: when the images have stayed put for a moment, and only when it changed
  const view_width = size_a?.width, view_height = size_a?.height;
  useEffect(() => {
    if (!onViewChange || !view_width) return undefined;
    const size = { width: view_width, height: view_height };
    let timer = null;
    let last = null;
    const settled = () => {
      const region = clipRegion(controller.visibleRegion(), size);
      if (!region) return;
      const view = { x: Math.round(region.x), y: Math.round(region.y), w: Math.round(region.w), h: Math.round(region.h), ...size };
      const key = JSON.stringify(view);
      if (key === last) return;
      last = key;
      onViewChange(view);
    };
    const moved = () => {
      clearTimeout(timer);
      timer = setTimeout(settled, 300);
    };
    moved();
    const stop = controller.onDraw(moved);
    return () => {
      clearTimeout(timer);
      stop();
    };
  }, [controller, onViewChange, view_width, view_height]);
  const placeholder = images.a?.placeholder;
  const main_size = size_a ?? size_b ?? (placeholder?.width && placeholder.height ? placeholder : null);
  const aspect = main_size ? main_size.height / main_size.width : 3 / 4;
  const side_by_side = mode === 'side-by-side';
  const diff_between = !n_way && mode === 'difference' && diff_layout === 'between';
  // With a target, the difference is of each image with it
  const versus = mode === 'difference' && !!target && hasSource(target);
  // The images show apart: side by side, or on each side of their difference
  const apart = side_by_side || diff_between;
  const columns = side_by_side ? 2 : diff_between ? 3 : 1;
  // Full screen: the images take all the room below the header
  useEffect(() => {
    const onChange = () => setFullscreen(!!root.current && document.fullscreenElement === root.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);
  // in full screen, only the viewer shows: its tools are around the images
  const out = fullscreen ? null : outside;
  const min_gap = out?.gap ?? GAP;
  // an app whose tools are elsewhere can put its own page in full screen, with them. It has its own button for it: here only the key does it
  const app_screen = outside?.fullScreen;
  const can_fullscreen = !!app_screen || (typeof document !== 'undefined' && !!document.fullscreenEnabled);
  // On touch screens, one finger scrolls the page, two move the images; in full screen, one moves them
  const [touch_first] = useState(touchFirst);
  const cooperative = touch_first && !fullscreen;
  useEffect(() => controller.setCooperativeGestures(cooperative), [controller, cooperative]);
  // In full screen, the analysis panel shows under the images, without scrolling (it scrolls when it's taller than half
  // the screen). Otherwise the images keep their size: the page scrolls to the panel when users open it, and a cue
  // says it's below while it's out of view.
  const analysis_panel = useRef(null);
  const analysis_height = useHeight(analysis_panel, fullscreen && show_analysis);
  const max_height = Math.max(120, fullscreen
    ? window_height - header_height - (show_analysis ? analysis_height : 0) - 24 - (valuesBelow ? FOOTER_HEIGHT : 0)
    : (typeof maxHeight === 'function' ? maxHeight(window_height) : maxHeight) - (out ? header_height : 0));
  const analysis_seen = useRevealAnalysis(analysis_panel, show_analysis && !fullscreen && !out, reveal_analysis);
  const fit = (columns, rows) => Math.floor(Math.max(0, Math.min(
    (available - (columns - 1) * min_gap) / columns,
    (max_height - (rows - 1) * min_gap) / rows / aspect,
  )));
  // The difference between the images: in a row, or in full screen, under them when the images are larger so
  const stacked = diff_between && fullscreen && fit(2, 2) > fit(3, 1);
  // More than two images: a grid of tiles, the same in every mode but single, so that switching modes moves nothing.
  // compact: in one row, e.g. for a contact sheet where the rows of the page are runs
  // the values of every image show above them: the images take what's left, so that they stay in view
  // (with the tools outside, they're in the header's height)
  const details_height = !fullscreen && !out && show_details && !(compact && !chrome) ? 20 * (list.length + 1) + 32 : 0;
  const grid = n_way ? gridLayout({ count: mode === 'single' ? 1 : list.length, available, maxHeight: Math.max(200, max_height - details_height), aspect, gap: min_gap, columns: compact && !fullscreen ? list.length : null }) : null;
  const slot = index => grid.slot(mode === 'single' ? 0 : index);
  const pane_width = grid ? grid.width : stacked ? fit(2, 2) : fit(columns, 1);
  const pane_height = grid ? grid.height : Math.floor(pane_width * aspect);
  // evenly: the room left is shared between the images and on both sides of them
  const n_columns = stacked ? 2 : columns;
  const gap = min_gap + (out?.evenly && !grid ? Math.max(0, Math.floor((available - n_columns * pane_width - (n_columns - 1) * min_gap) / (n_columns + 1))) : 0);
  const stage_width = grid ? grid.stageWidth : stacked ? 2 * pane_width + gap : columns * pane_width + (columns - 1) * gap;
  const stage_height = grid ? grid.stageHeight : stacked ? 2 * pane_height + gap : pane_height;
  const onStageSize = out?.onStageSize;
  useLayoutEffect(() => {
    if (stage_width > 0) onStageSize?.(stage_width, stage_height);
  }, [stage_width, stage_height, onStageSize]);
  // where the difference is
  const diff_position = !diff_between ? { left: 0, top: 0 }
    : stacked ? { left: Math.round((pane_width + gap) / 2), top: pane_height + gap }
    : { left: pane_width + gap, top: 0 };

  // The images
  useEffect(() => {
    controller.setImage('a', hasSource(images.a) ? images.a : null);
  });
  useEffect(() => {
    controller.setImage('b', comparing ? images.b : null);
  });
  // The tiles follow the anchor through its sync group: without a key from the app, they get their own
  const own_key = `qiv-${useId()}`;
  const tiled = n_way || versus;
  const sync_key = syncKey ?? (tiled ? own_key : null);
  useEffect(() => controller.setSyncKey(sync_key), [controller, sync_key]);
  // ...from the start: else each tile fits its image by itself, rounds its zoom its own way, and isn't compared
  useEffect(() => controller.setClaimsGroup(tiled), [controller, tiled]);

  // Only viewers near the screen follow the others and compute the difference
  const stage = useRef(null);
  const [visible, setVisible] = useState(true);
  useEffect(() => {
    if (typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(([entry]) => {
      controller.setVisible(entry.isIntersecting);
      setVisible(entry.isIntersecting);
    }, { rootMargin: '20% 0px' });
    observer.observe(stage.current);
    return () => observer.disconnect();
  }, [controller]);

  const first = swapped ? 'b' : 'a';
  const second = swapped ? 'a' : 'b';
  // The images the difference compares, to say when their small changes don't show (16-bit, float, raw: see DiffLegend)
  const sizes = { a: size_a, b: size_b };
  const diff_compared = [first, second].map(name => ({ image: images[name], size: sizes[name], name: names[name] }));
  // The difference of the images' own values, from the app: images of the same size
  const diff_values = !n_way && !versus && !!getDiffTile && !!size_a && !!size_b && size_a.width === size_b.width && size_a.height === size_b.height;
  const [diff_values_state, setDiffValuesState] = useState(null);
  const swap = () => setSwapped(!swapped);
  // The toggle (t, the swap button, a click on the image shown alone) never changes the mode: in single mode it shows
  // the other image, else the images swap sides, or the difference its order. With swapped shared by the viewers of a
  // page, they all stay in step.
  const single = mode === 'single';
  const diff_alone = !n_way && mode === 'difference' && diff_layout === 'alone';
  // More than two images: the one that shows alone in single mode. t shows the next one, in any mode: users look at one
  // place and see what changes. From the other modes it goes to Single. The anchor stays the anchor.
  const [shown_setting, setShown] = useControllable(shown_prop, defaultShown, onShownChange);
  const shown_index = n_way && Number.isInteger(shown_setting) && hasSource(list[shown_setting]) ? shown_setting : anchor_index;
  const cycle = step => {
    onUse?.('flip');
    setShown(nextShown(list, shown_index, step));
    if (single) return;
    setMode('single');
    notify('One image at a time, in place: t shows the next, Shift+t the previous, 1 all of them again');
  };
  const flip = n_way ? () => cycle(1) : swap;
  const flip_title = n_way ? (single ? 'Show the next image' : 'Flip through the images one at a time, in place')
    : single ? `Show the ${names[second]} image`
    : versus ? `Swap the sides: ${names[second]} | ${names[first]}`
    : diff_alone ? `Swap the difference: ${names[second]} − ${names[first]}`
    : `Swap the sides: ${names[second]} | ${names[first]}`;
  // Picking the mode shown again: Single flips the images, Difference shows or hides the images on its sides
  const pickMode = value => {
    if (value === mode && value === 'single') flip();
    else if (value === mode && value === 'difference' && !n_way) toggleDiffLayout();
    else setMode(value);
  };

  // Gestures on the difference between the images move them
  const diff_pane = useRef(null);
  useEffect(() => {
    if (!diff_between || !diff_pane.current) return;
    return controller.trackGestures(diff_pane.current);
  }, [controller, diff_between]);

  // Regions of interest: the set shown (controlled with onRegionSetChange, e.g. the same for several viewers, or not),
  // and the region of the set. Sets with `overview` (e.g. annotations) first show the whole image with all their
  // regions outlined: no region is active (index null) until users pick one.
  const [selected_set, setSelectedSet] = useControllable(region_set_prop, defaultRegionSet, onRegionSetChange);
  const active_set = selected_set ? regionSets.find(set => set.id === selected_set) ?? null : null;
  // Layers show whatever the set: together, and under a search
  const layers = useMemo(() => coloredLayers(given_layers), [given_layers]);
  const [shown_layers, setShownLayers] = useControllable(shown_layers_prop, defaultShownLayers, onShownLayersChange);
  const [layer_filters, setLayerFilters] = useControllable(layer_filters_prop, defaultLayerFilters, onLayerFiltersChange);
  const layer_regions = useMemo(() => layerRegions(layers, shown_layers, layer_filters), [layers, shown_layers, layer_filters]);
  const hidden_regions = useMemo(() => hiddenRegions(layers, shown_layers, layer_filters), [layers, shown_layers, layer_filters]);
  const showLayers = (value, { layer, group }) => {
    const ids = group !== undefined ? layers.filter(l => l.group === group).map(l => l.id) : [layer];
    setShownLayers(value ? [...new Set([...shown_layers, ...ids])] : shown_layers.filter(id => !ids.includes(id)), { shown: value, layers: ids, group });
  };
  const showHidden = () => {
    const ids = hidden_regions.flatMap(({ layer }) => layer !== undefined ? [layer] : []);
    if (ids.length) setShownLayers([...shown_layers, ...ids], { shown: true, layers: ids, group: undefined });
    // also those that hide regions of these layers
    if (layer_filters !== NO_FILTERS) setLayerFilters(NO_FILTERS);
  };
  // The region users are on: { list: a set's id or LAYERS, index }, or { list: LAYERS, layer, index } in a layer, which other
  // layers don't move when they come and go. index null: all of them. By default a set's first, and a layer's with `focus` when it's alone
  const [picked, setPicked] = useState(null);
  const first_index = set => set?.overview ? null : 0;
  const only_layer = layer_regions.length > 0 && layer_regions[0].layer === layer_regions.at(-1).layer ? layer_regions[0].layer : null;
  const at = picked && (picked.list === LAYERS || picked.list === selected_set) ? picked
    : active_set ? { list: selected_set, index: first_index(active_set) }
    : { list: LAYERS, layer: only_layer?.id, index: only_layer?.focus ? 0 : null };
  const in_layers = at.list === LAYERS;
  const layer_index = in_layers && at.index !== null ? layer_regions.findIndex(region => region.layer.id === at.layer && region.layer_index === at.index) : -1;
  // the place in the list users step through: the set's when there's one, else the layers'
  const index = active_set ? (in_layers ? null : at.index) : layer_index === -1 ? null : layer_index;
  const listed = active_set ? active_set.regions : layer_regions;
  const active_region = in_layers ? layer_regions[layer_index] ?? null : active_set?.regions?.[at.index] ?? null;
  // the regions are outlined on the images (o): the layers', and the set's over them
  const [outlines, setOutlines] = useState(true);
  const set_regions = active_set?.regions;
  const outlined = useMemo(() => set_regions?.length ? [...layer_regions, ...set_regions] : layer_regions, [layer_regions, set_regions]);
  const outlined_index = in_layers ? (layer_index === -1 ? null : layer_index) : at.index === null ? null : layer_regions.length + at.index;
  const region_key = active_region ? JSON.stringify([active_region.x, active_region.y, active_region.w, active_region.h, active_region.label, in_layers ? at.layer : at.list, at.index]) : null;
  useEffect(() => {
    controller.setRegion(active_region);
    if (active_region) controller.fitRegion(active_region);
    // oxlint-disable-next-line react/exhaustive-deps
  }, [controller, region_key]);
  // the whole image again, also when another viewer picked it
  const had_set = useRef(!!selected_set);
  useEffect(() => {
    if (!selected_set && had_set.current) controller.fit();
    had_set.current = !!selected_set;
  }, [controller, selected_set]);
  useEffect(() => {
    if (active_set && !active_set.regions && !active_set.loading && !active_set.error) active_set.load?.();
  }, [active_set]);
  // Picking the region shown again shows it again, e.g. after zooming elsewhere
  const selectSet = id => {
    const set = regionSets.find(s => s.id === id);
    setSelectedSet(id);
    setPicked(id === null ? null : { list: id, index: first_index(set) });
    if (set?.overview) return controller.fit();
    const first_region = set?.regions?.[0];
    if (first_region) controller.fitRegion(first_region);
  };
  // In the list users step through. null: all the regions, on the whole image
  const selectRegion = next => {
    const region = next === null ? null : listed?.[next];
    setPicked(active_set ? { list: selected_set, index: next } : { list: LAYERS, layer: region?.layer.id, index: region?.layer_index ?? null });
    if (next === null) return controller.fit();
    if (region) controller.fitRegion(region);
  };
  // On the images: the layers' regions, then the set's
  const selectOutlined = next => {
    if (active_set && next >= layer_regions.length) return selectRegion(next - layer_regions.length);
    const region = layer_regions[next];
    setPicked({ list: LAYERS, layer: region.layer.id, index: region.layer_index });
    controller.fitRegion(region);
  };
  const stepRegion = step => {
    const count = listed?.length ?? 0;
    if (count === 0) return;
    selectRegion(index === null ? (step > 0 ? 0 : count - 1) : (index + step + count) % count);
  };

  const notify = text => {
    setMessage(text);
    setTimeout(() => setMessage(m => m === text ? null : m), 2500);
  };

  // Editable regions, on the first image (regionEditor.jsx): with editableRegions, or onRegionCreate to draw new ones.
  // They're in the pixels of their image (imageWidth x imageHeight, else the image shown), like regionSets'.
  const editing = editableRegions !== undefined || !!onRegionCreate;
  const editable_regions = editableRegions ?? NO_REGIONS;
  const [selected_region_setting, setSelectedRegionSetting] = useControllable(selected_region_prop, defaultSelectedRegion, onRegionSelect);
  const selected_region = editable_regions.find(region => region.id === selected_region_setting) ?? null;
  const can_edit = region => !!region && !region.readOnly && !!onRegionChange;
  const [drawing_setting, setDrawingSetting] = useControllable(drawing_prop, defaultDrawing, onDrawingChange);
  const can_draw = !!onRegionCreate;
  const drawing = can_draw && !!drawing_setting;
  // The editor shows on the first image, when it shows (not with more than two images, nor under the difference alone)
  const editor_shown = editing && !n_way && !(mode === 'single' && first !== 'a') && !(mode === 'difference' && diff_layout === 'alone');
  const region_editor = useRef(null);
  const [surface] = useState(() => imageSurface(controller));
  const setDrawing = value => {
    if (value !== drawing) setDrawingSetting(value);
  };
  // Moved with the arrows: shown at once, saved once users stop for a moment (one change, not one per key)
  const [nudged, setNudged] = useState(null);
  const [held_nudge, holdNudge] = useHeld(editable_regions);
  const nudged_ref = useRef(null);
  const nudge_timer = useRef(null);
  const flushNudge = () => {
    clearTimeout(nudge_timer.current);
    const pending = nudged_ref.current;
    nudged_ref.current = null;
    setNudged(null);
    if (!pending) return;
    const region = editable_regions.find(r => r.id === pending.id);
    if (region && sameRect(region, pending.rect)) return;
    if (region) holdNudge(region, pending.rect);
    onRegionChange?.(pending.id, pending.rect, { reason: 'nudge' });
  };
  // A drag (move, resize, draw) starts from the nudged rectangle: the nudge is saved first, never after the drag's change
  const flush_nudge = useRef(flushNudge);
  useLayoutEffect(() => { flush_nudge.current = flushNudge; });
  useEffect(() => () => flush_nudge.current(), []);
  // ...and before anything else happens: another key, a press anywhere, another region selected, e.g. in the app's list
  const is_nudged = !!nudged;
  useEffect(() => {
    if (!is_nudged) return undefined;
    const onOther = event => {
      if (event.type !== 'keydown' || (!NUDGE_KEYS.has(event.key) && !MODIFIERS.has(event.key))) flush_nudge.current();
    };
    window.addEventListener('keydown', onOther, true);
    window.addEventListener('pointerdown', onOther, true);
    return () => {
      window.removeEventListener('keydown', onOther, true);
      window.removeEventListener('pointerdown', onOther, true);
    };
  }, [is_nudged]);
  useEffect(() => () => flush_nudge.current(), [selected_region_setting]);
  const selectEditable = id => {
    if (nudged_ref.current && nudged_ref.current.id !== id) flushNudge();
    setSelectedRegionSetting(id);
  };
  // `resizes`: with Alt, its right and bottom sides move
  const nudge = (key, shift, resizes) => {
    const region = selected_region;
    const current = nudged_ref.current?.id === region.id ? nudged_ref.current.rect : region;
    const rect = nudgeRect(current, key, { shift, resizes }, regionFrame(region, size_a));
    if (!rect) return;
    nudged_ref.current = { id: region.id, rect };
    setNudged(nudged_ref.current);
    clearTimeout(nudge_timer.current);
    nudge_timer.current = setTimeout(() => flush_nudge.current(), 600);
  };
  const createRegion = rect => {
    if (!keepDrawing) setDrawing(false);
    setOutlines(true);
    const id = onRegionCreate?.(rect) ?? null;
    // an app that controls what's selected decides
    if (id !== null && selected_region_prop === undefined) setSelectedRegionSetting(id);
    return id;
  };
  // Another region selected, here or by the app: its outline shows, even when people had hidden them
  const [outlined_region, setOutlinedRegion] = useState(null);
  if (outlined_region !== (selected_region?.id ?? null)) {
    setOutlinedRegion(selected_region?.id ?? null);
    if (selected_region) setOutlines(true);
  }
  const duplicateRegion = () => {
    const region = selected_region;
    // as far on screen whatever the zoom
    const frame = regionFrame(region, size_a);
    const offset = 12 / ((controller.imageTransform('a')?.scale || 1) * frame.sx);
    onRegionDuplicate(region.id, copyRect({ x: region.x, y: region.y, w: region.w, h: region.h }, offset, frame));
  };
  const stepEditable = step => {
    const count = editable_regions.length;
    const at_index = editable_regions.indexOf(selected_region);
    const next = editable_regions[at_index === -1 ? (step > 0 ? 0 : count - 1) : (at_index + step + count) % count];
    selectEditable(next.id);
    controller.revealRegion(next);
  };
  // The app asks to show a region: once the image and the region are there
  const asked_region = focusRegion ? editable_regions.find(region => region.id === focusRegion.id) ?? null : null;
  const focused = useRef(null);
  useEffect(() => {
    if (!asked_region || !size_a || focused.current === focusRegion) return;
    if (controller.focusRegion(asked_region)) focused.current = focusRegion;
  }, [controller, focusRegion, asked_region, size_a]);
  // The size of the first image, for the app, e.g. to make regions in its pixels
  const image_width = size_a?.width ?? null;
  const image_height = size_a?.height ?? null;
  useEffect(() => {
    if (image_width && image_height) onImageSize?.({ width: image_width, height: image_height });
    // oxlint-disable-next-line react/exhaustive-deps -- when the size changes
  }, [image_width, image_height]);
  // ...and why it doesn't show, e.g. for apps that have another version of it
  const image_error = snapshot.a.error;
  useEffect(() => {
    if (image_error) onImageError?.(image_error);
    // oxlint-disable-next-line react/exhaustive-deps -- when it fails
  }, [image_error]);
  // Picking what to compare with. c goes back to the reference, then to the image picked last.
  const [picker_open, setPickerOpen] = useState(false);
  // Where a pick applies, e.g. every run of the page or this one: the app's options ({ value, label, title?, phrase? })
  const [compare_scope, setCompareScope] = useControllable(compare_scope_prop, compareScopes[0]?.value, onCompareScopeChange);
  const scope_phrase = compareScopes.find(option => option.value === compare_scope)?.phrase;
  const last_other = useRef(null);
  const alternative_id = alternative?.id ?? null;
  useEffect(() => {
    if (alternative_id !== null) last_other.current = alternative_id;
  }, [alternative_id]);
  const pickCompared = id => {
    if (id === (without ? IMAGE_ALONE : compared_id ?? null)) return;
    if (id === IMAGE_ALONE) {
      onWithoutReferenceChange(true);
      setCompared(null);
      if (added.length > 0) setAdded([]);
      return notify(`Only ${labels.a}`);
    }
    if (without) onWithoutReferenceChange(false);
    if (id !== null) last_other.current = id;
    setCompared(id);
    const candidate = id !== null ? compareWith.find(c => c.id === id) : null;
    const what = candidate && compared_as === 'target' && reference ? `${compareTag(candidate)} is the target: the images are compared with it`
      : candidate && (several || (compared_as === 'beside' && reference)) ? `Showing ${compareTag(candidate)} too`
      : candidate ? `Comparing with ${compareTag(candidate)}`
      : several ? `Without ${alternative_name ?? 'the other image'} again`
      : given_reference ? `Comparing with ${the_reference} again` : 'The image alone again';
    notify(scope_phrase ? `${what} ${scope_phrase}` : what);
    // the target shows in the difference
    if (candidate && compared_as === 'target' && reference && mode !== 'difference') setMode('difference');
  };
  const pickComparedAs = value => {
    if (value === compared_as) return;
    setComparedAs(value);
    if (!alternative || !reference) return;
    if (value === 'target') {
      notify(`${alternative_name} is the target: the images are compared with it`);
      if (mode !== 'difference') setMode('difference');
    } else notify(value === 'beside' ? `Showing ${alternative_name} too` : `Comparing with ${alternative_name}`);
  };
  const canAdd = maxImages ? given.length < maxImages : false;
  const toggleAdded = id => {
    const tag = compareTag(compareWith.find(candidate => candidate.id === id));
    if (!added.some(candidate => candidate.id === id)) {
      if (!canAdd) return;
      setAdded([...added.map(candidate => candidate.id), id]);
      notify(`Showing ${tag} too`);
    } else {
      setAdded(added.map(candidate => candidate.id).filter(other => other !== id));
      notify(`Without ${tag} again`);
    }
  };
  const toggleCompared = () => {
    if (without || compared_id != null) return pickCompared(null);
    if (compareWith.some(c => c.id === last_other.current && !c.unavailable)) return pickCompared(last_other.current);
    setPickerOpen(true);
  };

  const copyRegion = () => {
    const region = controller.visibleRegion();
    if (!region || !size_a) return;
    copied(() => navigator.clipboard.writeText(regionAsYaml(region, size_a)), 'region in view').then(notify);
  };

  // Clicking a pixel pins it: its values stay while users move the mouse away, e.g. to select them. Clicking the image
  // shown alone shows the other: there, Shift+click pins.
  useLayoutEffect(() => {
    controller.setOnClick((name, event, element) => {
      // editable regions: a click selects the region there, or unselects
      if (editor_shown && name === 'a' && event && region_editor.current?.click(event)) return;
      if (single && !event?.shiftKey) return flip();
      if (event) {
        controller.pin(name, event.clientX, event.clientY, element);
        onUse?.('pixel_pin');
      }
    });
  });

  // ...and on the tiles of the other images
  const onTileClick = (event, tile_controller, element) => {
    if (single && !event?.shiftKey) return flip();
    if (event) {
      // the anchor's viewer keeps the pin, like when users click the anchor: Esc and leaving the viewer undo it
      const point = tile_controller.pointAt('a', event.clientX, event.clientY, element);
      const pinned = controller.getPointer()?.pinned ? controller.getPointer().point : null;
      const same = pinned && point && tile_controller.imagePixel('a', pinned)?.x === tile_controller.imagePixel('a', point)?.x
        && tile_controller.imagePixel('a', pinned)?.y === tile_controller.imagePixel('a', point)?.y;
      if (same || !point || !tile_controller.imagePixel('a', point)) controller.unpin();
      else controller.pinPoint(point);
      onUse?.('pixel_pin');
    }
  };
  // The viewers of the images, by their index: the anchor's is ours, the others' are their tiles'
  const [tile_controllers, setTileControllers] = useState({});
  const registerTile = (index, value) => setTileControllers(previous => (previous[index] ?? null) === value ? previous : { ...previous, [index]: value });
  const controllers = list.map((entry, index) => index === anchor_index ? controller : n_way && hasSource(entry) ? tile_controllers[index] ?? null : null);
  const [wipe_all, setWipeAll] = useState(0.5);
  const pickAnchor = index => {
    setAnchor(index);
    notify(`The other images are compared with ${tileName(list[index], index)}`);
  };

  // Outside, how more than two images compare is a page of the analysis. It opens with the third image
  const [images_tab, setImagesTab] = useState(true);
  const [had_more, setHadMore] = useState(n_way);
  if (had_more !== n_way) {
    setHadMore(n_way);
    setImagesTab(true);
  }
  const images_page = n_way && !!outside?.analysis && !fullscreen && images_tab;
  const was_n_way = useRef(n_way);
  const openImagesPage = useEffectEvent(() => {
    if (!outside?.analysis || was_n_way.current === n_way) return;
    was_n_way.current = n_way;
    if (!n_way) return;
    setShowRegions(false);
    setShowAnalysis(true);
  });
  useEffect(() => openImagesPage(), [n_way]);

  // How much of the images is burned, in the view
  const toggleClipped = () => {
    setClipped(!clipped);
    if (clipped) return;
    const shares = controllers.map((c, i) => {
      // the first two images have the same viewer
      const [viewer, pane] = n_way ? [c, 'a'] : [controller, i === 0 ? 'a' : 'b'];
      const canvas = viewer?.canvas(pane);
      if (!canvas?.width) return null;
      try {
        const { selected, total } = histogram(canvas, CLIPPED);
        return `${n_way ? tileName(list[i], i) : comparing ? names[pane] : 'the view'}: ${selected ? formatShare(selected, total) : 'none'}`;
      } catch {
        return null;
      }
    }).filter(Boolean);
    if (shares.length > 0) notify(`Burned to white, ${shares.join(' · ')}`);
  };

  // Display adjustments: an SVG filter on the images
  const filter_id = `qiv-filter-${useId().replace(/:/g, '')}`;
  const primitives = filterPrimitives(adjustments);
  const filter = primitives.length > 0 ? `url(#${filter_id})` : undefined;
  // ...whose tone the app applies to the images' own values when they have more than 8 bits: over them, the rest
  const tone = toneOf(adjustments);
  const rest_primitives = filterPrimitives(adjustments, 'rest');
  const rest_filter = rest_primitives.length > 0 ? `url(#${filter_id}-rest)` : undefined;
  const deeper = useEightBitDisplay(getLevelsTile && tone ? tiles : null, levelsCandidates(images, sizes));
  const levels = name => !n_way && !!getLevelsTile && !!tone && deeper.some(entry => entry.name === name);
  // What users see of them, for the adjustments panel: 'loading', 'shown' or 'failed' (with an error), or null
  const [levels_states, setLevelsStates] = useState({});
  const levels_state = summarizeStates(['a', 'b'].filter(levels).map(name => levels_states[name]));

  const toggleFullscreen = () => {
    if (app_screen) app_screen.onChange(!app_screen.on)?.catch(error => notify(`Can't go full screen: ${error.message}`));
    else if (document.fullscreenElement === root.current) document.exitFullscreen?.();
    else root.current?.requestFullscreen?.().catch(error => notify(`Can't go full screen: ${error.message}`));
  };
  // The values on the pixels: p hides them, and shows those shown before
  const setValues = value => {
    if (value !== 'off') last_values.current = value;
    setValuesSetting(value);
  };
  const toggleValues = () => setValues(values_setting === 'off' ? last_values.current : 'off');

  // The editable regions' keys. They return whether they used it: else it goes to the viewer's other shortcuts, or the browser
  const onEditingCommand = event => {
    if (event.altKey) return false;
    const key = plainKey(event);
    const again = event.shiftKey ? key === 'z' : key === 'y' && !event.metaKey;
    if (again || (key === 'z' && !event.shiftKey)) {
      const act = again ? onRedo : onUndo;
      if (!act) return false;
      act();
      return true;
    }
    if (event.shiftKey || !editor_shown) return false;
    if (key === 'd' && selected_region && onRegionDuplicate && Number.isFinite(selected_region.x)) {
      // held, it doesn't make a pile of them
      if (!event.repeat) duplicateRegion();
      return true;
    }
    if (key === 'c' && selected_region && onRegionCopy && !isTextSelected()) {
      onRegionCopy(selected_region.id);
      return true;
    }
    if (key === 'v' && onRegionPaste) return onRegionPaste({}) === true;
    return false;
  };
  const onEditingKey = event => {
    if (event.key === 'Escape') {
      if (selected_region) selectEditable(null);
      else if (drawing) setDrawing(false);
      else return false;
      return true;
    }
    if ((event.key === 'Delete' || event.key === 'Backspace') && can_edit(selected_region) && onRegionDelete) {
      onRegionDelete(selected_region.id);
      return true;
    }
    if (!editor_shown) return false;
    // (an annotation of the whole image has no place to move)
    if (NUDGE_KEYS.has(event.key) && can_edit(selected_region) && Number.isFinite(selected_region.x)) {
      nudge(event.key, event.shiftKey, event.altKey);
      return true;
    }
    if (event.key === '[' || event.key === ']') {
      // a set of regions people picked keeps them, until they select one to edit
      if (!editable_regions.length || (active_set && !selected_region)) return false;
      stepEditable(event.key === '[' ? -1 : 1);
      return true;
    }
    if (event.key === 'Enter') {
      // on a button, it's the button's
      if (!selected_region || !onRegionEdit || event.target.closest?.('button, a, summary, [role="button"], [role="radio"]')) return false;
      if (!event.repeat) onRegionEdit(selected_region.id);
      return true;
    }
    const key = plainKey(event);
    if (/^[1-9]$/.test(key) && !event.repeat && onRegionLabelKey?.(Number(key)) === true) return true;
    if (key === 'r' && can_draw) {
      if (!event.repeat) setDrawing(!drawing);
      return true;
    }
    if (key === 'z' && !event.shiftKey && selected_region) {
      if (event.repeat) return true;
      if (controller.isFocused(selected_region)) controller.fit();
      else controller.focusRegion(selected_region);
      return true;
    }
    return false;
  };

  // Keyboard shortcuts, for the viewer under the mouse, else the one that has the focus
  const on_key = useRef(null);
  useLayoutEffect(() => {
    on_key.current = event => {
      const alt_gr = event.getModifierState?.('AltGraph');
      if ((event.ctrlKey || event.metaKey) && !alt_gr) return editing && onEditingCommand(event);
      // Shift+1 to 9: that image alone
      // (not where digits are typed with Shift, e.g. French keyboards: there the keys 1 to 4 pick the mode)
      const digit = n_way && event.shiftKey && !/^[1-9]$/.test(event.key) ? /^Digit([1-9])$/.exec(event.code ?? '') : null;
      if (digit) {
        const index = Number(digit[1]) - 1;
        if (!hasSource(list[index])) return false;
        setShown(index);
        if (!single) setMode('single');
        return true;
      }
      if (editing && onEditingKey(event)) return true;
      // Alt with an arrow only resizes a region: it's the browser's, to go back
      if (event.altKey && !event.getModifierState?.('AltGraph')) return false;
      switch (event.key) {
        case '1': case '2': case '3': case '4':
          if (!comparing && !n_way) return false;
          pickMode(MODES[Number(event.key) - 1].value);
          return true;
        case 't':
          if (!comparing && !n_way) return false;
          flip();
          return true;
        case 'T':
          if (!n_way) return false;
          cycle(-1);
          return true;
        case 'c':
          if (compareWith.length === 0 || hidden) return false;
          toggleCompared();
          return true;
        case 'h':
          if (!comparing || n_way) return false;
          nextBlindStep();
          return true;
        case 'p':
          toggleValues();
          return true;
        case 'Escape':
          if (!controller.getPointer()?.pinned) return false;
          controller.unpin();
          return true;
        case 'a':
          if (numeric) return false;
          toggleAnalysis();
          return true;
        case 'f':
          if (!can_fullscreen) return false;
          toggleFullscreen();
          return true;
        case '+': case '=':
          controller.zoomBy(ZOOM_STEP);
          return true;
        case '-':
          controller.zoomBy(1 / ZOOM_STEP);
          return true;
        case '0':
          controller.fit();
          return true;
        case '[': case ']':
          if (!listed?.length) return false;
          stepRegion(event.key === '[' ? -1 : 1);
          return true;
        case 'o':
          if (!outlined.length && !(editor_shown && editable_regions.length)) return false;
          setOutlines(!outlines);
          notify(outlines ? 'Outlines hidden (o)' : 'Regions outlined (o)');
          return true;
        default:
          return false;
      }
    };
  });
  useEffect(() => {
    const onKeyDown = event => {
      // (AltGr writes some characters, e.g. [ on German keyboards)
      if (event.defaultPrevented || (event.altKey && !event.getModifierState?.('AltGraph') && !NUDGE_KEYS.has(event.key))) return;
      const target = event.target;
      if (target instanceof Element && target.closest('input:not([type="range"]):not([type="checkbox"]), textarea, select, [contenteditable="true"]')) return;
      if (keyboardViewerOf(event) !== root.current || !on_key.current(event)) return;
      event.preventDefault();
    };
    window.addEventListener('keydown', onKeyDown);
    const element = root.current;
    viewers.add(element);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      viewers.delete(element);
      if (hovered_viewer === element) hovered_viewer = null;
      if (last_viewer === element) last_viewer = null;
    };
  }, []);

  const has_tools_outside = !!outside?.tools;
  useEffect(() => {
    if (!has_tools_outside) return;
    const element = root.current;
    viewers_with_tools.add(element);
    return () => { viewers_with_tools.delete(element); };
  }, [has_tools_outside]);

  // A button clicked with the pointer gives the focus to the viewer: Space and Enter are for the regions, not for it again
  const leaveButton = event => { if (event.detail > 0) root.current?.focus({ preventScroll: true }); };

  // The wipe's divider
  const wiping = useRef(false);
  const onWipeMove = event => {
    if (!wiping.current) return;
    const rect = stage.current.getBoundingClientRect();
    setWipe(clamp((event.clientX - rect.left) / pane_width, 0, 1));
  };

  // Where each image shows
  const paneStyle = name => {
    const style = { width: pane_width, height: pane_height, left: 0 };
    if (name === 'b' && !comparing) return { ...style, visibility: 'hidden', pointerEvents: 'none' };
    if (n_way) {
      if (name === 'b') return { ...style, visibility: 'hidden', pointerEvents: 'none' };
      return single && shown_index !== anchor_index ? { ...style, ...slot(anchor_index), visibility: 'hidden' } : { ...style, ...slot(anchor_index), zIndex: 2 };
    }
    if (side_by_side) return { ...style, left: name === first ? 0 : pane_width + gap };
    if (diff_between) return { ...style, left: name === first ? 0 : (stacked ? 1 : 2) * (pane_width + gap) };
    if (mode === 'wipe') return name === second ? { ...style, zIndex: 2, clipPath: `inset(0 0 0 ${wipe * pane_width}px)` } : { ...style, zIndex: 1 };
    if (mode === 'single') return name === first ? { ...style, zIndex: 2 } : { ...style, visibility: 'hidden' };
    // difference: the image receives the gestures, under the difference
    if (mode === 'difference') return name === 'a' ? { ...style, zIndex: 1 } : { ...style, visibility: 'hidden' };
    return style;
  };

  // the sizes, only when they differ (n-way: each tile shows its own when it isn't the anchor's)
  const sizes_differ = comparing && !n_way && sizesDiffer(snapshot.a, snapshot.b);
  const resolution = name => sizes_differ ? <span className="qiv-label-detail">{formatSize(snapshot[name])}</span> : null;
  const sizeTitle = name => formatSize(snapshot[name]) ? ` ${names[name]}: ${formatSize(snapshot[name])}.` : '';
  // Side by side, the names are above the images, whose top left corner often has a title. Not in contact sheets, where each
  // pixel counts. When the app frames the images, their names are above them whatever the comparison, for its tabs
  const framed = out?.gap != null;
  const names_above = comparing && !n_way && !(compact && !fullscreen) && (side_by_side || (framed && !stacked));
  const label = (name, position, style) => !comparing ? null : <button
    key={`label-${name}-${position}`}
    type="button"
    className={`qiv-label qiv-label-${position} ${hidden ? 'qiv-neutral' : name === 'a' ? 'qiv-primary' : 'qiv-warning'}`}
    style={style}
    title={`${flip_title} (t). ${hidden ? 'Blind test: which is new? Reveal with h' : 'Blind test: h'}.${hidden ? '' : sizeTitle(name)}`}
    onClick={flip}
    onPointerDown={event => event.stopPropagation()}
  >
    {name === 'b' && files && !images.b?.source && !hidden && <Icon icon="document" size={12} className="qiv-label-icon" />}
    {/* revealed after a blind test, its letter goes with its name */}
    {blind ? names[name] : <ImageName image={images[name]} name={names[name]} files={files} />}{resolution(name)}
  </button>;

  // what the app says of an image. Not in a blind test: it could tell which is which
  const note_of = name => (!hidden && images[name]?.note) || null;
  const image_notes = !out || n_way ? null
    : names_above && (side_by_side || diff_between)
      ? [first, second].map(name => note_of(name) && <span key={`note-${name}`} className="qiv-image-note" style={{ left: paneStyle(name).left, width: pane_width }}>{note_of(name)}</span>)
    : names_above ? <span className="qiv-image-note" style={{ left: 0, width: '100%' }}>{note_of(first) ?? (mode === 'single' ? null : note_of(second))}</span>
    : null;

  const diff_label = style => <span className="qiv-label qiv-label-left qiv-label-diff" style={style} title={versus ? `How far ${names[first]} is from ${target.label}, minus how far ${names[second]} is` : `${names[first]} − ${names[second]}`}>
    {versus ? 'which is further' : 'difference'}
    {!diff_between && <>{' '}<span className="qiv-label-detail">{versus ? `from ${target.label}` : `${names[first]} − ${names[second]}`}</span></>}
  </span>;

  const pane_error = name => {
    const error = snapshot[name].error;
    if (!error) return null;
    return <div className="qiv-message qiv-pane-message">
      <strong>Can't show {comparing ? `the ${names[name]} image` : 'the image'}</strong>
      <span>{error.message}</span>
      {error.url && <a href={error.url} target="_blank" rel="noopener noreferrer">See why</a>}
    </div>;
  };

  // the pane whose values say what the values on the pixels are
  const values_pane = mode === 'difference' ? 'diff' : side_by_side ? 'a' : first;
  const pixelValues = pane => <PixelValues
    controller={controller}
    pane={pane}
    order={[first, second]}
    source={visible ? pixel_source : 'off'}
    width={pane_width}
    height={pane_height}
    tiles={tiles}
    images={images}
    base={base}
    diffCanvas={pane === 'diff' ? diff_canvas : undefined}
    onDrawn={pane === values_pane ? setValuesDrawn : undefined}
  />;

  const regionOutlines = name => outlines && outlined.length > 0 && <RegionOutlines
    controller={controller}
    pane={name}
    regions={outlined}
    active={outlined_index}
    size={size_a}
    paneSize={name === 'b' ? size_b : size_a}
    onSelect={selectOutlined}
  />;

  // Whether a pane's image shows
  const shown = name => !comparing ? name === 'a'
    : n_way ? name === 'a' && (!single || shown_index === anchor_index)
    : mode === 'single' ? name === first
    : mode === 'difference' ? diff_between
    : true;
  const pane = name => <div
    key={name}
    className="qiv-pane"
    style={paneStyle(name)}
    onPointerMove={event => {
      // over what the app shows next to a region, or what opens from it
      if (!event.currentTarget.contains(event.target) || event.target.closest('.qiv-edit-panel')) controller.unhover();
      else controller.hover(name, event.clientX, event.clientY);
    }}
    onPointerLeave={() => controller.unhover()}
  >
    {name === 'a' && placeholder && !image_error && <Placeholder controller={controller} url={placeholder.url} larger={placeholder.larger} image={hasSource(images.a) ? imageKey(images.a) : null} loaded={snapshot.a.fullyLoaded} filter={filter} />}
    <div className="qiv-osd" ref={element => { if (element) controller.attach(name, element); }} style={{ filter }} />
    {levels(name) && <LevelsLayer
      controller={controller}
      pane={name}
      image={images[name]}
      size={sizes[name]}
      tone={tone}
      active={visible && shown(name)}
      width={pane_width}
      height={pane_height}
      getLevelsTile={getLevelsTile}
      filter={rest_filter}
      onState={state => setLevelsStates(previous => ({ ...previous, [name]: state }))}
    />}
    <HighlightLayer controller={controller} pane={name} highlight={highlight} active={visible && shown(name)} width={pane_width} height={pane_height} />
    <ImageHighlightLayer controller={controller} pane={name} mask={show_analysis && !clipped ? image_masks?.[name] : null} active={visible && shown(name)} width={pane_width} height={pane_height} />
    {pixelValues(name)}
    {shown(name) && regionOutlines(name)}
    {name === 'a' && editor_shown && shown('a') && <RegionEditor
      ref={region_editor}
      surface={surface}
      regions={editable_regions}
      selected={selected_region?.id ?? null}
      hovered={hoveredRegion}
      draft={nudged ?? held_nudge}
      size={size_a}
      drawing={drawing}
      drawingLabel={drawingLabel}
      hidden={!outlines}
      panWithSpace
      canEdit={can_edit}
      onSelect={selectEditable}
      onHover={onRegionHover}
      onToggle={onRegionToggle}
      onEdit={onRegionEdit}
      onCreate={can_draw ? createRegion : undefined}
      onDragStart={flushNudge}
      onChange={(id, rect, details) => onRegionChange?.(id, rect, details)}
      onDuplicate={onRegionDuplicate}
      renderSelected={renderSelectedRegion}
    />}
    <Crosshair controller={controller} pane={name} />
    {show_analysis && <GuideLine controller={controller} guide={guide} />}
    {n_way ? name === 'a' && !single && <span className="qiv-label qiv-label-left qiv-primary" title={`The baseline: the other images are compared with it. Click another image's name to make it the baseline. To flip through the images one at a time, in place: t (Shift+t: back), or Flip through.${sizeTitle('a')}`}>
      <Icon icon="alignment-bottom" size={12} className="qiv-label-icon" /><ImageName image={images.a} name={names.a} files={files} />{resolution('a')}
    </span> : apart && !names_above && label(name, 'left')}
    {pane_error(name)}
  </div>;

  const loading = !!images.a?.loading || snapshot.a.status === 'loading' || (comparing && snapshot.b.status === 'loading')
    || (snapshot.a.status === 'ready' && !snapshot.a.fullyLoaded) || (comparing && snapshot.b.status === 'ready' && !snapshot.b.fullyLoaded);
  const tile_errors = snapshot.a.tileErrors + (comparing ? snapshot.b.tileErrors : 0);
  const different_aspect = comparing && size_a && size_b && Math.abs(size_a.height / size_a.width - size_b.height / size_b.width) > 1e-3;

  // What users copy and save (exportMenu.jsx). Each image: from its tile when there are more than two
  const base_name = (images.a?.href ?? images.a?.url ?? images.a?.iiif ?? 'image').split('/').pop().split(/[?#]/)[0].replace(/(%2F)/gi, '_').replace(/\.[^.]*$/, '');
  const exported_images = n_way
    ? list.flatMap((entry, index) => !hasSource(entry) ? [] : [{ key: index, name: tileName(entry, index), color: tileColor(entry, index).color, controller: controllers[index], pane: 'a', href: entry.href }])
    // their URLs would tell which is which during a blind test
    : ['a', ...(comparing ? ['b'] : [])].map(name => ({ key: name, name: names[name], controller, pane: name, href: hidden ? undefined : images[name]?.href }));
  // The differences the tiles show, in the order they subtract
  const tileCanvas = place => stage.current?.querySelector(`[data-tile="${place}"] canvas.qiv-diff`);
  const tileDifference = (place, name, color) => ({ key: place, name, color, controller: tile_controllers[place], pane: 'a', canvas: () => tileCanvas(place) });
  const exported_differences = mode !== 'difference' ? []
    : n_way ? exported_images.filter(({ key }) => versus || key !== anchor_index).map(({ key, name, color }) => tileDifference(
      key === anchor_index ? 'versus-a' : key,
      versus ? `${name} − ${target.label}` : anchor_index < key ? `${names.a} − ${name}` : `${name} − ${names.a}`,
      color,
    ))
    : numeric?.refused ? []
    : [
      ...(versus && diff_between ? ['a', 'b'].map(name => tileDifference(`versus-${name}`, `${names[name]} − ${target.label}`)) : []),
      { key: 'diff', canvas: () => diff_canvas.current },
    ];
  // Everything as one picture, when more than one image shows
  const several_shown = comparing && (n_way ? !single : apart || mode === 'wipe');
  const exported_all = several_shown ? {
    text: n_way ? 'all, as shown' : 'both, as shown',
    draw: () => drawView([root.current.querySelector('.qiv-names'), stage.current].filter(Boolean)),
  } : null;
  const export_menu = ({ close }) => <ExportMenu
    images={exported_images}
    differences={exported_differences}
    all={exported_all}
    filter={filter}
    baseName={base_name}
    rows={n_way}
    hint={changedAdjustments(adjustments).length > 0 ? `Copied with the adjustments: ${describeAdjustments(adjustments).join(', ')}` : null}
    notify={notify}
    close={close}
  />;

  const zoom = useZoom(controller);
  // How far each image is from the anchor shows on its tile; the panel compares them all
  const distances = useDistances(controllers, { enabled: n_way && visible, anchor: anchor_index, full: show_details });
  const entries = n_way ? list.map((entry, index) => ({
    index, image: entry, name: tileName(entry, index), ...tileColor(entry, index), controller: controllers[index], anchor: index === anchor_index,
  })) : [];
  const tileNote = index => {
    const value = distances?.[anchor_index]?.[index];
    if (value === null || value === undefined) return null;
    return value === 0 ? `same as ${names.a} here` : `${formatDistance(value)} from ${names.a}`;
  };
  // sets that say when they have regions, e.g. annotations: the regions button tells users
  const announced = regionSets.find(set => set.announce && (set.total ?? set.regions?.length) > 0) ?? null;
  const announced_count = announced ? announced.total ?? announced.regions.length : 0;
  const with_regions = layers.filter(layer => layer.regions?.length > 0).length;
  const layers_drawn = new Set(layer_regions.map(region => region.layer.id)).size;
  const adjusted = changedAdjustments(adjustments).length > 0;

  const size_text = sizes_differ ? [first, second].map(name => `${names[name]} ${formatSize(snapshot[name]) ?? '…'}`).join(' · ') : formatSize(main_size);
  // The values under the pointer: above the images, or under them (valuesBelow), next to the images' size
  const readout = !numeric && !n_way && (show_details || !!out) && <Readout
    controller={controller}
    tiles={tiles}
    images={images}
    comparing={comparing}
    names={names}
    order={[first, second]}
    neutral={hidden}
    diff={diff}
    base={base}
    onToggleBase={() => setBase(b => b === 10 ? 16 : 10)}
    pinHint={single ? 'Shift+click a pixel to pin it' : 'click a pixel to pin it'}
    hint={touch_first ? `${single ? 'Tap to show the other image' : 'Tap a pixel for its values'} · pinch to zoom · ${cooperative ? 'two fingers to move' : 'drag to move'}` : undefined}
    sizes={{ a: size_a, b: size_b }}
    labeled={valuesBelow || (!single && comparing)}
    fields={out ? size_text ?? '…' : null}
  />;

  // The tools: in a toolbar above the images, or in groups with their captions (`outside`)
  const caption = text => out ? text : undefined;
  const mode_picker = <Segmented label="Compare" options={n_way ? N_WAY_MODES : MODES} value={mode} onChange={pickMode} disabled={!comparing && !n_way} />;
  const compare_with_picker = <span className="qiv-group qiv-compare-with">
        <Popover open={picker_open} onOpenChange={setPickerOpen} button={props => <Button
          {...props}
          icon={alternative ? 'document' : 'comparison'}
          className={`qiv-compare-button ${alternative ? 'qiv-intent' : SECONDARY}`}
          disabled={hidden}
          title={hidden ? 'Pick what to compare with after the blind test'
            : target ? `${several ? 'The images are all' : `${labels.a} and ${labels.b} are both`} compared with ${target.label}, their target: Difference shows how far each is from it. Click to pick another image (c: ${several ? 'without it' : `back to ${the_reference} alone`})`
            : beside ? `${alternative_name} shows next to ${several ? 'the others' : `${labels.a} and ${the_reference}`}. Click to pick another image (c: without it)`
            : several ? 'Show another image too, e.g. another file of a run (c: the image picked last)'
            : `Compare with ${alternative_name ?? (reference ? the_reference : 'another image')}. Click to compare with another image (c: ${alternative ? `back to ${the_reference}` : 'the image picked last'})`}
        >
          {comparing ? <><span className="qiv-compare-vs">{beside ? 'also' : 'vs'}</span> <span className="qiv-compare-current">{target ? `${several ? '' : `${reference_name} · `}target ${target.label}` : alternative_name ?? reference_name}</span>{comparedNote && <span className="qiv-compare-note">{comparedNote}</span>}{added.length > 0 && compared_images.length > 1 && <span className="qiv-compare-note">+{added.length}</span>}</> : without ? `only ${labels.a}` : 'Compare with…'}
          <Icon icon="chevron-down" size={12} />
        </Button>}>
          {({ close }) => <CompareWithMenu
            reference={given_reference}
            imageAlone={can_be_alone ? labels.a : null}
            referenceName={reference_name}
            theReference={the_reference}
            several={several ? sources.filter(Boolean).map(tileName) : null}
            candidates={compareWith}
            selected={without ? IMAGE_ALONE : alternative?.id ?? null}
            onSelect={pickCompared}
            close={close}
            scopes={compareScopes}
            scope={compare_scope}
            onScopeChange={setCompareScope}
            as={compared_as}
            onAsChange={pickComparedAs}
            added={maxImages ? added.map(candidate => candidate.id) : null}
            onToggleAdded={toggleAdded}
            cantAdd={canAdd ? null : `At most ${maxImages} images: remove one first`}
          />}
        </Popover>
        {added.length > 0 && !hidden && <Button
          icon="undo"
          text={caption('Back')}
          title={`Without the ${added.length > 1 ? `${added.length} images` : 'image'} added`}
          label="Without the images added"
          onClick={() => setAdded([])}
        />}
        {alternative && added.length === 0 && !hidden && <Button
          icon="undo"
          text={caption('Back')}
          title={beside ? `Without ${alternative_name} (c)` : reference ? `Back to ${the_reference} (c)` : 'Show the image alone (c)'}
          label={beside ? `Without ${alternative_name}` : reference ? `Back to ${the_reference}` : 'Show the image alone'}
          onClick={() => pickCompared(null)}
        />}
      </span>;
  const with_images = <Button
        icon="three-columns"
        text="With the images"
        title={versus ? (diff_between ? `Show alone which image is further from ${target.label} (4)` : `Show how far each image is from ${target.label} on each side (4)`)
          : diff_between ? 'Show the difference alone (4)' : `Show the images on each side of the difference: ${names[first]} | difference | ${names[second]} (4)`}
        active={diff_between}
        aria-pressed={diff_between}
        onClick={toggleDiffLayout}
      />;
  const swap_button = <Button icon="exchange" text="Swap" title={`${flip_title} (t)`} label={`${flip_title} (t)`} onClick={flip} disabled={!comparing} active={swapped && !hidden} aria-pressed={swapped && !hidden} className={swapped && !hidden ? '' : SECONDARY} />;
  const flip_through_button = <Button icon="swap-horizontal" text="Flip through" title={`${flip_title} (t, Shift+t: the previous one)`} onClick={flip} />;
  // two of the images show alone: back to all of them
  const all_button = alone && <Button
        icon="grid-view"
        text={`All ${everything.length} images`}
        title={`${names.a} and ${names.b} alone. Show the ${everything.length} images again`}
        className="qiv-intent"
        onClick={() => setPair(null)}
      />;
  const blind_button = <Button
        icon={!blind ? 'eye-off' : blind.revealed ? 'tick' : 'eye-open'}
        text={!blind ? 'Blind test' : blind.revealed ? 'Done' : 'Reveal'}
        title={!blind ? 'Blind test: the images in a random order, called A and B (h)'
          : blind.revealed ? 'End the blind test: new and reference again, new first (h)'
          : 'Blind test: reveal which image is which (h)'}
        className={blind ? 'qiv-intent' : SECONDARY}
        disabled={!comparing}
        active={!!blind}
        aria-pressed={!!blind}
        onClick={nextBlindStep}
      />;
  const diff_settings_picker = <DiffSettings diff={diff} onChange={value => setDiff({ ...value, layout: diff_layout })} aggregations={diff_values} />;
  const messages = <>
      {message && <output className="qiv-toast">{message}</output>}
      {loading && <Spinner label="Loading the images" />}
      {tile_errors > 0 && <span className="qiv-warning-text" title={controller.images.a?.tileError ?? controller.images.b?.tileError}>
        <Icon icon="warning-sign" size={12} /> {tile_errors} tile{tile_errors > 1 ? 's' : ''} failed
      </span>}
      {missing && <span className="qiv-warning-text" title={`${missing} isn't available here: ${reference ? `comparing with ${the_reference}` : 'the image shows alone'}`}>
        <Icon icon="warning-sign" size={12} /> no {missing.split('/').pop()} {chosen?.source ? `in ${chosen.source.label}` : 'here'}
      </span>}
      {different_aspect && <span className="qiv-warning-text" title="The images are compared at the same width: their bottoms don't match. Regions only show on the first image, and those of its shape.">
        <Icon icon="warning-sign" size={12} /> different aspect ratios
      </span>}
      </>;
  // outside: a button and a page for the places where the images differ, and for the others
  const region_pages = {
    presets: { title: 'Region presets', caption: 'Presets', icon: 'region-presets', about: 'the places to look at that the project prepared', sets: regionSets.filter(set => !set.difference), layers, onCopy: copyRegion },
    differences: { title: 'Region diffs', caption: 'Diffs', icon: 'region-diffs', about: 'the places where the images differ most', sets: regionSets.filter(set => set.difference), layers: [], actions: regionActions },
  };
  const region_page = region_pages[show_regions] ?? null;
  const toggleRegions = name => {
    if (show_regions === name) return setShowRegions(false);
    const { sets, layers: page_layers } = region_pages[name];
    setShowRegions(name);
    // it opens on its regions
    if (page_layers.length > 0) return active_set?.difference ? selectSet(null) : undefined;
    if (sets.length > 0 && !sets.includes(active_set)) selectSet(sets[0].id);
  };
  const region_page_button = name => {
    const { title, caption, icon, about, sets } = region_pages[name];
    const said = name === 'presets' && announced && !active_set;
    const none = name === 'differences' && sets.length === 0;
    return <Button
      icon={icon}
      text={said ? `${announced_count} ${announced.noun ?? 'regions'}` : caption}
      label={said ? undefined : title}
      title={none ? 'Needs two images that differ' : `${show_regions === name ? 'Hide' : 'Show'} ${about}, under the images`}
      disabled={none}
      active={show_regions === name}
      aria-pressed={show_regions === name}
      onClick={() => toggleRegions(name)}
    />;
  };
  // the layers, each on or off, and the searches; without layers, the sets
  const regions_menu = ({ sets, layers: menu_layers, actions, onCopy, close }) => {
    const selected = sets.includes(active_set) ? active_set.id : null;
    return menu_layers.length > 0 ? <LayersMenu
      layers={menu_layers} shown={shown_layers} groupsKept={layerGroupsKept} onChange={showLayers} onReset={onLayersReset} resetText={layersResetText} filters={layer_filters} onFiltersChange={setLayerFilters}
      sets={sets} selected={selected} actions={actions} onSelect={selectSet} onCopy={onCopy} close={close}
    /> : <RegionsMenu sets={sets} selected={selected} actions={actions} onSelect={selectSet} onCopy={onCopy} close={close} />;
  };
  const hidden_note = hidden_regions.length > 0 && <HiddenRegions hidden={hidden_regions} onShow={showHidden} />;
  const regions_strip = (active_set || (layer_regions.length > 0 && !(compact && !fullscreen && !chrome))) && <RegionsStrip
      set={active_set ?? { regions: layer_regions }}
      layers={!active_set}
      index={index}
      image={hidden ? images[first] : images.a}
      size={size_a}
      onSelect={selectRegion}
      onRetry={() => active_set?.load?.()}
      outlines={outlines}
      onOutlinesChange={setOutlines}
      thumbnailHeight={out ? 90 : undefined}
    />;
  const regions_button = out ? <span className="qiv-tool-subgroup" role="group" aria-label="Region">
        <span className="qiv-tool-subtitle" aria-hidden="true">Region</span>
        {region_page_button('differences')}{region_page_button('presets')}
      </span> : <Popover align="end" button={props => <Button
        {...props}
        icon="detection"
        {...(layers.length > 0 ? {
          text: active_set ? active_set.label : with_regions ? layersText ?? `Layers ${layers_drawn}/${with_regions}` : undefined,
          label: `Layers: ${layersText ?? `${layers_drawn} of ${with_regions} shown`}`,
          title: 'Layers: the regions shown on the images, and where to look',
          className: active_set || layers_drawn ? 'qiv-intent' : with_regions ? 'qiv-announce' : SECONDARY,
        } : {
          text: active_set ? active_set.label : announced ? `${announced_count} ${announced.noun ?? 'regions'}` : undefined,
          label: 'Regions of interest',
          title: announced && !active_set ? `${announced_count} ${announced.noun ?? 'regions'} in ${announced.label}: click to show them` : 'Regions of interest',
          className: active_set ? 'qiv-intent' : announced ? 'qiv-announce' : SECONDARY,
        })}
      />}>
        {({ close }) => regions_menu({ sets: regionSets, layers, actions: regionActions, onCopy: copyRegion, close })}
      </Popover>;
  const draw_button = editing && editor_shown && (can_draw || onUndo || onRedo) && <span className="qiv-group qiv-draw">
        {can_draw && <Button
          icon="draw-rectangle"
          label="Draw"
          title={drawing ? 'Stop drawing (R, or Esc)' : `Draw regions: drag on the image (R). ${CTRL}+drag draws one`}
          className={drawing ? 'qiv-intent' : ''}
          active={drawing}
          aria-pressed={drawing}
          aria-keyshortcuts="r"
          onClick={event => {
            setDrawing(!drawing);
            leaveButton(event);
          }}
        >Draw <kbd aria-hidden="true">R</kbd></Button>}
        {onUndo && <Button icon="undo" title={`Undo (${CTRL}+Z)`} label="Undo" disabled={!canUndo} onClick={event => { flushNudge(); onUndo(); leaveButton(event); }} />}
        {onRedo && <Button icon="undo" title={`Redo (${CTRL}+Shift+Z)`} label="Redo" className="qiv-redo" disabled={!canRedo} onClick={event => { onRedo(); leaveButton(event); }} />}
      </span>;
  const adjust_button = <Popover align="end" button={props => <Button {...props} icon="flash" text={caption('Adjust')} title="Adjust the display: brightness, contrast, gamma, channels…" className={adjusted ? 'qiv-intent qiv-dot' : SECONDARY} />}>
          <AdjustmentsPanel adjustments={adjustments} onChange={setAdjustments} values={levels_state} />
        </Popover>;
  const values_button = <Popover align="end" button={props => <Button
          {...props}
          icon="numerical"
          text={caption('Values')}
          label="Pixel values"
          title={`Values written on the pixels when zoomed in: ${pixel_source === 'image' ? "the image's own" : pixel_source === 'display' ? 'the displayed ones' : 'off'} (p)`}
          className={`${pixel_source !== 'off' ? 'qiv-intent' : ''} ${SECONDARY}`}
        />}>
          <ValuesPanel source={pixel_source} available={!!getPixels} unavailable={imageValuesUnavailable} onChange={setValues} />
        </Popover>;
  const clipped_button = <Button
        icon="clipped"
        text={caption('Clipped')}
        title={`${clipped ? 'Stop highlighting' : 'Highlight'} the pixels burned to white: red, green or blue at its highest value, as displayed`}
        className={SECONDARY}
        active={clipped}
        aria-pressed={clipped}
        onClick={toggleClipped}
      />;
  const analysis_button = <Button
        icon={ANALYSIS_ICONS[out ? 'histogram' : analysis]}
        text={caption('Histogram')}
        title={`${show_analysis ? 'Hide' : 'Show'} the analysis of the view: histogram, row and column profiles, statistics (a)`}
        className={SECONDARY}
        active={show_analysis}
        aria-pressed={show_analysis}
        onClick={toggleAnalysis}
      />;
  const zoom_button = <Button icon="search" className="qiv-zoom" text={zoom ? `${zoom < 0.1 ? (100 * zoom).toFixed(1) : Math.round(100 * zoom)}%` : '–'} title="Fit (0). Scroll or pinch to zoom, + and − too, drag to pan. 100%: one image pixel per screen pixel" onClick={() => controller.fit()} />;
  const actual_size_button = <Button icon={caption('actual-size')} text="1:1" title="Actual pixels: one image pixel per screen pixel" onClick={() => controller.actualSize()} />;
  const copy_button = <Popover align="end" button={props => <Button {...props} icon="duplicate" text={caption('Copy')} title="Copy or save the images" className={SECONDARY} />}>
        {export_menu}
      </Popover>;
  const keys_button = <Popover align="end" button={props => <Button {...props} icon="key-command" text={caption('Keys')} title="Keyboard shortcuts" className={`qiv-shortcuts-button ${SECONDARY}`} />}>
        <Shortcuts
          editing={editing && (can_draw || editable_regions.some(region => can_edit(region)))} drawing={can_draw} undo={!!onUndo} redo={!!onRedo}
          labels={!!onRegionLabelKey} edit={!!onRegionEdit} copy={!!onRegionDuplicate} clipboard={!!onRegionCopy && !!onRegionPaste} toggle={!!onRegionToggle}
        />
      </Popover>;
  const fullscreen_button = <Button
        icon={fullscreen ? 'minimize' : 'fullscreen'}
        text={caption('Full screen')}
        title={fullscreen ? 'Exit full screen (f or Esc)' : 'Full screen (f)'}
        onClick={toggleFullscreen}
      />;
  // an app's element, with the viewer's styles
  const place = (element, name, content) => element && createPortal(
    <div className={`qiv qiv-outside ${name} ${className}`} data-theme={theme} style={imageColors(images.a, images.b)}>{content}</div>, element);
  const tool_groups = [
    ['Compare', mode_picker],
    ['With what', <>{all_button}{(compareWith.length > 0 || can_be_alone) && compare_with_picker}{n_way ? flip_through_button : swap_button}{blind_button}</>],
    ['Inspect', numeric ? regions_button : <>{draw_button}{regions_button}{adjust_button}{clipped_button}{values_button}{analysis_button}</>],
    ['View', <>{zoom_button}{actual_size_button}{copy_button}{keys_button}{can_fullscreen && !app_screen && fullscreen_button}</>],
  ];

  const sensor_tool = !numeric && <SensorTool
      open={out?.sensor?.open}
      onOpenChange={out?.sensor?.onOpenChange}
      controller={controller}
      images={images}
      comparing={comparing}
      sizes={{ a: size_a, b: size_b }}
      getPixels={getPixels}
      getImageAnalysis={getImageAnalysis}
      unavailable={getPixels ? null : imageValuesUnavailable ?? "The app doesn't read the image's own values"}
      names={names}
      sensor={sensor}
      // the analysis shows what it changes: it's about the image's own values
      onSensorChange={value => {
        setSensorSetting(value);
        setAnalysisValues('image');
      }}
      sensorRemembered={sensorRemembered}
    />;
  const compare_panel = n_way && <ComparePanel
      entries={entries}
      main={controller}
      tiles={tiles}
      base={base}
      onToggleBase={() => setBase(b => b === 10 ? 16 : 10)}
      distances={distances}
      onPair={(i, j) => setPair([imageKey(list[i]), imageKey(list[j])])}
    />;
  const analysis_content = <AnalysisPanel
      controller={controller}
      comparing={comparing}
      names={names}
      view={images_page ? 'images' : analysis}
      onViewChange={value => {
        setImagesTab(value === 'images');
        if (value !== 'images') setAnalysis(value);
      }}
      imagesPage={n_way && out ? { label: `${list.length} images`, content: compare_panel } : null}
      profilesOf={out ? 'pointer' : 'view'}
      channels={histogram_channels}
      onChannelsChange={setHistogramChannels}
      range={highlight_range}
      onRangeChange={value => {
        setClipped(false);
        setHighlightRange(value);
      }}
      imageRange={image_range}
      onImageRangeChange={value => {
        setClipped(false);
        setImageRange(value);
      }}
      onImageHighlightChange={setImageMasks}
      onGuideChange={setGuide}
      values={analysis_values === 'image' ? 'image' : 'display'}
      onValuesChange={setAnalysisValues}
      images={images}
      sizes={{ a: size_a, b: size_b }}
      getPixels={getPixels}
      getImageAnalysis={getImageAnalysis}
      getImageHighlight={getImageHighlight}
      imageValuesUnavailable={imageValuesUnavailable}
      sensor={sensor}
      sensorTool={!!out}
      onSensorChange={setSensorSetting}
      sensorRemembered={sensorRemembered}
    />;

  return <div
    ref={root}
    tabIndex={-1}
    className={`qiv ${fullscreen ? 'qiv-fullscreen' : ''} ${alternative && !target && !hidden ? 'qiv-vs-other' : ''} ${n_way ? 'qiv-n-way' : ''} ${compact && !fullscreen ? `qiv-compact ${chrome ? 'qiv-chrome-open' : ''}` : ''} ${quietToolbar && !fullscreen ? 'qiv-quiet' : ''} ${className}`}
    data-theme={theme}
    style={{ ...imageColors(images.a, images.b), ...style }}
    onPointerEnter={() => { hovered_viewer = last_viewer = root.current; }}
    onPointerLeave={() => {
      if (hovered_viewer === root.current) hovered_viewer = null;
      controller.leaveViewer();
    }}
    onFocus={() => { last_viewer = root.current; }}
  >
    <svg className="qiv-filters" aria-hidden="true" width="0" height="0">
      <filter id={filter_id} colorInterpolationFilters="sRGB">
        {primitives.map((primitive, i) => <FilterPrimitive key={i} primitive={primitive} />)}
      </filter>
      <filter id={`${filter_id}-rest`} colorInterpolationFilters="sRGB">
        {rest_primitives.map((primitive, i) => <FilterPrimitive key={i} primitive={primitive} />)}
      </filter>
    </svg>
    <div className="qiv-header" ref={header}>
    {out ? <>
      <div className="qiv-notes"><span className="qiv-notice">{notice}{!names_above && !n_way && (note_of('a') ?? note_of('b'))}</span>{messages}{toolbarExtra}</div>
      {mode === 'difference' && !n_way && <div className="qiv-toolbar qiv-diff-tools" style={{ width: stage_width, '--qiv-stage-height': `${stage_height}px` }}>{with_images}{!numeric && diff_settings_picker}</div>}
    </> : <div className="qiv-toolbar">
      {(comparing || n_way) && mode_picker}
      {all_button}
      {(compareWith.length > 0 || can_be_alone) && compare_with_picker}
      {mode === 'difference' && !n_way && with_images}
      {n_way && flip_through_button}
      {comparing && !n_way && swap_button}
      {comparing && !n_way && blind_button}
      {mode === 'difference' && !numeric && diff_settings_picker}
      <span className="qiv-notice">{notice}</span>
      <span className="qiv-spacer" />
      <span className="qiv-tools">
      {messages}
      {toolbarExtra}
      {draw_button}
      {regions_button}
      {numeric ? <Button
        icon="numerical"
        label="Values on the pixels"
        title={`${pixel_source === 'off' ? 'Write' : "Don't write"} the values on the pixels when zoomed in (p)`}
        className={SECONDARY}
        active={pixel_source !== 'off'}
        aria-pressed={pixel_source !== 'off'}
        onClick={toggleValues}
      /> : <>
        {adjust_button}
        {values_button}
      </>}
      {!numeric && <Button
        icon="properties"
        label="Values under the pointer"
        title={`${show_details ? 'Hide' : 'Show'} the values under the pointer${n_way ? ', and how far apart the images are' : ''}`}
        className={SECONDARY}
        active={show_details}
        aria-pressed={show_details}
        onClick={() => setDetails(!show_details)}
      />}
      {!numeric && analysis_button}
      <span className={`qiv-group ${SECONDARY}`}>
        {zoom_button}
        {actual_size_button}
      </span>
      {copy_button}
      {keys_button}
      {can_fullscreen && fullscreen_button}
      </span>
    </div>}
    {!out && <>
      {regions_strip}
      {hidden_note}
      {active_set && in_layers && active_region && <RegionDetails region={active_region} />}
    </>}
    {n_way && !out && show_details && compare_panel}
    {numeric && numeric.renderHeader?.({ controller, tiles, images, sizes, names, order: [first, second], comparing, mode, neutral: hidden, active: visible })}
    {!valuesBelow && !out && readout}
    {names_above && <div className="qiv-names" style={{ width: stage_width }}>
      {side_by_side || diff_between ? <>
        {[first, second].map(name => label(name, 'left', { left: paneStyle(name).left, maxWidth: pane_width }))}
        {diff_between && diff_label({ left: pane_width + gap, maxWidth: pane_width })}
      </> : mode === 'difference' ? diff_label({ left: 0, maxWidth: pane_width })
        // in the same place: one next to the other. A single image is flipped with its tab
        : <div className="qiv-names-together">{(mode === 'single' ? ['a', 'b'] : [first, second]).map(name => <span key={name} data-shown={mode !== 'single' || name === first || undefined}>{label(name, 'left')}</span>)}</div>}
      {image_notes}
    </div>}
    </div>
    <div
      ref={stage}
      className={`qiv-stage qiv-mode-${mode}${cooperative ? ' qiv-cooperative' : ''}`}
      // which values are written on the pixels, once they are (the badge is quiet): for tests and screenshots
      data-values={pixel_source !== 'off' && values_drawn ? `${values_drawn.source}${values_drawn.loading ? ' loading' : ''}` : undefined}
      style={{ width: stage_width, height: stage_height }}
    >
      {pane('a')}
      {pane('b')}
      {n_way && others.map(({ image: other, index: place }) => <Tile
        key={place}
        place={place}
        image={other}
        name={tileName(other, place)}
        {...tileColor(other, place)}
        leader={controller}
        cooperative={cooperative}
        anchor={versus ? target : images.a}
        anchorName={versus ? target.label : names.a}
        anchorSize={size_a}
        anchorFirst={versus ? false : anchor_index < place}
        mode={mode}
        hidden={single && shown_index !== place}
        active={visible}
        syncKey={sync_key}
        {...slot(place)}
        width={pane_width}
        height={pane_height}
        filter={filter}
        diff={diff}
        wipe={wipe_all}
        onWipeChange={setWipeAll}
        showLabel={!single}
        files={files}
        note={single ? null : versus ? `− ${target.label}` : tileNote(place)}
        regions={outlines ? outlined : null}
        activeRegion={outlined_index}
        onSelectRegion={selectOutlined}
        highlight={clipped ? CLIPPED : null}
        pixelSource={pixel_source}
        pixelTiles={tiles}
        base={base}
        onClick={onTileClick}
        onAnchor={other?.canAnchor === false ? undefined : () => pickAnchor(place)}
        onController={value => registerTile(place, value)}
      />)}
      {versus && (n_way ? ['a'] : ['a', 'b']).map(name => <Tile
        key={`versus-${name}`}
        place={`versus-${name}`}
        image={images[name]}
        name={names[name]}
        color={hidden ? '#5f6b7c' : name === 'a' ? 'var(--qiv-a, #2d72d2)' : 'var(--qiv-b, var(--qiv-reference))'}
        textColor={hidden ? '#fff' : `var(--qiv-${name}-text, #fff)`}
        leader={controller}
        cooperative={cooperative}
        anchor={target}
        anchorName={target.label}
        anchorSize={size_a}
        mode="difference"
        // the difference alone: the first one still shows the target, for the difference of the errors
        hidden={!n_way && !diff_between}
        active={visible && (n_way || diff_between || name === 'a')}
        syncKey={sync_key}
        left={paneStyle(name).left ?? 0}
        top={paneStyle(name).top ?? 0}
        zIndex={4}
        width={pane_width}
        height={pane_height}
        filter={filter}
        diff={diff}
        note={`− ${target.label}`}
        regions={outlines ? outlined : null}
        activeRegion={outlined_index}
        onSelectRegion={selectOutlined}
        onClick={n_way ? onTileClick : undefined}
        onController={value => registerTile(`versus-${name}`, value)}
      />)}
      {n_way && single && <div className="qiv-picks" role="radiogroup" aria-label="The image shown">
        {list.map((entry, index) => <button
          key={index}
          type="button"
          role="radio"
          aria-checked={index === shown_index}
          className={`qiv-label qiv-pick ${index === shown_index ? 'qiv-active' : ''}`}
          style={{ background: `color-mix(in srgb, ${tileColor(entry, index).color} 93%, #000)`, color: tileColor(entry, index).textColor }}
          title={`Show ${tileName(entry, index)} (Shift+${index + 1}). t shows the next image, Shift+t the previous one`}
          disabled={!hasSource(entry)}
          onClick={() => setShown(index)}
          onPointerDown={event => event.stopPropagation()}
        >{index === anchor_index && <Icon icon="alignment-bottom" size={12} className="qiv-label-icon" />}{index + 1} <ImageName image={entry} name={tileName(entry, index)} files={files} /></button>)}
      </div>}
      {compact && !fullscreen && <div className="qiv-chrome">
        {onCompactChange && <button
          type="button"
          className="qiv-chrome-toggle qiv-chrome-regular"
          title="Leave the contact sheet: larger images, with their toolbar"
          onClick={() => onCompactChange(false)}
          onPointerDown={event => event.stopPropagation()}
        >Regular view</button>}
        <button
          type="button"
          className="qiv-chrome-toggle"
          title={chrome ? 'Hide the toolbar' : 'Show the toolbar: modes, zoom, regions…'}
          aria-label={chrome ? 'Hide the toolbar' : 'Show the toolbar'}
          aria-pressed={chrome}
          onClick={() => setChrome(!chrome)}
          onPointerDown={event => event.stopPropagation()}
        ><Icon icon="more" size={14} /></button>
      </div>}
      {mode === 'difference' && !n_way && <div
        ref={diff_pane}
        className={`qiv-pane qiv-diff-pane ${diff_between ? 'qiv-diff-between' : ''}`}
        style={{ width: pane_width, height: pane_height, ...diff_position, zIndex: 3 }}
        onPointerMove={diff_between ? event => controller.hover('diff', event.clientX, event.clientY, event.currentTarget) : undefined}
        onPointerLeave={diff_between ? () => controller.unhover() : undefined}
      >
        {numeric ? !numeric.refused && <NumericDifferenceLayer
          controller={controller}
          first={images[first]}
          second={images[second]}
          size={size_a}
          numeric={numeric}
          active={visible}
          width={pane_width}
          height={pane_height}
          canvasRef={diff_canvas}
          onState={({ status, error }) => setDiffError(status === 'failed' ? error : null)}
        />
          : <DiffLayer controller={controller} order={[first, second]} diff={diff} active={visible} width={pane_width} height={pane_height} canvasRef={diff_canvas} onError={setDiffError} maskRef={diff_values ? diff_mask : undefined} versus={versus ? (tile_controllers['versus-a'] ? { controller: tile_controllers['versus-a'], pane: 'b' } : null) : undefined} />}
        {diff_values && <DiffValuesLayer
          controller={controller}
          first={images[first]}
          second={images[second]}
          size={size_a}
          diff={diff}
          active={visible}
          width={pane_width}
          height={pane_height}
          getDiffTile={getDiffTile}
          onState={setDiffValuesState}
          maskRef={diff_mask}
        />}
        {!numeric?.refused && pixelValues('diff')}
        {regionOutlines('diff')}
        <Crosshair controller={controller} pane="diff" />
        {show_analysis && <GuideLine controller={controller} guide={guide} />}
        {/* alone, nothing else on the image says that it isn't one of the run's: the label also says of what it is */}
        {!names_above && diff_label()}
        {diff_between && !numeric && <div className="qiv-stage-notes"><DiffLegend diff={diff} names={[names[first], names[second]]} tiles={tiles} compared={versus ? [] : diff_compared} values={diff_values ? diff_values_state : null} versus={versus ? target.label : null} /></div>}
        {numeric?.refused && <div className="qiv-message qiv-pane-message"><strong>No difference</strong><span>{numeric.refused}</span></div>}
        {diff_error && <div className="qiv-message qiv-pane-message">{diff_error}</div>}
      </div>}
      <div className="qiv-stage-notes" style={n_way ? { left: slot(anchor_index).left + 6, bottom: stage_height - slot(anchor_index).top - pane_height + (versus ? 30 : 6), maxWidth: pane_width - 12 } : undefined}>
        {mode === 'difference' && !numeric && !diff_between && <DiffLegend diff={diff} names={n_way ? (versus ? ['each image', target.label] : ['the earlier image', 'the later one']) : [names[first], names[second]]} tiles={tiles} compared={versus ? [] : diff_compared} values={diff_values ? diff_values_state : null} versus={versus && !n_way ? target.label : null} />}
        {!numeric && <ValuesBadge drawn={pixel_source !== 'off' ? values_drawn : null} />}
      </div>
      {mode === 'wipe' && !n_way && <>
        {!names_above && label(first, 'left')}
        {!names_above && label(second, 'right')}
        <div
          className="qiv-wipe"
          style={{ left: wipe * pane_width }}
          role="separator"
          aria-orientation="vertical"
          aria-label="Wipe"
          aria-valuenow={Math.round(100 * wipe)}
          aria-valuemin={0}
          aria-valuemax={100}
          tabIndex={0}
          onKeyDown={event => {
            const step = { ArrowLeft: -0.05, ArrowRight: 0.05 }[event.key];
            if (!step) return;
            event.preventDefault();
            setWipe(w => clamp(w + step, 0, 1));
          }}
          onPointerDown={event => {
            event.stopPropagation();
            event.currentTarget.setPointerCapture?.(event.pointerId);
            wiping.current = true;
          }}
          onPointerMove={onWipeMove}
          onPointerUp={() => { wiping.current = false; }}
          onPointerCancel={() => { wiping.current = false; }}
        >
          <div className="qiv-wipe-handle"><Icon icon="arrows-horizontal" size={14} /></div>
        </div>
      </>}
      {mode === 'single' && !n_way && !names_above && label(first, 'left')}
      <Minimap controller={controller} image={hidden ? images[first] : images.a} size={size_a} />
    </div>
    {out && place(out.tools, 'qiv-tool-groups', <OwnIcons value={out.icons ?? null}>
      {/* the app's place for it: another viewer may put its own there */}
      {out.sensor ? <div ref={out.sensor.place} className="qiv-sensor-place"/> : sensor_tool}
      {tool_groups.map(([title, tools]) => <div key={title} className="qiv-tool-group" role="group" aria-label={title}>
        <span className="qiv-tool-title" aria-hidden="true">{title}</span>
        <div>{tools}</div>
      </div>)}
    </OwnIcons>)}
    {out?.sensor?.element && createPortal(<OwnIcons value={out.icons ?? null}>{sensor_tool}</OwnIcons>, out.sensor.element)}
    {out && place(out.values, 'qiv-outside-values', n_way && !(show_analysis && images_page) ? <CompareLine entries={entries} main={controller} tiles={tiles} base={base} size={size_text ?? '…'} /> : readout)}
    {valuesBelow && !out && <div className="qiv-footer">
      {readout}
      {size_text && <span className="qiv-footer-size" title="The size of the image, in pixels">{size_text}</span>}
    </div>}
    {show_analysis && !fullscreen && !out && analysis_seen === false && <div className="qiv-analysis-cue-wrap">
      <button
        type="button"
        className="qiv-analysis-cue"
        title="The analysis panel is open under the images: show it (a hides it)"
        onClick={() => revealAnalysis(analysis_panel.current)}
      ><Icon icon="chevron-down" size={14} />{ANALYSIS_BELOW[analysis]}</button>
    </div>}
    {region_page && place(out.analysis, 'qiv-outside-analysis', <OwnIcons value={out.icons ?? null}><RegionsPage
        icon={region_page.icon}
        title={region_page.title}
        menu={<OwnIcons value={null}>{regions_menu({ ...region_page, close: () => {} })}</OwnIcons>}
        strip={region_page.sets.includes(active_set) || (region_page.layers.length > 0 && !active_set && (layer_regions.length > 0 || hidden_note)) ? <OwnIcons value={null}>{regions_strip}{hidden_note}</OwnIcons> : null}
        hint={region_page.sets.length + region_page.layers.length > 0 ? 'The whole image shows. Pick regions on the left to zoom on them.'
          : show_regions === 'presets' ? "The project didn't prepare regions for this image. To add one: zoom on it, then copy the view as a region, for the input's metadata (roi)."
          : 'There are no two images to compare here.'}
      /></OwnIcons>)}
    {show_analysis && (out ? place(out.analysis, 'qiv-outside-analysis', <OwnIcons value={out.icons ?? null}>{analysis_content}</OwnIcons>) : <div ref={analysis_panel} className="qiv-analysis-wrap">{analysis_content}</div>)}
  </div>;
};

// The height of an element, while `enabled`
const useHeight = (ref, enabled) => {
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!enabled || !element) return;
    const measure = () => setHeight(element.offsetHeight);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref, enabled]);
  return height;
};

// Scrolls the page (or the viewer's scrolling parents) to show the analysis panel, its top first when it's taller than
// the window
const revealAnalysis = element => {
  if (!element) return;
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const tall = element.getBoundingClientRect().height > 0.9 * window.innerHeight;
  element.scrollIntoView({ block: tall ? 'start' : 'nearest', behavior: reduce ? 'auto' : 'smooth' });
};

// Whether the analysis panel is in view (null: unknown, or not watched). When users open it (`revealRef` is set), it
// comes into view, and again when it grows (it first says that it reads the images' own values, then shows them), until they
// do something else.
const REVEAL_MS = 10000;
const REVEAL_STOPS = ['wheel', 'touchmove', 'keydown', 'pointerdown'];
const useRevealAnalysis = (ref, enabled, revealRef) => {
  const [seen, setSeen] = useState(null);
  useEffect(() => {
    const element = ref.current;
    if (!enabled || !element) return;
    let timer = null;
    let stop = null;
    // while it scrolls into view, no cue: it'd flash
    let latest = null;
    let quiet = null;
    if (revealRef.current) {
      quiet = setTimeout(() => {
        quiet = null;
        if (latest !== null) setSeen(latest);
      }, 900);
      revealRef.current = false;
      // once the panel drew its first view
      const show = () => {
        const { top, bottom } = element.getBoundingClientRect();
        if (top > window.innerHeight - 48 || bottom > window.innerHeight) revealAnalysis(element);
      };
      timer = setTimeout(() => {
        show();
        if (typeof ResizeObserver === 'undefined') return;
        const resized = new ResizeObserver(show);
        resized.observe(element);
        stop = () => {
          resized.disconnect();
          clearTimeout(timer);
          REVEAL_STOPS.forEach(type => window.removeEventListener(type, stop, true));
        };
        REVEAL_STOPS.forEach(type => window.addEventListener(type, stop, { capture: true, passive: true }));
        timer = setTimeout(stop, REVEAL_MS);
      }, 60);
    }
    if (typeof IntersectionObserver === 'undefined') return () => {
      clearTimeout(timer);
      clearTimeout(quiet);
      stop?.();
    };
    // seen: some of it shows above the window's bottom 40 pixels
    const observer = new IntersectionObserver(([entry]) => {
      latest = entry.isIntersecting;
      if (quiet === null || latest) setSeen(latest);
    }, { rootMargin: '0px 0px -40px 0px' });
    observer.observe(element);
    return () => {
      clearTimeout(timer);
      clearTimeout(quiet);
      stop?.();
      observer.disconnect();
      setSeen(null);
    };
  }, [ref, enabled, revealRef]);
  return seen;
};

// Screen pixels per image pixel, updated as users zoom
const useZoom = controller => {
  const [zoom, setZoom] = useState(null);
  useEffect(() => controller.onDraw(() => {
    const value = controller.imageZoom();
    setZoom(previous => previous !== null && value !== null && Math.abs(previous - value) / value < 0.005 ? previous : value);
  }), [controller]);
  return zoom;
};

export default ImageViewer;
