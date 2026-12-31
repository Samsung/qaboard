// Types of the image viewer's public API. See README.md.
import type { CSSProperties, ReactNode } from 'react';

/**
 * An image: a URL the browser can decode (PNG, JPEG, WebP...), or an object.
 * Extra fields are kept: the viewer gives the image back to your callbacks, e.g. `getPixels`.
 */
export type ImageSource = string | ImageDescriptor;

export interface ImageDescriptor {
  /** A plain image, loaded at once. With `iiif`: what's shown when the IIIF service can't serve the image */
  url?: string;
  /** An IIIF Image API service (the URL without /info.json): streamed tile by tile, for large images */
  iiif?: string;
  /**
   * With `iiif`, for services that need them where cookies don't go (a sandboxed frame, another site), e.g.
   * `{ Authorization: 'Bearer …' }`: sent with info.json and every tile. A function is called for each request
   */
  headers?: Record<string, string> | (() => Record<string, string>);
  /**
   * An image the app draws, e.g. numbers through a colormap: `load` resolves to a canvas of at most 256×256 cells, each of
   * scale×scale pixels (a power of 2), the tile (x, y) starting at pixel (256·scale·x, 256·scale·y)
   */
  tiles?: {
    width: number;
    height: number;
    load: (tile: { scale: number; x: number; y: number }, options: { signal: AbortSignal }) => Promise<HTMLCanvasElement>;
  };
  /** With `tiles`: what identifies what they show. Another key loads the image again */
  key?: string;
  /** Shown on the image, e.g. "new" or "reference" */
  label?: string;
  /** With `outside`: what you have to say about this image, at the right above it. Hidden in blind tests */
  note?: ReactNode;
  /** Which file it is, e.g. "out.png": shown after its label when users also look at another file (compareWith) */
  name?: string;
  /** A link to the original file, offered in the copy menu */
  href?: string;
  /**
   * A small version of the image, e.g. its thumbnail, shown in its place until its pixels are there. larger: another one,
   * asked for when the image takes more than a moment. width, height: the image's own, when they're known: the viewer
   * then has its proportions from the start
   */
  placeholder?: { url: string; larger?: string; width?: number; height?: number };
  /** With more than two images: false when users can't make it the baseline by clicking its name */
  canAnchor?: boolean;
  /**
   * false when what the viewer shows isn't the image's values (e.g. a raw image an image server renders into RGB):
   * the app's `getLevelsTile` isn't asked for it, the adjustments apply to what shows
   */
  levelsFromValues?: boolean;
  [key: string]: unknown;
}

/** An image users can compare with instead of the reference */
export interface CompareWithItem {
  id: string;
  image: ImageSource;
  /** Shown on the image and in the menu. Default: the image's label, else the id. Folders (before a /) are muted in the menu. */
  label?: string;
  /**
   * Whose image it is, e.g. the new run or the reference: shown before the label, in its color. With several sources,
   * the menu asks whose images to list
   */
  source?: { id: string; label: string; color?: string; textColor?: string };
  /** The menu lists the items by group, in the order the groups first appear, e.g. "Suggested", "This run" */
  group?: string;
  /** Under the label in the menu, e.g. why it's suggested */
  detail?: string;
  /** On hover in the menu */
  title?: string;
  /** Listed, but can't be picked: `detail` says why */
  unavailable?: boolean;
  /** Unavailable because the app is still looking for it */
  loading?: boolean;
}

/** In `more`: an image that keeps its tile while the app looks for it, or when there is none */
export interface ImagePlaceholder {
  label?: string;
  color?: string;
  textColor?: string;
  /** Still loading: the tile shows a spinner */
  loading?: boolean;
  /** Why there is no image, shown in its tile, e.g. "No out.png in v1.2" */
  missing?: string;
}

export type Mode = 'side-by-side' | 'wipe' | 'single' | 'difference';

export type DiffMethod = 'absolute' | 'signed' | 'perceptual' | 'deltaE' | 'exact';

/** What a cell of getDiffTile keeps of its pixels' differences: the largest, their root mean square, or their mean */
export type DiffAggregation = 'max' | 'rms' | 'mean';

/** With a reference, what the image picked in compareWith is: in its place, next to it, or what both are compared with */
export type ComparedAs = 'image' | 'beside' | 'target';

