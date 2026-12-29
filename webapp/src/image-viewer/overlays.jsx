// What the viewer draws over the images: their difference, the values highlighted from the histogram, the pixel values,
// crosshairs, a minimap.
import { useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import { pixelDensityRatio } from './comparison';
import { renderDiff } from './diffRenderer';
import { drawHighlight } from './highlightRenderer';
import { HIGHLIGHT } from './histogram';
import { MASK } from './imageAnalysis';
import { LINES, isDark } from './layers';
import { cellFont, formatNumber, formatSigned, MIN_CELL, subtractValues, textColorOn, visiblePixels } from './pixels';
import { clipRegion } from './regions';
import { onTiles } from './serverTiles';
import { imageKey, thumbnailUrl } from './sources';

// Redraws after the viewers draw (once per frame), and when `deps` change
export const useRedraw = (controller, draw, deps) => {
  const redraw = useEffectEvent(draw);
  useEffect(() => controller.onDraw(() => redraw()), [controller]);
  // oxlint-disable-next-line react/exhaustive-deps
  useEffect(() => redraw(), deps);
};

export const sizeCanvas = (canvas, width, height, ratio) => {
  const w = Math.max(1, Math.round(width * ratio));
  const h = Math.max(1, Math.round(height * ratio));
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
};


// The difference of the two images, as displayed. Computed only while `active`.
// order: the images as they show, ['a', 'b'] or ['b', 'a']: the difference is the first − the second
// maskRef: where the images' own values differ, from the app (DiffValuesLayer): drawn again when its tiles arrive
// versus, if given: { controller, pane }, the viewer of what both images are compared with (their target), in step
// with this one. Once it shows the same region, the difference of the images' errors against it shows (diffRenderer.js);
// until then, nothing new. `versus: null` waits for it.
const near = (x, y) => Math.abs(x - y) <= 1e-6 * Math.max(1, Math.abs(x), Math.abs(y));
const sameViewport = (a, b) => !!a && !!b && near(a.zoom, b.zoom) && near(a.center.x, b.center.x) && near(a.center.y, b.center.y);
const maskOf = (maskRef, target, a, b) => target ? null : maskRef?.current?.(Math.min(a.width, b.width), Math.min(a.height, b.height)) ?? null;
export const DiffLayer = ({ controller, order = ['a', 'b'], diff, active, width, height, canvasRef, onError, maskRef, versus }) => {
  const canvas = useRef(null);
  useLayoutEffect(() => {
    if (canvasRef) canvasRef.current = canvas.current;
  });
  const draw = () => {
    const a = controller.canvas(order[0]);
    const b = controller.canvas(order[1]);
    if (!active || !a || !b || !canvas.current) return;
    // until both viewers drew the same region
    if (!controller.aligned()) return;
    const target = versus ? versus.controller.canvas(versus.pane) : null;
    // the target isn't there yet: nothing rather than the images' own difference
    if (versus !== undefined && (!target || target.width !== a.width || target.height !== a.height
      || !sameViewport(versus.controller.viewportOf(versus.pane), controller.viewportOf(order[0])))) return;
    try {
      const mask = maskOf(maskRef, target, a, b);
      renderDiff(canvas.current, a, b, diff, mask, target);
      onError(null);
    } catch (error) {
      onError(error.message);
    }
  };
  useRedraw(controller, draw, [active, diff?.method, diff?.gain, diff?.max, diff?.scale, width, height, order.join(), versus?.controller, versus?.pane]);
  const redraw = useEffectEvent(draw);
  useEffect(() => maskRef ? onTiles(() => redraw()) : undefined, [maskRef]);
  const versus_controller = versus?.controller;
  useEffect(() => versus_controller?.onDraw(() => redraw()), [versus_controller]);
  return <canvas ref={canvas} className="qiv-diff" style={{ width, height }} />;
};


// The pixels of a pane within a range of values, picked on the histogram: { lo, hi, channels }, or null
export const HighlightLayer = ({ controller, pane, highlight, active, width, height }) => {
  const canvas = useRef(null);
  const shown = !!highlight && active;
  useRedraw(controller, () => {
    const source = controller.canvas(pane);
    if (!shown || !source || !canvas.current) return;
    try {
      drawHighlight(canvas.current, source, highlight, pixelDensityRatio());
    } catch {
      // the image server doesn't send CORS headers: the histogram says so
    }
  }, [shown, highlight?.lo, highlight?.hi, highlight?.channels.join(), highlight?.any, width, height]);
  if (!shown) return null;
  return <canvas ref={canvas} className="qiv-highlight" style={{ width, height }} />;
};


// The pixels of a pane's image within a range of its own values (raw, 16-bit…), picked on the histogram of the image
// values: the mask of the pixels read (highlightMask in imageAnalysis.js), or the app's (highlightFromApp), in the
// image's pixels. It follows the image as users pan and zoom; the pixels not read show as they are.
const rgba = ([r, g, b, a]) => `rgba(${r}, ${g}, ${b}, ${a})`;

// The chunks of a mask as alpha masks: { inside, outside } canvases, made once per mask
const mask_canvases = new WeakMap();
// A chunk has the state of each pixel (states: MASK), or, downsampled by `scale`, the share of each cell's pixels in the
// range and out of it (inside, outside: 0 to 255, highlightFromApp)
const canvasesOf = chunk => {
  let canvases = mask_canvases.get(chunk);
  if (canvases) return canvases;
  const { w, h, states } = chunk;
  const make = (state, alphas) => {
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const context = canvas.getContext('2d');
    const image = context.createImageData(w, h);
    if (alphas) for (let p = 0; p < alphas.length; p++) image.data[4 * p + 3] = alphas[p];
    else for (let p = 0; p < states.length; p++) if (states[p] === state) image.data[4 * p + 3] = 255;
    context.putImageData(image, 0, 0);
    return canvas;
  };
  canvases = { inside: make(MASK.in, chunk.inside), outside: make(MASK.out, chunk.outside) };
  mask_canvases.set(chunk, canvases);
  return canvases;
};

// The zebra stripes of the highlighted pixels, like HighlightLayer's, in device pixels
let stripes = null;
const stripesOf = (context, ratio) => {
  const period = Math.max(2, Math.round(HIGHLIGHT.period * ratio));
  if (stripes?.period !== period) {
    const tile = document.createElement('canvas');
    tile.width = tile.height = period;
    const tile_context = tile.getContext('2d');
    for (let y = 0; y < period; y++)
      for (let x = 0; x < period; x++) {
        tile_context.fillStyle = rgba((x + y) % period < period / 2 ? HIGHLIGHT.light : HIGHLIGHT.dark);
        tile_context.fillRect(x, y, 1, 1);
      }
    stripes = { period, tile };
  }
  return context.createPattern(stripes.tile, 'repeat');
};

const scratch = typeof document !== 'undefined' ? document.createElement('canvas') : null;

export const ImageHighlightLayer = ({ controller, pane, mask, active, width, height }) => {
  const canvas = useRef(null);
  const shown = !!mask && active;
  useRedraw(controller, () => {
    const element = canvas.current;
    if (!shown || !element) return;
    const ratio = pixelDensityRatio();
    sizeCanvas(element, width, height, ratio);
    const context = element.getContext('2d');
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, element.width, element.height);
    const transform = controller.imageTransform(pane);
    if (!transform?.scale) return;
    const scale = transform.scale * ratio;
    // each image pixel a square once zoomed in, blended when zoomed out
    const paint = (target, which, fill) => {
      const target_context = target.getContext('2d');
      target_context.setTransform(1, 0, 0, 1, 0, 0);
      target_context.globalCompositeOperation = 'source-over';
      target_context.imageSmoothingEnabled = scale < 1;
      target_context.setTransform(scale, 0, 0, scale, transform.origin.x * ratio, transform.origin.y * ratio);
      for (const chunk of mask.chunks) {
        const cell = chunk.scale ?? 1;
        target_context.imageSmoothingEnabled = scale * cell < 1 || cell > 1;
        target_context.drawImage(canvasesOf(chunk)[which], chunk.x, chunk.y, chunk.w * cell, chunk.h * cell);
      }
      target_context.setTransform(1, 0, 0, 1, 0, 0);
      target_context.globalCompositeOperation = 'source-in';
      target_context.fillStyle = fill(target_context);
      target_context.fillRect(0, 0, target.width, target.height);
      target_context.globalCompositeOperation = 'source-over';
    };
    paint(element, 'outside', () => rgba(HIGHLIGHT.dimmed));
    sizeCanvas(scratch, width, height, ratio);
    scratch.getContext('2d').clearRect(0, 0, scratch.width, scratch.height);
    paint(scratch, 'inside', target_context => stripesOf(target_context, ratio));
    context.drawImage(scratch, 0, 0);
  }, [shown, mask, width, height]);
  if (!shown) return null;
  return <canvas ref={canvas} className="qiv-highlight" style={{ width, height }} />;
};


