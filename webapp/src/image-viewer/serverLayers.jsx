// Layers of tiles the app computes from the images' own values (serverTiles.js), over the viewer's own rendering.
//
// The viewer always draws what it can at once: the 8-bit tiles, adjusted by an SVG filter, their difference on the
// GPU. These layers draw the app's tiles over it once they arrive, without flicker:
// - a new setting (e.g. other levels) shows the viewer's rendering at once, then the app's tiles once every tile in
//   view arrived: all at once, not tile by tile. Until then, the layer draws nothing: never a blank frame.
// - moving the image, tiles of other scales that we have stand in for those on their way.
// - we ask for tiles only once a setting stayed a moment (users drag sliders), only for the tiles in view, and stop
//   asking for those that left it.
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react';

import { pixelDensityRatio } from './comparison';
import { DEFAULT_AGGREGATION, normalizeDiff } from './metrics';
import { sizeCanvas } from './overlays';
import { colorizeDifferences, drawTiles, onTiles, scaleFor, sharedTiles, tilesInView } from './serverTiles';
import { imageKey } from './sources';

// Moving the image, we ask for the tiles in view once it stayed that long (ms)
const ASK_AFTER = 120;

// `value`, once it stayed the same for `delay` ms (null until then)
const useSettled = (value, delay) => {
  const [settled, setSettled] = useState(null);
  useEffect(() => {
    if (!delay) return;
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return delay ? settled : value;
};

// The tiles of a pane (`pane`: the geometry of 'a' or 'b'), for `tilesKey` (what they show: changes ask for others).
// load(tile, signal): a Promise of { value, bytes }. paint(context, view): draws the tiles we have, view.get(tile) gives
// a tile's value (null while missing).
// onState({ status, error }), if given, says what users see: status 'off', 'loading' (the viewer's rendering shows),
// 'shown' (the app's tiles), or 'failed' (none came: `error` says why; also set when only some failed).
// canvasRef, if given, a ref: the canvas, e.g. to save it.
// handleRef, if given, a ref: { view(ratio) }, the view paint gets, for other layers that draw these tiles themselves (in
// their own frame: the difference draws the mask of where the values differ). null until the tiles are revealed.
export const TileLayer = ({ controller, pane = 'a', size, active, width, height, tilesKey, load, paint, delay = 0, onState, handleRef, canvasRef, className = 'qiv-server-tiles', style }) => {
  const canvas = useRef(null);
  const [owner] = useState(() => ({}));
  const settled = useSettled(active ? tilesKey : null, delay);
  // the keys whose tiles in view all arrived once: we draw them from then on
  const revealed = useRef(new Set());
  const reported = useRef(null);
  // what we asked for last, and when we will ask for the tiles in view
  const asked = useRef(null);
  const timer = useRef(null);

  const report = (status, error = null) => {
    const state = `${status}|${error}`;
    if (!onState || reported.current === state) return;
    reported.current = state;
    onState({ status, error });
  };
  // The tiles in view, if any are wanted. A setting that didn't settle yet shows only if we have all its tiles in view.
  const wanted = () => {
    const transform = controller.imageTransform(pane);
    if (!active || !tilesKey || !transform?.scale || !size?.width) return null;
    const view = { width, height };
    const scale = scaleFor(transform.scale);
    const keyOf = tile => `${tilesKey}|${tile.scale}|${tile.tx}|${tile.ty}`;
    return { transform, view, scale, keyOf, tiles: tilesInView(transform, view, size, scale), settled: settled === tilesKey };
  };
  // What to draw, once every tile in view arrived (or failed) for this key: until then, the viewer's rendering shows
  const revealedView = (current, ratio) => {
    if (!current?.tiles.length) return null;
    const { keyOf, tiles } = current;
    if (!revealed.current.has(tilesKey) && tiles.every(tile => sharedTiles.get(keyOf(tile)) !== undefined))
      revealed.current.add(tilesKey);
    if (!revealed.current.has(tilesKey)) return null;
    return { ...current, size, ratio, get: tile => sharedTiles.get(keyOf(tile)) ?? null };
  };
  useLayoutEffect(() => {
    if (canvasRef) canvasRef.current = canvas.current;
    if (handleRef) handleRef.current = { view: ratio => revealedView(wanted(), ratio) };
  });
  useEffect(() => () => {
    if (handleRef) handleRef.current = null;
  }, [handleRef]);

  // Asks for the tiles in view, and stops waiting for the others. Moving the image, only once it stays a moment: the
  // app works only for what users will see.
  const ask = () => {
    timer.current = null;
    const current = wanted();
    const tiles = current?.settled ? current.tiles : [];
    tiles.forEach(tile => sharedTiles.request(current.keyOf(tile), signal => load(tile, signal), owner));
    sharedTiles.keep(owner, new Set(tiles.map(tile => current.keyOf(tile))));
  };
  const askSoon = current => {
    const tiles = current?.settled ? current.tiles.map(current.keyOf).join() : '';
    if (asked.current === tiles) return;
    // the first time at once, then once the view stays
    const first = asked.current === null || !asked.current;
    asked.current = tiles;
    clearTimeout(timer.current);
    if (first) ask();
    else timer.current = setTimeout(ask, ASK_AFTER);
  };

  const draw = () => {
    const element = canvas.current;
    if (!element) return;
    const ratio = pixelDensityRatio();
    sizeCanvas(element, width, height, ratio);
    const context = element.getContext('2d');
    if (!context) return;
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, element.width, element.height);
    const current = wanted();
    askSoon(current);
    if (!current) return report(active && tilesKey ? 'loading' : 'off');
    // out of view: nothing to say
    if (!current.tiles.length) return;
    const { tiles, keyOf } = current;
    const view = revealedView(current, ratio);
    if (!view) return report('loading');
    const error = tiles.map(tile => sharedTiles.error(keyOf(tile))).find(Boolean) ?? null;
    report(tiles.some(tile => sharedTiles.get(keyOf(tile))) ? 'shown' : 'failed', error);
    paint(context, view);
  };
  const redraw = useEffectEvent(draw);
  useEffect(() => controller.onDraw(() => redraw()), [controller]);
  // tiles arrive: once per frame
  useEffect(() => onTiles(() => redraw()), []);
  // oxlint-disable-next-line react/exhaustive-deps
  useEffect(() => redraw(), [active, tilesKey, settled, width, height, size?.width, size?.height, paint]);
  // what's still on its way, nobody will see
  useEffect(() => () => {
    clearTimeout(timer.current);
    sharedTiles.keep(owner, new Set());
  }, [owner]);
  return <canvas ref={canvas} className={className} style={{ width, height, ...style }} />;
};


// --- Levels ---

// The panes whose images may get levels from their values ([{ image, size, name }]), once we know they have more than
// 8 bits (useEightBitDisplay): not those whose display isn't their values (levelsFromValues: false, e.g. raws an image
// server renders into RGB), where the levels would show another image
export const levelsCandidates = (images, sizes) => ['a', 'b']
  .filter(name => images[name] && images[name].levelsFromValues !== false)
  .map(name => ({ image: images[name], size: sizes[name], name }));

// A pane's image with display adjustments applied to its own values by the app: getLevelsTile(image, { scale, x, y,
// tone }, { signal }) resolves to what to draw (an ImageBitmap). tone: toneOf(adjustments), see adjustments.js.
// filter: the CSS filter of the adjustments the tiles don't have (sharpening, false colors...).
export const LevelsLayer = ({ controller, pane, image, size, tone, active, width, height, getLevelsTile, filter, onState }) => {
  const key = image && tone ? `levels|${imageKey(image)}|${JSON.stringify(tone)}` : null;
  const load = (tile, signal) => getLevelsTile(image, { scale: tile.scale, x: tile.tx, y: tile.ty, tone }, { signal })
    .then(value => ({ value, bytes: 4 * (value?.width ?? 0) * (value?.height ?? 0) }));
  const paint = (context, view) => drawTiles(context, { ...view, sourceOf: view.get });
  return <TileLayer
    controller={controller}
    pane={pane}
    size={size}
    active={active && !!getLevelsTile}
    width={width}
    height={height}
    tilesKey={key}
    load={load}
    paint={paint}
    // users drag the sliders
    delay={250}
    onState={onState}
    style={{ filter }}
  />;
};


// --- Differences ---

// What a tile of differences shows, as a canvas, made once per tile for the last two settings (two viewers can show
// the same images)
const rendered = new WeakMap();
const toCanvas = (pixels, width, height) => {
  if (!pixels) return null;
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext('2d');
  if (!context) return null;
  context.putImageData(new ImageData(pixels, width, height), 0, 0);
  return canvas;
};
const renderedOf = (value, method, gain, scale) => {
  let by_setting = rendered.get(value);
  if (!by_setting) rendered.set(value, by_setting = new Map());
  const setting = method === 'absolute' ? `absolute|${gain}|${scale}` : 'mask';
  let canvas = by_setting.get(setting);
  if (canvas === undefined) {
    const { fill, mask, width, height } = colorizeDifferences(value, { method, gain, scale });
    canvas = toCanvas(fill ?? mask, width, height);
    if (by_setting.size >= 2) by_setting.delete(by_setting.keys().next().value);
  }
  // recently used
  by_setting.delete(setting);
  by_setting.set(setting, canvas);
  return canvas;
};

// The difference of the images' own values in each cell, from the app: getDiffTile(first, second, { scale, x, y,
// aggregation }, { signal }) resolves to { width, height, codes } (serverTiles.js). The images are in the geometry of
// pane 'a'. Zoomed out, a cell keeps the largest difference of its pixels instead of averaging the images, or their
// RMS or mean (diff.aggregation: AGGREGATIONS in metrics.js). Only "Absolute" shows how large they are: the mask of
// where the values differ is the same for all, from the largest.
// - "Absolute" draws the differences, amplified, over the difference of the displayed colors.
// - the others draw nothing: maskRef.current(width, height) gives the difference of the displayed colors (DiffLayer)
//   a canvas of that size (in device pixels) where the values differ, or null while there's none to show.
export const DiffValuesLayer = ({ controller, first, second, size, diff, active, width, height, getDiffTile, onState, maskRef }) => {
  // |first − second| = |second − first|: swapping the images asks for nothing
  const pair = first && second ? [first, second].sort((x, y) => imageKey(x) < imageKey(y) ? -1 : 1) : null;
  const { method, gain, scale, aggregation: asked = DEFAULT_AGGREGATION } = normalizeDiff(diff);
  const aggregation = method === 'absolute' ? asked : DEFAULT_AGGREGATION;
  const key = pair ? `diff|${imageKey(pair[0])}|${imageKey(pair[1])}${aggregation === DEFAULT_AGGREGATION ? '' : `|${aggregation}`}` : null;
  const load = (tile, signal) => getDiffTile(pair[0], pair[1], { scale: tile.scale, x: tile.tx, y: tile.ty, aggregation }, { signal })
    .then(value => ({ value, bytes: (1 + 2 * 4) * value.codes.length })); // the codes, and two canvases (renderedOf)
  const handle = useRef(null);
  const [mask] = useState(() => typeof document !== 'undefined' ? document.createElement('canvas') : null);
  useLayoutEffect(() => {
    if (!maskRef) return;
    maskRef.current = (mask_width, mask_height) => {
      const view = method === 'absolute' || !mask ? null : handle.current?.view(mask_width / width);
      if (!view) return null;
      mask.width = mask_width;
      mask.height = mask_height;
      const context = mask.getContext('2d');
      if (!context) return null;
      context.clearRect(0, 0, mask_width, mask_height);
      drawTiles(context, { ...view, clear: true, sourceOf: tile => {
        const value = view.get(tile);
        return value ? renderedOf(value, method, gain, scale) : null;
      } });
      return mask;
    };
  });
  useEffect(() => () => {
    if (maskRef) maskRef.current = null;
  }, [maskRef]);
  const paint = (context, view) => {
    if (method !== 'absolute') return;
    drawTiles(context, { ...view, sourceOf: tile => {
      const value = view.get(tile);
      return value ? renderedOf(value, method, gain, scale) : null;
    } });
  };
  return <TileLayer
    controller={controller}
    pane="a"
    size={size}
    active={active && !!getDiffTile}
    width={width}
    height={height}
    tilesKey={key}
    load={load}
    paint={paint}
    onState={onState}
    handleRef={handle}
  />;
};


// --- Numbers ---

// The difference of two images drawn from numbers (the viewer's `numeric`), that the app draws from the numbers themselves:
// getDifferenceTile(first, second, { scale, x, y }, { signal }) resolves to a canvas.
export const NumericDifferenceLayer = ({ controller, first, second, size, numeric, active, width, height, canvasRef, onState }) => {
  const key = first && second ? `numbers|${imageKey(first)}|${imageKey(second)}|${numeric.differenceKey}` : null;
  const load = (tile, signal) => numeric.getDifferenceTile(first, second, { scale: tile.scale, x: tile.tx, y: tile.ty }, { signal })
    .then(value => ({ value, bytes: 4 * value.width * value.height }));
  const paint = (context, view) => drawTiles(context, { ...view, sourceOf: view.get });
  return <TileLayer
    controller={controller}
    pane="a"
    size={size}
    active={active}
    width={width}
    height={height}
    tilesKey={key}
    load={load}
    paint={paint}
    canvasRef={canvasRef}
    onState={onState}
  />;
};