export interface DiffSettings {
  method: DiffMethod;
  /** "absolute" and "signed": how much the difference is amplified */
  gain?: number;
  /** "perceptual" (a fraction, e.g. 0.05) and "deltaE" (e.g. 5): the difference shown with the colormap's last color */
  max?: number;
  /** "log": small differences get more of the colors (1% of the setting shows like 15% on the linear scale). Linear without it. For the methods with a setting */
  scale?: 'log';
  /** With getDiffTile, in "absolute": what a point shows zoomed out of the differences of the pixels under it. "max" by default */
  aggregation?: DiffAggregation;
  /** "between": the images on each side of the difference (the default), or "alone" */
  layout?: 'between' | 'alone';
}

/** The adjustments the app applies to the images' own values (getLevelsTile), in this order */
export interface Tone {
  channel: 'rgb' | 'r' | 'g' | 'b' | 'luma';
  exposure: number;
  gamma: number;
  brightness: number;
  contrast: number;
}

export interface Adjustments {
  /** A gain of 2^exposure (stops, EV), applied first */
  exposure?: number;
  /** Added to each channel, from -255 to 255 */
  brightness?: number;
  /** Around mid-gray */
  contrast?: number;
  /** Over 1 brightens the shadows */
  gamma?: number;
  /** Unsharp masking, from 0 to 2 */
  sharpen?: number;
  /** One channel as gray levels */
  channel?: 'rgb' | 'r' | 'g' | 'b' | 'luma';
  /** A colormap for the gray levels */
  falseColor?: 'turbo' | 'viridis' | 'inferno' | null;
  invert?: boolean;
}

/** A region of interest, in the pixels of the image, or of an image of size imageWidth x imageHeight (it's scaled) */
export interface Region {
  x: number;
  y: number;
  w: number;
  h: number;
  label?: string;
  /** A CSS color, e.g. how much the images differ there */
  color?: string;
  imageWidth?: number;
  imageHeight?: number;
  /** In a layer: its color when the image has no other layer with regions, e.g. its label's */
  labelColor?: string;
  /** In a layer: what users can hide it by (`layerFilters`) */
  labels?: string[];
  score?: number;
  /** Why it's there and what to look at, with line breaks: shown when users point at it, and select it */
  description?: string;
  /** What it says about itself, under the thumbnails when it's shown, e.g. an annotation's */
  detail?: string;
  tags?: string[];
  fields?: Record<string, string | number>;
  /** A link, e.g. to the region in the app it comes from */
  href?: string;
  hrefLabel?: string;
}

export interface RegionSet {
  id: string;
  label: string;
  description?: string;
  /** undefined until loaded */
  regions?: Region[];
  loading?: boolean;
  error?: string;
  /** Finds the regions, e.g. by asking a server. Called when users pick the set and it has no regions. */
  load?: () => void;
  /** Shown when the set has no regions, e.g. "No difference found". Default: "No regions" */
  empty?: string;
  /** The app's settings of the set, shown next to its name above the regions, e.g. the size of the differences */
  settings?: ReactNode;
  /** Its section in the regions menu. Default: "Regions of interest" */
  section?: string;
  /** Picking it shows the whole image with all its regions outlined, not its first region, e.g. annotations */
  overview?: boolean;
  /** Where the images differ: with `outside`, these sets have their own button and page */
  difference?: boolean;
  /** The regions button says when it has regions, e.g. "4 annotations" (noun, default "regions") */
  announce?: boolean;
  noun?: string;
  /** How many regions it says it has, when it shows only some, e.g. the annotations of the groups users picked */
  total?: number;
}

/** Regions that show together with other layers', on or off, e.g. the ground truth and a detector's boxes */
export interface RegionLayer {
  id: string;
  label: string;
  /** Whose it is, after its name, e.g. "by Bob" */
  owner?: string;
  description?: string;
  /** Its section in the Layers menu. Default: "Layers" */
  section?: string;
  /** Layers of the same group are listed under it, and checked together */
  group?: string;
  /** Its regions' (a CSS color), but for those with their own */
  color?: string;
  /** Default: solid */
  line?: 'solid' | 'dashed' | 'dotted';
  regions?: Region[];
  /** Users look for its regions, e.g. what a detector found: when they turn it off, the viewer says that it's hidden */
  expected?: boolean;
  loading?: boolean;
  error?: string;
  /** The viewer opens on its first region when it's the only layer shown */
  focus?: boolean;
}

/** What users hide in all the layers: the regions with one of these `labels`, and those with a lower `score` */
export interface LayerFilters {
  hiddenLabels: string[];
  minScore: number;
}