// The values of the pixels, written on them once users zoom in enough.
// pane: 'a', 'b', or 'diff' (the first image shown − the second, see `order`). source: 'image' (the images' own
// values, from `tiles`), 'display' (the 8-bit colors the viewers draw), or 'off'.
const sample_canvas = typeof document !== 'undefined' ? document.createElement('canvas') : null;
const sampleCenters = (source, transform, visible, ratio) => {
  const cols = visible.x1 - visible.x0;
  const rows = visible.y1 - visible.y0;
  sample_canvas.width = cols;
  sample_canvas.height = rows;
  const context = sample_canvas.getContext('2d', { willReadFrequently: true });
  context.imageSmoothingEnabled = false;
  context.clearRect(0, 0, cols, rows);
  const { origin, scale } = transform;
  // each destination pixel samples the center of an image pixel
  context.drawImage(
    source,
    (origin.x + visible.x0 * scale) * ratio, (origin.y + visible.y0 * scale) * ratio, cols * scale * ratio, rows * scale * ratio,
    0, 0, cols, rows,
  );
  return context.getImageData(0, 0, cols, rows).data;
};

// Draws the values of the pixels in the element (a canvas over a pane), once they are large enough to read.
// Returns what it wrote: { source: 'image' | 'display', loading, mode }, or null (mode: what the image values are).
const drawPixelValues = (element, { controller, pane, order = ['a', 'b'], source, width, height, tiles, images, base, diffCanvas }) => {
  const ratio = pixelDensityRatio();
  sizeCanvas(element, width, height, ratio);
  const context = element.getContext('2d');
  context.setTransform(1, 0, 0, 1, 0, 0);
  context.clearRect(0, 0, element.width, element.height);
  if (source === 'off') return null;
  const reference = pane === 'diff' ? 'a' : pane;
  const transform = controller.imageTransform(reference);
  const snapshot = controller.getSnapshot();
  const size = snapshot[reference];
  if (!transform || !size?.width || transform.scale < MIN_CELL) return null;
  const visible = visiblePixels(transform, { width, height }, size);
  if (!visible) return null;
  const cols = visible.x1 - visible.x0;
  const rows = visible.y1 - visible.y0;
  let displayed, background;
  try {
    if (pane === 'diff') {
      const a = sampleCenters(controller.canvas(order[0]), transform, visible, ratio);
      const b = sampleCenters(controller.canvas(order[1]), transform, visible, ratio);
      displayed = { a, b };
      background = diffCanvas?.current ? sampleCenters(diffCanvas.current, transform, visible, ratio) : a;
    } else {
      displayed = sampleCenters(controller.canvas(pane), transform, visible, ratio);
      background = displayed;
    }
  } catch {
    // the image server doesn't send CORS headers
    return null;
  }

  // The images' own values, by tiles. The difference of the images' values needs images of the same size: with
  // another resolution, the same coordinates are another place of the scene.
  const same_size = snapshot.a.width === snapshot.b.width && snapshot.a.height === snapshot.b.height;
  const image_values = source === 'image' && !!tiles?.getPixels && (pane !== 'diff' || same_size);
  if (image_values)
    for (const name of pane === 'diff' ? ['a', 'b'] : [pane]) tiles.request(images[name], snapshot[name], visible);
  let loading = false;

  // The values to write in each pixel, or undefined while we don't know them
  const values = (i, j) => {
    const x = visible.x0 + i;
    const y = visible.y0 + j;
    const k = 4 * (j * cols + i);
    if (pane === 'diff') {
      if (!image_values) return [0, 1, 2].map(c => displayed.a[k + c] - displayed.b[k + c]);
      const value_a = tiles.get(images[order[0]], x, y);
      const value_b = tiles.get(images[order[1]], x, y);
      if (value_a === undefined || value_b === undefined) loading = true;
      // e.g. a gray (raw) image and an RGB one: gray is compared with each color
      return subtractValues(value_a, value_b) ?? undefined;
    }
    if (!image_values) return [displayed[k], displayed[k + 1], displayed[k + 2]];
    const value = tiles.get(images[pane], x, y);
    if (value === undefined) loading = true;
    return value ?? undefined;
  };
  // Gray images: one value per pixel
  let gray = true;
  let digits = 1;
  const cells = [];
  for (let j = 0; j < rows; j++) {
    for (let i = 0; i < cols; i++) {
      const v = values(i, j);
      if (!v) {
        cells.push(null);
        continue;
      }
      if (v.length > 1 && v.some(c => c !== v[0])) gray = false;
      const text = v.map(c => c === null ? '–' : pane === 'diff' ? formatSigned(c) : formatNumber(c, base));
      digits = Math.max(digits, ...text.map(t => t.length));
      cells.push(text);
    }
  }
  const lines = gray ? 1 : Math.max(1, ...cells.map(c => c?.length ?? 0));
  const font_size = cellFont(transform.scale, lines, digits);
  const { origin, scale } = transform;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);

  // pixel borders
  context.beginPath();
  for (let i = 0; i <= cols; i++) {
    const x = Math.round((origin.x + (visible.x0 + i) * scale) * ratio) / ratio;
    context.moveTo(x, Math.max(0, origin.y + visible.y0 * scale));
    context.lineTo(x, Math.min(height, origin.y + visible.y1 * scale));
  }
  for (let j = 0; j <= rows; j++) {
    const y = Math.round((origin.y + (visible.y0 + j) * scale) * ratio) / ratio;
    context.moveTo(Math.max(0, origin.x + visible.x0 * scale), y);
    context.lineTo(Math.min(width, origin.x + visible.x1 * scale), y);
  }
  context.strokeStyle = 'rgba(128, 128, 128, 0.45)';
  context.lineWidth = 1 / ratio;
  context.stroke();
  const drawn = { source: image_values ? 'image' : 'display', loading, mode: image_values ? tiles.mode(images[reference]) : null };
  if (!font_size) return drawn;

  context.font = `${font_size}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
  context.textAlign = 'center';
  context.textBaseline = 'middle';
  context.lineJoin = 'round';
  const line_height = font_size * 1.15;
  for (let j = 0; j < rows; j++) {
    for (let i = 0; i < cols; i++) {
      const text = cells[j * cols + i];
      if (!text) continue;
      const shown = gray ? text.slice(0, 1) : text;
      const k = 4 * (j * cols + i);
      const color = textColorOn(background[k], background[k + 1], background[k + 2]);
      const cx = origin.x + (visible.x0 + i + 0.5) * scale;
      const cy = origin.y + (visible.y0 + j + 0.5) * scale - (shown.length - 1) * line_height / 2;
      // a halo of the opposite color, for mid-tones
      context.strokeStyle = color === '#000' ? 'rgba(255,255,255,0.55)' : 'rgba(0,0,0,0.55)';
      context.lineWidth = 2.5;
      context.fillStyle = color;
      shown.forEach((line, n) => {
        context.strokeText(line, cx, cy + n * line_height);
        context.fillText(line, cx, cy + n * line_height);
      });
    }
  }
  return drawn;
};

// onDrawn({ source, loading, mode } | null): what it shows, when it changes
export const PixelValues = ({ controller, pane, order, source, width, height, tiles, images, base, diffCanvas, onDrawn }) => {
  const canvas = useRef(null);
  // the images' values arrive by tiles
  const version = useSyncExternalStore(tiles.subscribe, tiles.getVersion);
  const last = useRef(undefined);
  useRedraw(controller, () => {
    if (!canvas.current) return;
    const drawn = drawPixelValues(canvas.current, { controller, pane, order, source, width, height, tiles, images, base, diffCanvas });
    const key = JSON.stringify(drawn);
    if (key !== last.current) {
      last.current = key;
      onDrawn?.(drawn);
    }
  }, [source, width, height, version, base, pane, order?.join(), imageKey(images.a), imageKey(images.b)]);
  return <canvas ref={canvas} className="qiv-pixel-values" style={{ width, height }} />;
};


// A cross where the pointer is, on every pane and synced viewer, the one under the mouse included: the same pixel
// everywhere, also in screenshots, which have no cursor
export const Crosshair = ({ controller, pane }) => {
  const pointer = useSyncExternalStore(controller.subscribePointer, controller.getPointer);
  const [, redraw] = useState(0);
  useEffect(() => controller.onDraw(() => redraw(n => n + 1)), [controller]);
  if (!pointer) return null;
  const position = controller.screenPoint(pane, pointer.point);
  if (!position) return null;
  // white over a dark outline, to show on any image; open in its middle, to see the pixel. A pixel pinned (clicked) is
  // framed, in the accent color
  const pinned = !!pointer.pinned;
  return <svg className={`qiv-crosshair ${pinned ? 'qiv-pinned' : ''}`} style={{ left: position.x, top: position.y }} width="25" height="25" viewBox="0 0 25 25" aria-hidden="true">
    <path d={pinned ? `${CROSS}${FRAME}` : CROSS} stroke="rgba(0, 0, 0, 0.75)" strokeWidth="3" fill="none" />
    <path d={pinned ? `${CROSS}${FRAME}` : CROSS} stroke="#fff" strokeWidth="1" fill="none" />
  </svg>;
};
const CROSS = 'M12.5 0v9M12.5 16v9M0 12.5h9M16 12.5h9';
const FRAME = 'M8.5 8.5h8v8h-8z';

// The row or column of the images hovered on its profile (analysisPanel.jsx): { axis: 'x' | 'y', value } in the pixels of
// the first image. Zoomed in, it frames the pixels.
export const GuideLine = ({ controller, guide }) => {
  const [, redraw] = useState(0);
  useEffect(() => controller.onDraw(() => redraw(n => n + 1)), [controller]);
  const transform = guide ? controller.imageTransform('a') : null;
  if (!transform?.scale) return null;
  const vertical = guide.axis === 'x';
  const origin = vertical ? transform.origin.x : transform.origin.y;
  const framed = transform.scale >= 4;
  const start = origin + (framed ? Math.floor(guide.value) : guide.value) * transform.scale;
  const size = framed ? transform.scale : 0;
  return <div
    className={`qiv-guide ${vertical ? 'qiv-guide-x' : 'qiv-guide-y'} ${framed ? 'qiv-guide-framed' : ''}`}
    style={vertical ? { left: start, width: size } : { top: start, height: size }}
    aria-hidden="true"
  />;
};


// Where the view is in the whole image, when zoomed in. Click or drag to go elsewhere. Not on phones (image-viewer.css).
export const Minimap = ({ controller, image, size }) => {
  const [region, setRegion] = useState(null);
  const update = useEffectEvent(() => {
    const visible = controller.visibleRegion();
    const next = visible && size?.width && (visible.w < size.width * 0.95 || visible.h < size.height * 0.95) ? visible : null;
    setRegion(previous => JSON.stringify(previous) === JSON.stringify(next) ? previous : next);
  });
  useEffect(() => controller.onDraw(() => update()), [controller]);
  const dragging = useRef(false);
  if (!region || !size?.width) return null;
  const src = thumbnailUrl(image, null, 120) ?? image?.url ?? (typeof image === 'string' ? image : null);
  if (!src) return null;
  const width = 96 * size.width / size.height > 128 ? 128 : Math.round(96 * size.width / size.height);
  const go = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    controller.panToImagePoint(
      (event.clientX - rect.left) / rect.width * size.width,
      (event.clientY - rect.top) / rect.height * size.height,
      dragging.current,
    );
  };
  return <div
    className="qiv-minimap"
    // its height from its width: on small stages it gets narrower, on phones it's hidden (image-viewer.css)
    style={{ width, aspectRatio: `${size.width} / ${size.height}` }}
    title="Where you are in the image: click or drag to move"
    onPointerDown={event => {
      event.stopPropagation();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      dragging.current = true;
      go(event);
    }}
    onPointerMove={event => dragging.current && go(event)}
    onPointerUp={() => { dragging.current = false; }}
    onPointerCancel={() => { dragging.current = false; }}
  >
    <img src={src} alt="" draggable={false} />
    <div className="qiv-minimap-view" style={{
      left: `${100 * region.x / size.width}%`,
      top: `${100 * region.y / size.height}%`,
      width: `${100 * region.w / size.width}%`,
      height: `${100 * region.h / size.height}%`,
    }} />
  </div>;
};


// Where the regions are drawn in a pane, in CSS pixels: [{ index, x, y, w, h }], without those outside the image.
// Regions are in the pixels of the first image (size), the pane's image may have another resolution (pane_size).
// None on an image of another shape, e.g. a crop next to the whole image: nothing says where they are in it.
const same_shape = (a, b) => !a?.width || !b?.width || Math.abs(a.height / a.width - b.height / b.width) * Math.min(a.width, b.width) <= 2;
export const regionBoxes = (regions, size, pane_size, transform) => {
  if (!transform?.scale || !size?.width || !same_shape(size, pane_size)) return [];
  const k = (pane_size?.width ? pane_size.width / size.width : 1) * transform.scale;
  return regions.flatMap((region, index) => {
    const clipped = clipRegion(region, size);
    return clipped ? [{ index, x: transform.origin.x + clipped.x * k, y: transform.origin.y + clipped.y * k, w: clipped.w * k, h: clipped.h * k }] : [];
  });
};

// Labels of every region while they're few and large enough on screen, else of the active and hovered ones
const MAX_LABELED = 60;
const MIN_LABELED_WIDTH = 28;
const LABEL_ROOM = 48;

// At a corner of the region: 0 top left, 1 top right, 2 bottom left, 3 bottom right. On top, it's above the region, else inside at
// its bottom: the top of the pane has the image's name
const labelStyle = ({ x, y, w, h }, corner = 0) => ({
  ...(corner % 2 ? { left: Math.max(0, x + w), transform: 'translateX(-100%)' } : { left: Math.max(0, x) }),
  top: corner < 2 ? (y >= LABEL_ROOM ? y - 18 : Math.max(0, y + h - 18)) : y + h + 2,
});

// Which regions have their label written (their indexes), of those that could: not over another one's, nor twice for the same thing, e.g. a
// box that new and the reference both found. The active one first, then in the layers' order. The others say it under the pointer
const LABEL_HEIGHT = 16;
const labelWidth = region => Math.min(180, 12 + 6.3 * (region.label?.length ?? 2) + (region.description ? 10 : 0));
const labelRect = (region, box) => {
  const { left, top, transform } = labelStyle(box, region.corner);
  const w = labelWidth(region);
  return { x: transform ? left - w : left, y: top, w, h: LABEL_HEIGHT };
};
const overlap = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
const SAME_BOX = 0.8; // of their union
const sameBox = (a, b) => {
  const both = overlap(a, b);
  return both > 0 && both / (a.w * a.h + b.w * b.h - both) >= SAME_BOX;
};
const says = region => region.labels?.length ? region.labels.join(', ') : region.label;
export const labeledRegions = (boxes, regions, active) => {
  const written = [];
  const first = boxes.filter(box => box.index === active);
  const others = boxes.length <= MAX_LABELED ? boxes.filter(box => box.index !== active && box.w >= MIN_LABELED_WIDTH) : [];
  for (const box of [...first, ...others]) {
    const region = regions[box.index];
    const rect = labelRect(region, box);
    if (!written.some(other => overlap(rect, other.rect) > 0 || (region.layer !== other.region.layer && says(region) === says(other.region) && sameBox(box, other.box)))) written.push({ region, box, rect });
  }
  return new Set(written.map(({ box }) => box.index));
};

const halo = (region, box, state) => <rect key={box.index} className={`qiv-outline-halo ${state} ${isDark(region.color) ? 'qiv-outline-dark' : ''}`} x={box.x} y={box.y} width={box.w} height={box.h} />;
const line = (region, box, state) => <rect
  key={box.index} className={`qiv-outline-line ${state}`} x={box.x} y={box.y} width={box.w} height={box.h}
  strokeDasharray={LINES[region.line]} style={{ stroke: region.color, fill: region.color }}
/>;
// over the others: what has gaps, so that boxes at the same place all show
const LINE_ORDER = { dashed: 1, dotted: 2 };

const OutlineLabel = ({ region, box, active, onSelect }) => <button
  type="button"
  tabIndex={-1}
  className={`qiv-outline-label ${active ? 'qiv-active' : ''} ${region.description ? 'qiv-described' : ''}`}
  style={{ ...labelStyle(box, region.corner), borderLeftColor: region.color ?? 'var(--qiv-accent)' }}
  title={region.label ?? `Region ${box.index + 1}`}
  onPointerDown={event => event.stopPropagation()}
  onClick={() => onSelect(box.index)}
>{region.label ?? box.index + 1}</button>;

// The regions shown, outlined on the images. The active one stands out, and the one under the pointer shows its label, its layer
// and its description. Clicking a label shows its region.
export const RegionOutlines = ({ controller, pane, regions, active, size, paneSize, onSelect }) => {
  // where the image is drawn, as users zoom and pan
  const [transform, setTransform] = useState(null);
  useEffect(() => {
    const update = () => {
      const next = controller.imageTransform(controller.geometry(pane));
      setTransform(previous => previous && next && previous.scale === next.scale && previous.origin.x === next.origin.x && previous.origin.y === next.origin.y ? previous : next);
    };
    update();
    return controller.onDraw(update);
  }, [controller, pane]);
  const boxes = useMemo(() => regions?.length ? regionBoxes(regions, size, paneSize, transform) : [], [regions, size, paneSize, transform]);
  const labeled = useMemo(() => labeledRegions(boxes, regions, active), [boxes, regions, active]);
  if (boxes.length === 0) return null;
  return <div className={`qiv-outlines ${active !== null && active !== undefined ? 'qiv-outlines-focus' : ''}`} aria-hidden="true">
    <Outlines boxes={boxes} regions={regions} active={active} labeled={labeled} onSelect={onSelect} />
    <HoveredRegion controller={controller} pane={pane} boxes={boxes} regions={regions} active={active} hasLabel={box => labeled.has(box.index)} onSelect={onSelect} />
  </div>;
};

// Apart from what follows the pointer: an image can have hundreds of regions
const Outlines = ({ boxes, regions, active, labeled, onSelect }) => {
  // the active one on top
  const order = box => box.index === active ? 3 : LINE_ORDER[regions[box.index].line] ?? 0;
  const ordered = [...boxes].sort((a, b) => order(a) - order(b));
  const state = box => box.index === active ? 'qiv-outline-active' : '';
  return <>
    <svg width="100%" height="100%">
      <g>{ordered.map(box => halo(regions[box.index], box, state(box)))}</g>
      <g>{ordered.map(box => line(regions[box.index], box, state(box)))}</g>
    </svg>
    {ordered.filter(({ index }) => labeled.has(index))
      .map(box => <OutlineLabel key={box.index} region={regions[box.index]} box={box} active={box.index === active} onSelect={onSelect} />)}
  </>;
};

export const HoveredRegion = ({ controller, pane, boxes, regions, active, hasLabel, onSelect }) => {
  const pointer = useSyncExternalStore(controller.subscribePointer, controller.getPointer);
  const at = pointer && controller.screenPoint(pane, pointer.point);
  if (!at) return null;
  // the smallest under the pointer
  let hovered = null;
  for (const box of boxes)
    if (at.x >= box.x && at.x <= box.x + box.w && at.y >= box.y && at.y <= box.y + box.h && (!hovered || box.w * box.h < hovered.w * hovered.h)) hovered = box;
  if (!hovered) return null;
  const region = regions[hovered.index];
  return <>
    <svg width="100%" height="100%" className="qiv-outlines-hovered"><g>{halo(region, hovered, 'qiv-outline-hovered')}</g><g>{line(region, hovered, 'qiv-outline-hovered')}</g></svg>
    {!hasLabel(hovered) && <OutlineLabel region={region} box={hovered} onSelect={onSelect} />}
    {/* another viewer's pointer, synced: the label is enough. The one users are on: it's said above the image */}
    {!pointer.remote && hovered.index !== active && (region.layer || region.description) && <div className={`qiv-outline-tip ${pointer.pinned && (pointer.pane ?? pane) === pane ? 'qiv-tapped' : ''}`} style={{ left: `max(0px, min(${hovered.x}px, 100% - 288px))`, top: `min(${hovered.y + 4}px, 100% - 60px)` }}>
      {region.layer && <div className="qiv-muted">{region.layer.label}{region.layer.owner && ` · ${region.layer.owner}`}</div>}
      {region.description && <div className="qiv-outline-description">{region.description}</div>}
    </div>}
  </>;
};