/** What users changed: the layers, and the group if they checked one */
export interface LayersChange {
  shown: boolean;
  layers: string[];
  group?: string;
}

/** A rectangle in whole pixels: x, y its top-left corner, w and h at least 1 */
export interface RegionRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * A region users can select, move and resize on the image (see `editableRegions`). Like a Region, it's in the pixels of
 * the image shown, or of an image of size imageWidth x imageHeight: it's scaled, and edits stay in its own pixels.
 */
export interface EditableRegion extends Region {
  /** What identifies it in the callbacks */
  id: string | number;
  /** Shown, and selectable, without handles: users can't move or resize it */
  readOnly?: boolean;
  /** Picked with others, e.g. to delete or label them together (see `onRegionToggle`): marked on the image */
  ticked?: boolean;
}

/** A rectangle drawn by users, in the pixels of the image shown, whose size it says */
export interface DrawnRegion extends RegionRect {
  imageWidth: number;
  imageHeight: number;
}

/** A blind test: what the image (`image`, not `reference`) is called, and whether users revealed which is which */
export interface BlindTest {
  a: 'A' | 'B';
  revealed?: boolean;
}

/** An action of the app in the regions menu, e.g. finding the regions of all the images of a page */
export interface RegionAction {
  id: string;
  label: string;
  /** One of the viewer's icons, e.g. "search" (icons.js) */
  icon?: string;
  title?: string;
  onClick: () => void;
}

export interface PixelRegion {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** The values of a region: flat, row by row and channel by channel (a typed array is best) */
export interface PixelData {
  data: ArrayLike<number>;
  width: number;
  height: number;
  /** By default, data.length / (width * height) */
  channels?: number;
  /** What the values are, e.g. "I;16" or "RGB;10" */
  mode?: string;
  /** What the image's metadata says about its sensor, for the analysis of raw images */
  sensor?: SensorInfo;
}

/**
 * Which channel each value is in: the pixels' own channels (the first `count`), or, in a single plane (an image with
 * channels: the first, or the largest of the first 3), pixel (x, y) in channel cells[(y % period) * period + x % period]
 * (-1: none)
 */
export type ImageAnalysisLayout =
  | { kind: 'channels'; count: number }
  | { kind: 'cfa'; period: number; cells: number[]; plane: 'first' | 'max' };

export interface ImageAnalysisRequest {
  region: PixelRegion;
  layout: ImageAnalysisLayout;
  /** The levels known, for the shares of values at or below black (low) and at or above white (high) */
  black: number | null;
  white: number | null;
}

/** A histogram's bins: from edges[k] (included) to edges[k + 1], counts per channel. c: the log scale's constant, log10(1 + v / c) */
export interface HistogramBins {
  edges: number[];
  counts: number[][];
  c?: number;
}

/** A profile along x or y: its positions, and per position, channel by channel (stride channels), the values' mean, std, min and max */
export interface ValuesProfile {
  length: number;
  stride: number;
  x: number[];
  mean: number[];
  std: number[];
  min: number[];
  max: number[];
}

/** What QA-Board's server answers (backend/backend/image_analysis.py) */
export interface ImageAnalysis {
  /** The region, cut at the image's edges */
  region?: PixelRegion;
  /** Whether the values are integers counted exactly (one bin per value when there are few) */
  integers: boolean;
  /** The lowest and highest values */
  range: [number, number];
  /** Per channel, or null without values */
  stats: ({ count: number; mean: number; std: number; min: number; p1: number; median: number; p99: number; max: number; low: number | null; high: number | null } | null)[];
  /** From min(0, the lowest value) to the highest value or white, whichever is higher. log: evenly spaced in log10(1 + v / c), null with negative values */
  histograms: { linear: HistogramBins; log: HistogramBins | null };
  /** Positions every `period` pixels for a CFA (every channel has values in each), merged to at most about 1000 */
  columns: ValuesProfile;
  rows: ValuesProfile;
}

export interface ImageHighlightRequest {
  region: PixelRegion;
  layout: ImageAnalysisLayout;
  lo: number;
  hi: number;
  /** Per channel: whether its values are compared. A pixel is in the range when its channel is shown and its value in it (the pixels' own channels: all those shown are) */
  shown: boolean[];
  /** About how many cells the mask may have */
  maxPixels: number;
}

/** A mask of the region at (x, y), w x h cells of scale x scale pixels: each cell's share of pixels in the range and out of it, 0 to 255 */
export interface ImageHighlight {
  x: number;
  y: number;
  w: number;
  h: number;
  scale: number;
  inside: Uint8Array;
  outside: Uint8Array;
  /** The pixels in the range, and those with a value */
  selected: number;
  total: number;
}

/** A color filter array: the colors of its 2x2 cells row by row, the size of a cell in pixels, where the cells start */
export interface Cfa {
  pattern: 'RGGB' | 'GRBG' | 'GBRG' | 'BGGR';
  /** 1: Bayer, 2: Tetra (Quad Bayer), 3: Nona, 4: 16-cell… up to 9 */
  block?: number;
  /** Pixel (x, y) is in cell ((x + offset.x) / block). Default: { x: 0, y: 0 }, the pattern starts at the file's first pixel */
  offset?: { x: number; y: number };
}

/** What an image's metadata says about its sensor. Any field can be missing: the viewer guesses the CFA from the pixels. */
export interface SensorInfo {
  cfa?: Cfa;
  bitDepth?: number;
  blackLevel?: number;
  /** By default 2^bitDepth - 1 */
  whiteLevel?: number;
  /** No CFA: monochrome */
  mono?: boolean;
  /** Where the file was cut from a larger image */
  crop?: { x: number; y: number; fullWidth: number; fullHeight: number };
  /** Where it comes from, shown to users, e.g. "the file's header" */
  source?: string;
  /** The metadata's fields used, shown to users */
  fields?: Record<string, unknown>;
}

/** What users set about the sensor: it wins over the metadata and the guess. Missing fields are automatic. */
export interface SensorSetting {
  kind?: 'auto' | 'mosaic' | 'mono';
  pattern?: Cfa['pattern'] | null;
  block?: number | null;
  offset?: { x: number; y: number } | null;
  blackLevel?: number | null;
  /** How the channels are grouped: R G B, R Gr Gb B, or each sub-pixel of the cells. Default: 'cfa' */
  grouping?: 'rgb' | 'cfa' | 'sub';
}

/** The values of a region, as rows of pixels */
export interface PixelRows {
  /** The rows of the region, each pixel a number or its channels: like numpy's image[y:y+h, x:x+w].tolist() */
  values: (number | number[])[][];
  /** What the values are, e.g. "I;16" or "RGB" */
  mode?: string;
  sensor?: SensorInfo;
}

export type Pixels = PixelData | PixelRows;

/** The values written on the pixels: the image's own (with getPixels), the displayed 8-bit ones, or none */
export type PixelValuesSource = 'image' | 'display' | 'off';

export type AnalysisView = 'histogram' | 'profiles' | 'stats';

export interface ImageViewerProps {
  /** The image */
  image: ImageSource;
  /** What it's compared with. Without it, the viewer shows the image alone. Its `detail` says what it is in the "vs" menu. */
  reference?: ImageSource | null;
  /**
   * More images to compare, after the reference: with them, each image shows in a tile, compared with the baseline (`anchor`).
   * Their `color` and `textColor` color their names. A placeholder keeps its tile while its image loads, or is missing.
   */
  more?: Array<ImageSource | ImagePlaceholder>;
  /** With `more`: the image the others are compared with, by its place (0: the image, 1: the reference, then `more`) */
  anchor?: number;
  defaultAnchor?: number;
  onAnchorChange?: (index: number) => void;
  /** With `more`: the image shown in single mode, by its place */
  shown?: number;
  defaultShown?: number;
  onShownChange?: (index: number) => void;
  /** Whether the values under the pointer show (with `more`: of every image, and how far apart the images are) */
  details?: boolean;
  defaultDetails?: boolean;
  onDetailsChange?: (shown: boolean) => void;
  /** With `more`, the images in one row. The toolbar shows when users ask for it: e.g. for the rows of a contact sheet */
  compact?: boolean;
  /** With `compact`: a button on the images to leave it calls this with `false` */
  onCompactChange?: (compact: boolean) => void;
  /** The secondary tools (zoom, regions, adjustments, copy...) and the hints show only while the pointer is over the
   * viewer or it has the focus; the comparison modes, full screen and what's on (e.g. adjusted colors) always show.
   * E.g. for pages with many viewers. Not in full screen */
  quietToolbar?: boolean;

  /** The values under the pointer show on a line under the images, with the images' size, instead of above them */
  valuesBelow?: boolean;

  /**
   * Elements of the app where the viewer puts its tools (in groups, with captions), the values under the pointer and the analysis
   * panel, instead of around its images, e.g. one toolbar for the viewer selected. null: they don't show. Not in the viewer's own full
   * screen: with `fullScreen`, the app's page goes full screen instead, with `f`: the app has its own button
   */
  outside?: { tools: Element | null; values: Element | null; analysis: Element | null; icons?: Record<string, ReactNode>; gap?: number; evenly?: boolean; tileColors?: { color: string; textColor: string }[]; onStageSize?: (width: number, height: number) => void; showRegions?: false | 'presets' | 'differences'; onShowRegionsChange?: (show: false | 'presets' | 'differences') => void; fullScreen?: { on: boolean; onChange: (on: boolean) => Promise<void> | void } } | null;

  /** Other images users can compare the image with instead of the reference, e.g. its ground truth: picked in the "vs" menu */
  compareWith?: CompareWithItem[];
  /** The id of the item of compareWith the image is compared with, null for the reference. Controlled with onComparedChange, or not */
  compared?: string | null;
  /** Users can also add images of compareWith next to those compared, one by one, up to this many images in all */
  maxImages?: number | null;
  /** The ids of those they added. Controlled with onAddedChange, or not */
  added?: string[];
  onAddedChange?: (ids: string[]) => void;
  defaultCompared?: string | null;
  onComparedChange?: (id: string | null) => void;
  /**
   * With a reference, what the image picked is: 'image' (the default) shows it instead of the reference, 'beside'
   * next to the image and its reference (with more than two images, 'image' does too), 'target'
   * compares both images with it, e.g. their input or a ground truth: in "difference", each shows as its difference
   * with it, and the middle shows which is further. Controlled with onComparedAsChange, or not
   */
  comparedAs?: ComparedAs;
  defaultComparedAs?: ComparedAs;
  onComparedAsChange?: (as: ComparedAs) => void;
  /** Where a pick applies, e.g. every run of a page or one: shown under "Apply to" in the menu when there are several */
  compareScopes?: { value: string; label: string; title?: string; phrase?: string }[];
  /** Controlled with onCompareScopeChange, or not: the first scope by default */
  compareScope?: string;
  onCompareScopeChange?: (scope: string) => void;
  /** Next to what's compared with, in the toolbar, e.g. "this run" */
  comparedNote?: string;

  /** How the images are compared: controlled with onModeChange, or not, from defaultMode */
  mode?: Mode;
  defaultMode?: Mode;
  onModeChange?: (mode: Mode) => void;

  /** How the difference is computed and shown, in the "difference" mode */
  diff?: DiffSettings;
  defaultDiff?: DiffSettings;
  onDiffChange?: (diff: DiffSettings) => void;

  /** Display adjustments, applied to both images */
  adjustments?: Adjustments;
  defaultAdjustments?: Adjustments;
  onAdjustmentsChange?: (adjustments: Adjustments) => void;

  /** The values written on the pixels when zoomed in enough. 'image' needs getPixels, else they're the displayed ones. Default: 'image' */
  pixelValues?: PixelValuesSource;
  defaultPixelValues?: PixelValuesSource;
  onPixelValuesChange?: (source: PixelValuesSource) => void;

  /**
   * The view of the analysis panel under the images: 'histogram', 'profiles' (rows and columns) or 'stats'. Without it,
   * the viewer remembers the view picked last for the page. Whether the panel shows is for each viewer (a).
   */
  analysis?: AnalysisView;
  defaultAnalysis?: AnalysisView;
  /** Whether the analysis panel is open when the viewer first shows. Default: false */
  defaultShowAnalysis?: boolean;
  /** The same, controlled with onShowAnalysisChange */
  showAnalysis?: boolean;
  onShowAnalysisChange?: (shows: boolean) => void;
  onAnalysisChange?: (view: AnalysisView) => void;
  /** What the analysis measures: the displayed values, or the image's own ('image', needs getPixels), per channel of its sensor. Default: 'display' */
  analysisValues?: 'display' | 'image';
  defaultAnalysisValues?: 'display' | 'image';
  onAnalysisValuesChange?: (values: 'display' | 'image') => void;
  /** What users set about the images' sensor (CFA, black level…): control it to remember it, e.g. per project */
  sensor?: SensorSetting;
  defaultSensor?: SensorSetting;
  onSensorChange?: (sensor: SensorSetting) => void;
  /** Where what users set of the sensor is remembered, shown to them, e.g. "for the project" */
  sensorRemembered?: string;

  /** Viewers with the same key, showing images of the same aspect ratio, zoom and pan together */
  syncKey?: string | null;

  /** Regions of interest users can step through */
  regionSets?: RegionSet[];
  /** The set shown (null: the full image), controlled with onRegionSetChange, e.g. the same for several viewers, or not, from defaultRegionSet */
  regionSet?: string | null;
  /** The id of the set shown first, e.g. "presets" */
  defaultRegionSet?: string | null;
  onRegionSetChange?: (id: string | null) => void;
  /** Regions that show together, each layer on or off */
  layers?: RegionLayer[];
  /** The ids of the layers on, controlled with onShownLayersChange, or not */
  shownLayers?: string[];
  defaultShownLayers?: string[];
  onShownLayersChange?: (ids: string[], change: LayersChange) => void;
  /** Groups listed even with one layer, e.g. those users turned on: layers added to them later show too */
  layerGroupsKept?: string[];
  /** Users ask for the layers shown by default: with it, the menu offers it */
  onLayersReset?: () => void;
  /** What the menu calls it. Default: "Back to the default" */
  layersResetText?: string;
  /** What the layers' button says, e.g. "3 sets of annotations". Default: how many show, "Layers 1/3" */
  layersText?: string;
  /** The labels and scores hidden, controlled with onLayerFiltersChange, or not */
  layerFilters?: LayerFilters;
  defaultLayerFilters?: LayerFilters;
  onLayerFiltersChange?: (filters: LayerFilters) => void;
  /** The app's actions in the regions menu */
  regionActions?: RegionAction[];

  /**
   * Editable regions (opt-in), on the first image: users select one with a click (again: the next one under it), move it by dragging,
   * resize it by its handles or sides, move it with the arrows (Shift: 10 pixels), delete it with Delete, unselect it with Esc.
   * Read-only ones show without handles. The viewer doesn't keep them: update them from the callbacks.
   */
  editableRegions?: EditableRegion[];
  /** The id of the selected editable region (null: none), controlled with onRegionSelect, or not */
  selectedRegion?: string | number | null;
  defaultSelectedRegion?: string | number | null;
  onRegionSelect?: (id: string | number | null) => void;
  /** The region your app points at, e.g. the row under the mouse in a list: it's highlighted on the image */
  hoveredRegion?: string | number | null;
  /** The region under the mouse on the image (null: none) */
  onRegionHover?: (id: string | number | null) => void;
  /**
   * Whether users draw a rectangle by dragging on the image, or with two clicks (r, or the Draw button, toggles it; Esc stops),
   * controlled with onDrawingChange, or not. Needs onRegionCreate.
   */
  drawing?: boolean;
  defaultDrawing?: boolean;
  onDrawingChange?: (drawing: boolean) => void;
  /** Drawing goes on after a rectangle. Default: false, it stops */
  keepDrawing?: boolean;
  /** What the next rectangle will be: shown next to the pointer while drawing, and on what's drawn */
  drawingLabel?: { text: string; color?: string } | null;
  /**
   * A rectangle drawn, in the pixels of the image shown (whole, inside it). With it, the toolbar has a Draw button. Return the new region's id,
   * if you know it: it's selected (you do it when you control `selectedRegion`), and the rectangle stays until `editableRegions` has it.
   */
  onRegionCreate?: (region: DrawnRegion) => string | number | null | void;
  /**
   * A region moved or resized, in its own pixels (whole, inside its image): once users release it, stop pressing the arrows for a
   * moment or do something else
   */
  onRegionChange?: (id: string | number, rect: RegionRect, details: { reason: 'move' | 'resize' | 'nudge' }) => void;
  /** Users pressed Delete on the selected region */
  onRegionDelete?: (id: string | number) => void;
  /** Ctrl+D, or Alt+drag: a copy of the region goes at `rect`, in the region's pixels. Select it if you control `selectedRegion` */
  onRegionDuplicate?: (id: string | number, rect: RegionRect) => string | number | null | void;
  /** Ctrl+C on the selected region. Not when text is selected: the browser copies it */
  onRegionCopy?: (id: string | number) => void;
  /** Ctrl+V. Return false when there's nothing to paste */
  onRegionPaste?: () => boolean | void;
  /** Shift+click on a region: tick it, or not (its `ticked`) */
  onRegionToggle?: (id: string | number) => void;
  /** Enter, or a double-click: users want to edit what's said of the region */
  onRegionEdit?: (id: string | number) => void;
  /** The keys 1 to 9: return true when you use it, e.g. to label the selected region. Else 1 to 4 pick the mode */
  onRegionLabelKey?: (digit: number) => boolean;
  /**
   * What shows next to the selected region, e.g. its label or a field to edit it. Placed by the viewer: under the region, else above, beside,
   * or in a corner; hidden during drags. Give a stable function: it's called again when it or the region changes. The content stays mounted when
   * another region is selected, or when the region gets another id (what's typed isn't lost): give it a `key` to start afresh.
   */
  renderSelectedRegion?: (region: EditableRegion) => ReactNode;
  /** Shows a region: zooms and pans to it. Give a new object to do it again */
  focusRegion?: { id: string | number } | null;
  /** Users pressed Ctrl+Z (or Cmd+Z), or the button: undo the last change of the regions. A move with the arrows not reported yet comes first, with onRegionChange */
  onUndo?: () => void;
  /** Ctrl+Shift+Z, Ctrl+Y, or the button */
  onRedo?: () => void;
  /** Whether the buttons are enabled. Default: true */
  canUndo?: boolean;
  canRedo?: boolean;
  /** The size of the first image, once known and when it changes */
  onImageSize?: (size: { width: number; height: number }) => void;
  /** Why the first image doesn't show, when it fails: e.g. to show another version of it */
  onImageError?: (error: { message: string; url?: string; details?: string }) => void;

  /** The reference shows first (left, or in single mode), controlled with onSwappedChange, e.g. for every viewer of a page */
  swapped?: boolean;
  defaultSwapped?: boolean;
  onSwappedChange?: (swapped: boolean) => void;

  /**
   * A blind test: the images are called A and B. Without it, the viewer runs its own (h, or the Blind test button).
   * Controlled, the viewer asks with onBlindTestChange: 'start' (show the images in a random order with `swapped`, the
   * first one called A), 'reveal', then 'end'.
   */
  blindTest?: BlindTest | null;
  onBlindTestChange?: (action: 'start' | 'reveal' | 'end') => void;

  /**
   * The images' own values, e.g. raw or 16-bit, shown under the pointer and on the pixels.
   * Asked by tiles of 64x64 pixels (cut at the image's edges), kept, and cancelled with the signal when no longer needed.
   * Without it, the viewer shows the displayed 8-bit RGB values.
   */
  getPixels?: (image: ImageDescriptor, region: PixelRegion, options: { signal: AbortSignal }) => Promise<Pixels>;
  /**
   * The analysis of the images' own values over a region (the analysis panel's "Image values"), computed by the app, e.g.
   * on its server over all the pixels. Without it, the viewer reads the region with getPixels: large views in strips.
   * getPixels is still needed: the viewer reads a patch of 256x256 with it to guess the sensor.
   */
  getImageAnalysis?: (image: ImageDescriptor, request: ImageAnalysisRequest, options: { signal: AbortSignal }) => Promise<ImageAnalysis | null>;
  /** With getImageAnalysis: the pixels of the region in a range of values, to highlight them */
  getImageHighlight?: (image: ImageDescriptor, request: ImageHighlightRequest, options: { signal: AbortSignal }) => Promise<ImageHighlight>;
  /**
   * The display adjustments' tone (channel, exposure, gamma, brightness, contrast) applied by the app to the images' own
   * values, for images with more than 8 bits: a tile of 256x256 cells, each scale x scale pixels of the image (scale: a
   * power of 2), at tile (x, y). Resolves to what to draw, e.g. an ImageBitmap. The viewer shows its 8-bit rendering
   * meanwhile, and the tiles once every tile in view arrived. Needs getPixels (to know which images have more than 8 bits).
   */
  getLevelsTile?: (image: ImageDescriptor, tile: { scale: number; x: number; y: number; tone: Tone }, options: { signal: AbortSignal }) => Promise<CanvasImageSource>;
  /**
   * The difference of two images' own values in each cell of a tile (as getLevelsTile's), per RGB channel (gray
   * repeated), coded in 8 bits on a log scale (serverTiles.js DIFFERENCES). For images of the same size. aggregation:
   * what a cell keeps of its pixels' differences, the largest ('max', asked unless users pick another in "absolute"),
   * their root mean square, or their mean.
   */
  getDiffTile?: (image: ImageDescriptor, other: ImageDescriptor, tile: { scale: number; x: number; y: number; aggregation: DiffAggregation }, options: { signal: AbortSignal }) => Promise<{ width: number; height: number; codes: Uint8Array }>;
  /** For images drawn from numbers (`tiles`): their difference is your app's, or `refused` says why there's none. See README.md */
  numeric?: {
    getDifferenceTile: (first: ImageDescriptor, second: ImageDescriptor, tile: { scale: number; x: number; y: number }, options: { signal: AbortSignal }) => Promise<HTMLCanvasElement>;
    /** What the difference depends on besides the images, e.g. its scale */
    differenceKey: string;
    refused?: string | null;
    /** Above the images, instead of the values under the pointer */
    renderHeader?: (props: Record<string, unknown>) => ReactNode;
  } | null;
  /** Without getPixels: why the images' own values aren't available, e.g. "Sign in to read the images' own values" */
  imageValuesUnavailable?: string;
  /** Told when users use a feature: 'pixel_pin', 'flip' (through more than two images), 'histogram' or 'analysis' (the panel opens). Apps count usage with it */
  onUse?: (feature: 'pixel_pin' | 'flip' | 'histogram' | 'analysis') => void;
  /**
   * Told the region of the image in view, in its pixels, with the image's size, once users stop zooming and panning.
   * Give a stable function (e.g. useCallback): a new one starts over
   */
  onViewChange?: (view: { x: number; y: number; w: number; h: number; width: number; height: number }) => void;

  /** The highest the images can be, in CSS pixels, or a function of the window's height. Default: h => h - 160 */
  maxHeight?: number | ((windowHeight: number) => number);
  /** By default, the system's. Or theme with the CSS variables, see README.md. */
  theme?: 'light' | 'dark';
  /** Shown in the toolbar, after the comparison controls */
  notice?: ReactNode;
  /** Shown in the toolbar, before the tools */
  toolbarExtra?: ReactNode;
  className?: string;
  style?: CSSProperties;
}

export declare const ImageViewer: (props: ImageViewerProps) => ReactNode;
export default ImageViewer;

export declare const MODES: { value: Mode; label: string; icon: string; title: string }[];
export declare const DEFAULT_MODE: Mode;

export declare const DIFF_METHODS: Record<DiffMethod, {
  label: string;
  title: string;
  description: string;
  setting: 'gain' | 'max' | null;
  values: number[];
  default: number | null;
  format: (value: number) => string;
}>;
export declare const DEFAULT_DIFF: DiffSettings;
/** The aggregations of getDiffTile users pick from, in "absolute" */
export declare const AGGREGATIONS: Record<DiffAggregation, { label: string; title: string; description: string }>;
export declare function normalizeDiff(diff?: Partial<DiffSettings>): DiffSettings;
/** The difference of two displayed pixels ([r, g, b, a?], 0-255) */
export declare function diffAt(diff: Partial<DiffSettings> | undefined, a: number[], b: number[]): {
  delta: number[];
  value: number | null;
  amount: number;
};

export declare const DEFAULT_ADJUSTMENTS: Required<Adjustments>;
export declare function normalizeAdjustments(adjustments?: Adjustments): Required<Adjustments>;

/** The URL of the IIIF service of a file on an IIIF server whose identifiers are paths: slashes are encoded */
export declare function iiifUrl(server: string, identifier: string): string;
/** Loads an image's size, and its OpenSeadragon tile source */
export declare function openImage(image: ImageSource, options?: { signal?: AbortSignal }): Promise<{ width: number; height: number; tileSource: unknown }>;
/** A small version of an IIIF image, or of a region of it. null for other images. */
export declare function thumbnailUrl(image: ImageSource, region?: Region | null, height?: number): string | null;

export declare function regionAsYaml(region: Region, size: { width: number; height: number }): string;
export declare function scaleRegion(region: Region, size: { width: number; height: number }): Region;
export declare function clipRegion(region: Region, size: { width: number; height: number }): Region | null;
/** A rectangle in the middle of an image, `fraction` of its size (default a quarter): e.g. for an "Add region" button */
export declare function centeredRect(size: { width: number; height: number }, fraction?: number): RegionRect;
/** In whole pixels, at least 1x1, inside an image of that size when it's given */
export declare function clampRect(rect: RegionRect, size?: { width: number; height: number }): RegionRect;
/** Whole pixels: the edges are rounded */
export declare function snapRect(rect: RegionRect): RegionRect;
