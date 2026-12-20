import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, render } from '@testing-library/react';

import { toneOf, filterPrimitives } from '../adjustments';
import { renderDiff, scaleAmount } from '../metrics';
import { colorizeDifferences, DIFF_MIN, DIFFERENCES, drawTiles, scaleFor, STEPS_PER_OCTAVE, TileCache, tilesInView, sharedTiles } from '../serverTiles';
import { DiffValuesLayer, levelsCandidates, TileLayer } from '../serverLayers';

// backend/backend/api/value_tiles.py encode_differences
const encode = d => d === 0 ? 0 : Math.min(255, Math.max(1, 1 + Math.round(STEPS_PER_OCTAVE * Math.log2(Math.max(d, DIFF_MIN) / DIFF_MIN))));

describe('which images get levels from their values', () => {
  const size = { width: 100, height: 50 };
  it('skips images whose display is not their values, e.g. raws an image server renders', () => {
    const tiff = { iiif: '/iiif/2/out.tiff' };
    const raw = { iiif: '/iiif/cde/out.raw', levelsFromValues: false };
    expect(levelsCandidates({ a: raw, b: tiff }, { a: size, b: size })).toEqual([{ image: tiff, size, name: 'b' }]);
    expect(levelsCandidates({ a: tiff }, { a: size })).toEqual([{ image: tiff, size, name: 'a' }]);
  });
});

describe('the tiles in view', () => {
  it('picks the scale whose cells are no larger than a screen pixel', () => {
    expect(scaleFor(4)).toBe(1);
    expect(scaleFor(1)).toBe(1);
    expect(scaleFor(0.6)).toBe(1);
    expect(scaleFor(0.5)).toBe(2);
    expect(scaleFor(0.3)).toBe(2);
    expect(scaleFor(1 / 100)).toBe(64);
    expect(scaleFor(0)).toBe(null);
  });

  it('lists only the tiles in view, cut at the image edges', () => {
    const size = { width: 600, height: 300 };
    const all = tilesInView({ origin: { x: 0, y: 0 }, scale: 1 }, { width: 1000, height: 1000 }, size, 1);
    expect(all.map(tile => [tile.tx, tile.ty, tile.w, tile.h])).toEqual([[0, 0, 256, 256], [1, 0, 256, 256], [2, 0, 88, 256], [0, 1, 256, 44], [1, 1, 256, 44], [2, 1, 88, 44]]);
    // zoomed 2x on the middle of the image
    const some = tilesInView({ origin: { x: -500, y: -100 }, scale: 2 }, { width: 200, height: 100 }, size, 1);
    expect(some.map(tile => [tile.tx, tile.ty])).toEqual([[0, 0], [1, 0]]);
    // the image out of view
    expect(tilesInView({ origin: { x: 2000, y: 0 }, scale: 1 }, { width: 1000, height: 1000 }, size, 1)).toEqual([]);
  });
});

describe('the cache of tiles', () => {
  it('stops loading tiles that left the view', async () => {
    const cache = new TileCache();
    const owner = {};
    const signals = {};
    const load = key => signal => {
      signals[key] = signal;
      return new Promise(() => {});
    };
    cache.request('a', load('a'), owner);
    cache.request('b', load('b'), owner);
    await Promise.resolve();
    cache.keep(owner, new Set(['b']));
    expect(signals.a.aborted).toBe(true);
    expect(signals.b.aborted).toBe(false);
    expect(cache.get('a')).toBe(undefined);
  });

  it('keeps loading a tile another viewer still shows', async () => {
    const cache = new TileCache();
    const [first, second] = [{}, {}];
    let signal = null;
    const load = given => {
      signal = given;
      return new Promise(() => {});
    };
    cache.request('a', load, first);
    cache.request('a', load, second);
    await Promise.resolve();
    cache.keep(first, new Set());
    expect(signal.aborted).toBe(false);
    cache.keep(second, new Set());
    expect(signal.aborted).toBe(true);
  });

  it('closes what arrives once nobody waits for it', async () => {
    const cache = new TileCache();
    const close = vi.fn();
    let arrive = null;
    // a load that doesn't listen to its signal
    cache.request('a', () => new Promise(resolve => {
      arrive = () => resolve({ value: { close }, bytes: 1 });
    }), 'owner');
    await Promise.resolve();
    cache.keep('owner', new Set());
    arrive();
    await vi.waitFor(() => expect(close).toHaveBeenCalled());
    expect(cache.get('a')).toBe(undefined);
  });

  it('keeps tiles within its budget, the least recently used out first', async () => {
    const cache = new TileCache({ budget: 250 });
    const close = vi.fn();
    for (const key of ['a', 'b', 'c']) {
      cache.request(key, () => Promise.resolve({ value: { key, close }, bytes: 100 }));
      await vi.waitFor(() => expect(cache.get(key)?.key).toBe(key));
      // used: the next to go is the other one
      if (key === 'b') cache.get('a');
    }
    expect(cache.get('b')).toBe(undefined);
    expect(cache.get('a')?.key).toBe('a');
    expect(close).toHaveBeenCalledTimes(1);
  });

  it('says why tiles failed', async () => {
    const cache = new TileCache();
    cache.request('a', () => Promise.reject(new Error('different sizes: 2x2 and 3x3')));
    await vi.waitFor(() => expect(cache.get('a')).toBe(null));
    expect(cache.error('a')).toBe('different sizes: 2x2 and 3x3');
  });
});

describe('drawing the tiles', () => {
  // what a 2D context was asked to draw: [what, x, y, width, height]
  const recorder = () => {
    const calls = [];
    return {
      calls,
      save() {},
      restore() {},
      beginPath() {},
      rect: (...args) => calls.push(['clip', ...args]),
      clip() {},
      clearRect: (...args) => calls.push(['clear', ...args]),
      drawImage: (source, ...args) => calls.push([source.name, ...args]),
    };
  };
  const view = { transform: { origin: { x: 0, y: 0 }, scale: 1 }, view: { width: 1000, height: 1000 }, size: { width: 300, height: 300 }, scale: 1, coarsest: 2 };
  // a tile's cells, as they come: the last ones cover pixels past the image
  const cells = (name, tile) => ({ name: `${name} ${tile.scale}:${tile.tx},${tile.ty}`, width: Math.ceil(tile.w / tile.scale), height: Math.ceil(tile.h / tile.scale) });

  it('draws the cells square, also the last ones, only on the image', () => {
    const context = recorder();
    // 300 pixels: a tile of 150 cells of 2 pixels
    drawTiles(context, { ...view, scale: 2, coarsest: 1, sourceOf: tile => cells('tile', tile) });
    expect(context.calls).toEqual([['clip', 0, 0, 300, 300], ['tile 2:0,0', 0, 0, 300, 300]]);
    const odd = recorder();
    // 301 pixels: 151 cells, the last one half past the image (clipped)
    drawTiles(odd, { ...view, size: { width: 301, height: 301 }, scale: 2, coarsest: 1, sourceOf: tile => cells('tile', tile) });
    expect(odd.calls[1]).toEqual(['tile 2:0,0', 0, 0, 302, 302]);
  });

  it('replaces what coarser masks show with what sharper ones do', () => {
    const context = recorder();
    drawTiles(context, { ...view, clear: true, sourceOf: tile => tile.scale === 2 || tile.tx === 1 ? cells('mask', tile) : null });
    expect(context.calls.slice(1)).toEqual([
      ['clear', 0, 0, 300, 300], ['mask 2:0,0', 0, 0, 300, 300],
      // the sharper tile we have: where the coarse one marked a difference, maybe it has none
      ['clear', 256, 0, 44, 256], ['mask 1:1,0', 256, 0, 44, 256],
      ['clear', 256, 256, 44, 44], ['mask 1:1,1', 256, 256, 44, 44],
    ]);
  });
});

describe('the differences', () => {
  it('decodes the codes of the server', () => {
    expect(DIFFERENCES[0]).toBe(0);
    // a step of 16-bit values, and of 8-bit ones
    expect(encode(255 / 65535)).toBe(15);
    expect(DIFFERENCES[15]).toBeCloseTo(255 / 65535, 7);
    expect(encode(1)).toBe(127);
    for (const d of [0.002, 0.02, 0.7, 3, 100, 255])
      expect(Math.abs(Math.log2(DIFFERENCES[encode(d)] / d))).toBeLessThanOrEqual(0.5 / STEPS_PER_OCTAVE + 1e-6);
  });

  const tile = differences => ({ width: differences.length, height: 1, codes: Uint8Array.from(differences.flatMap(rgb => rgb.map(encode))) });
  // none, a 16-bit step (in blue), half a displayed step, one, 20
  const value = tile([[0, 0, 0], [0, 0, 255 / 65535], [0.5, 0, 0], [0, 1, 0], [0, 0, 20]]);
  const alpha = pixels => Array.from(pixels.filter((_, i) => i % 4 === 3));

  it('masks where the values differ at all, for the difference of the displayed colors', () => {
    for (const method of ['exact', 'perceptual', 'deltaE', 'signed']) {
      const { fill, mask } = colorizeDifferences(value, { method });
      expect(fill).toBe(null);
      expect(alpha(mask)).toEqual([0, 255, 255, 255, 255]);
    }
  });

  it('amplifies the differences of the values in Absolute', () => {
    const { fill, mask } = colorizeDifferences(value, { method: 'absolute', gain: 4 });
    expect(mask).toBe(null);
    expect(alpha(fill)).toEqual([255, 255, 255, 255, 255]);
    // ×4: half a step shows (2), a 16-bit step doesn't
    expect(fill[4 + 2]).toBe(0);
    expect(fill[8]).toBe(2);
    expect(Math.abs(fill[18] - 80)).toBeLessThanOrEqual(2);
  });

  it('shows them on the log scale, with scale log', () => {
    const { fill } = colorizeDifferences(value, { method: 'absolute', gain: 4, scale: 'log' });
    const linear = colorizeDifferences(value, { method: 'absolute', gain: 4 }).fill;
    // nothing stays nothing, and what shows shows more
    expect(fill[0]).toBe(0);
    expect(fill[8]).toBeGreaterThan(linear[8]);
    expect(fill[8]).toBe(Math.round(255 * scaleAmount(DIFFERENCES[encode(0.5)] * 4 / 255, 'log')));
    expect(fill[18]).toBeGreaterThan(linear[18]);
    // the mask of the other methods doesn't change
    expect(alpha(colorizeDifferences(value, { method: 'perceptual', scale: 'log' }).mask)).toEqual([0, 255, 255, 255, 255]);
  });
});

describe('the layer of the differences of the values', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    sharedTiles.clear();
  });

  // a 2D context that does nothing
  const anyContext = new Proxy({}, { get: (target, key) => key in target ? target[key] : () => {} });
  const controller = {
    imageTransform: () => ({ origin: { x: 0, y: 0 }, scale: 1 }),
    onDraw: () => () => {},
  };
  const first = { iiif: '/iiif/2/new' };
  const second = { iiif: '/iiif/2/reference' };
  const layer = (diff, getDiffTile) => <DiffValuesLayer
    controller={controller} first={first} second={second} size={{ width: 300, height: 300 }} diff={diff} active
    width={300} height={300} getDiffTile={getDiffTile}
  />;
  const asked = getDiffTile => getDiffTile.mock.calls.map(([, , options]) => options.aggregation);

  it('asks for the aggregation picked in "Absolute", the largest difference otherwise', async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(anyContext);
    const getDiffTile = vi.fn(() => new Promise(() => {}));
    const { rerender } = render(layer({ method: 'absolute', aggregation: 'rms' }, getDiffTile));
    await act(async () => {});
    expect(getDiffTile).toHaveBeenCalledTimes(4);
    expect(getDiffTile.mock.calls[0][2]).toEqual({ scale: 1, x: 0, y: 0, aggregation: 'rms' });
    expect(getDiffTile.mock.calls[0][3].signal).toBeInstanceOf(AbortSignal);

    // the others show only where the values differ: the largest difference says it
    getDiffTile.mockClear();
    rerender(layer({ method: 'perceptual', aggregation: 'rms' }, getDiffTile));
    await vi.waitFor(() => expect(asked(getDiffTile)).toEqual(['max', 'max', 'max', 'max']));

    // another aggregation: other tiles
    getDiffTile.mockClear();
    rerender(layer({ method: 'absolute', aggregation: 'mean' }, getDiffTile));
    await vi.waitFor(() => expect(asked(getDiffTile)).toEqual(['mean', 'mean', 'mean', 'mean']));
  });

  it('asks once for the methods that show the same tiles', async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(anyContext);
    vi.stubGlobal('ImageData', class {
      constructor(data, width, height) { Object.assign(this, { data, width, height }); }
    });
    const getDiffTile = vi.fn(async () => ({ width: 1, height: 1, codes: new Uint8Array(3) }));
    const { rerender } = render(layer({ method: 'absolute' }, getDiffTile));
    await act(async () => {});
    expect(asked(getDiffTile)).toEqual(['max', 'max', 'max', 'max']);
    // "Absolute" with the largest, and the other methods whatever was picked: the same tiles
    for (const diff of [{ method: 'perceptual', aggregation: 'mean' }, { method: 'exact' }, { method: 'absolute', gain: 16, scale: 'log' }]) {
      rerender(layer(diff, getDiffTile));
      await act(async () => {});
    }
    expect(getDiffTile).toHaveBeenCalledTimes(4);
  });
});

describe('the difference of the displayed colors, with where the values differ', () => {
  // pixels: [a, b, values differ?]
  const render = (diff, pixels) => {
    const a = Uint8ClampedArray.from(pixels.flatMap(([color]) => [...color, 255]));
    const b = Uint8ClampedArray.from(pixels.flatMap(([, color]) => [...color, 255]));
    const mask = Uint8ClampedArray.from(pixels.flatMap(([, , differs]) => [0, 0, 0, differs ? 255 : 0]));
    const out = renderDiff(a, b, new Uint8ClampedArray(a.length), diff, mask);
    return pixels.map((_, i) => Array.from(out.slice(4 * i, 4 * i + 3)));
  };
  const gray = [128, 128, 128];
  const plus = (color, d) => color.map(c => c + d);
  const context = renderDiff(Uint8ClampedArray.from([...gray, 255]), Uint8ClampedArray.from([...gray, 255]), new Uint8ClampedArray(4), { method: 'perceptual' }).slice(0, 3);

  it('shows the faintest difference where the colors look the same, never more than a larger difference', () => {
    const [identical, below_a_step, too_small, small, large] = render({ method: 'perceptual', max: 0.05 }, [
      [gray, gray, false],
      [gray, gray, true],
      // a step of blue: under what the measure colors
      [gray, [128, 128, 129], true],
      [gray, plus(gray, 4), true],
      [gray, plus(gray, 30), true],
    ]);
    expect(identical).toEqual(Array.from(context));
    expect(below_a_step).not.toEqual(identical);
    expect(too_small).toEqual(below_a_step);
    // the reversed inferno: lighter is smaller
    const lightness = color => color[0] + color[1] + color[2];
    expect(lightness(below_a_step)).toBeGreaterThanOrEqual(lightness(small));
    expect(lightness(small)).toBeGreaterThan(lightness(large));
    // without the mask, as before
    expect(render({ method: 'perceptual', max: 0.05 }, [[gray, [128, 128, 129], false]])[0]).toEqual(Array.from(context));
  });

  it('shows in red in Any change, and the faintest color of the brightness change in Signed', () => {
    expect(render({ method: 'exact' }, [[gray, gray, true]])[0]).toEqual([230, 30, 30]);
    const [brighter, darker, neither] = render({ method: 'signed', gain: 1 }, [
      [plus(gray, 1), gray, true],
      [gray, plus(gray, 1), true],
      [gray, gray, true],
    ]);
    expect(brighter).not.toEqual(darker);
    // red: brighter, blue: darker
    expect(brighter[0]).toBeGreaterThan(brighter[2]);
    expect(darker[2]).toBeGreaterThan(darker[0]);
    neither.forEach((c, i) => expect(Math.abs(c - (brighter[i] + darker[i]) / 2)).toBeLessThanOrEqual(1));
  });
});

describe('the tone of the adjustments', () => {
  it('is what the app applies to the values', () => {
    expect(toneOf({})).toBe(null);
    expect(toneOf({ sharpen: 1, invert: true })).toBe(null);
    expect(toneOf({ exposure: 2 })).toEqual({ channel: 'rgb', exposure: 2, gamma: 1, brightness: 0, contrast: 1 });
    // false colors map the luma
    expect(toneOf({ falseColor: 'turbo' })?.channel).toBe('luma');
  });

  it('splits the filter: the tone, then the rest', () => {
    const adjustments = { exposure: 1, gamma: 2, sharpen: 1, invert: true };
    const all = filterPrimitives(adjustments);
    const tone = filterPrimitives(adjustments, 'tone');
    const rest = filterPrimitives(adjustments, 'rest');
    expect([...tone, ...rest]).toEqual(all);
    expect(tone[0].functions[0]).toMatchObject({ type: 'linear', slope: 2, intercept: 0 });
    expect(rest.map(primitive => primitive.type)).toEqual(['feConvolveMatrix', 'feComponentTransfer']);
  });
});

describe('the layer of tiles', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    sharedTiles.clear();
  });

  const context = { setTransform() {}, clearRect() {} };
  const controller = {
    imageTransform: () => ({ origin: { x: 0, y: 0 }, scale: 1 }),
    onDraw: () => () => {},
  };
  const layer = props => <TileLayer controller={controller} size={{ width: 300, height: 300 }} active width={300} height={300} {...props} />;

  it("shows the viewer's rendering until every tile in view arrived, then all of them", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
    const pending = {};
    const load = vi.fn(tile => new Promise(resolve => {
      pending[`${tile.tx},${tile.ty}`] = () => resolve({ value: `tile ${tile.tx},${tile.ty}`, bytes: 1 });
    }));
    const paint = vi.fn();
    const onState = vi.fn();
    const { rerender } = render(layer({ tilesKey: 'one', load, paint, onState }));
    await act(async () => {});
    expect(Object.keys(pending).sort()).toEqual(['0,0', '0,1', '1,0', '1,1']);
    await act(async () => {
      pending['0,0']();
      pending['1,0']();
      pending['0,1']();
    });
    await act(() => new Promise(resolve => requestAnimationFrame(resolve)));
    expect(paint).not.toHaveBeenCalled();
    await act(async () => pending['1,1']());
    await vi.waitFor(() => expect(paint).toHaveBeenCalled());
    expect(onState).toHaveBeenLastCalledWith({ status: 'shown', error: null });
    const view = paint.mock.lastCall[1];
    expect(view.get({ scale: 1, tx: 1, ty: 1 })).toBe('tile 1,1');

    // other settings: the viewer's rendering again, at once
    paint.mockClear();
    rerender(layer({ tilesKey: 'two', load, paint, onState }));
    expect(paint).not.toHaveBeenCalled();
    expect(onState).toHaveBeenLastCalledWith({ status: 'loading', error: null });
  });

  it('says why when no tile came', async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
    const paint = vi.fn();
    const onState = vi.fn();
    render(layer({ tilesKey: 'broken', load: () => Promise.reject(new Error('Cannot find out.tiff')), paint, onState }));
    await vi.waitFor(() => expect(onState).toHaveBeenLastCalledWith({ status: 'failed', error: 'Cannot find out.tiff' }));
  });

  it('asks for nothing while settings change', async () => {
    vi.useFakeTimers();
    try {
      vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
      const load = vi.fn(() => new Promise(() => {}));
      const { rerender } = render(layer({ tilesKey: 'one', load, paint: () => {}, delay: 250 }));
      act(() => vi.advanceTimersByTime(100));
      rerender(layer({ tilesKey: 'two', load, paint: () => {}, delay: 250 }));
      await act(async () => vi.advanceTimersByTime(200));
      expect(load).not.toHaveBeenCalled();
      await act(async () => vi.advanceTimersByTime(100));
      expect(load).toHaveBeenCalledTimes(4);
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows at once settings whose tiles we have', async () => {
    vi.useFakeTimers();
    try {
      vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
      const load = vi.fn(tile => Promise.resolve({ value: `${tile.tx},${tile.ty}`, bytes: 1 }));
      const paint = vi.fn();
      const { rerender } = render(layer({ tilesKey: 'one', load, paint, delay: 250 }));
      await act(async () => vi.advanceTimersByTime(300));
      await act(async () => vi.advanceTimersByTime(20));
      expect(paint).toHaveBeenCalled();
      rerender(layer({ tilesKey: 'two', load, paint, delay: 250 }));
      paint.mockClear();
      // back before the other settings settled: no wait
      rerender(layer({ tilesKey: 'one', load, paint, delay: 250 }));
      expect(paint).toHaveBeenCalled();
      expect(load).toHaveBeenCalledTimes(4);
    } finally {
      vi.useRealTimers();
    }
  });

  it('asks for the tiles of a new view once the image stays, and draws what it has meanwhile', async () => {
    vi.useFakeTimers();
    try {
      vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
      let transform = { origin: { x: 0, y: 0 }, scale: 1 };
      const draws = new Set();
      const moving = { imageTransform: () => transform, onDraw: listener => (draws.add(listener), () => draws.delete(listener)) };
      const move = origin => act(() => {
        transform = { origin, scale: 1 };
        draws.forEach(listener => listener());
      });
      const signals = {};
      const load = vi.fn((tile, signal) => {
        signals[`${tile.tx},${tile.ty}`] = signal;
        return new Promise(() => {});
      });
      render(layer({ controller: moving, size: { width: 3000, height: 300 }, tilesKey: 'one', load, paint: () => {} }));
      await act(async () => {});
      expect(load).toHaveBeenCalledTimes(4);
      // dragged across the image
      for (const x of [-200, -400, -600, -800, -1000]) {
        move({ x, y: 0 });
        await act(async () => vi.advanceTimersByTime(20));
      }
      expect(load).toHaveBeenCalledTimes(4);
      // the requests start on the next microtask
      await act(async () => vi.advanceTimersByTime(150));
      expect(Object.keys(signals).filter(tile => !signals[tile].aborted).sort()).toEqual(['3,0', '3,1', '4,0', '4,1', '5,0', '5,1']);
      expect(load).toHaveBeenCalledTimes(10);
    } finally {
      vi.useRealTimers();
    }
  });

  it('asks for nothing and shows nothing out of view', async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
    const away = { imageTransform: () => ({ origin: { x: 5000, y: 0 }, scale: 1 }), onDraw: () => () => {} };
    const load = vi.fn();
    const paint = vi.fn();
    const onState = vi.fn();
    render(layer({ controller: away, tilesKey: 'one', load, paint, onState }));
    await act(async () => {});
    expect(load).not.toHaveBeenCalled();
    expect(paint).not.toHaveBeenCalled();
    expect(onState).not.toHaveBeenCalledWith(expect.objectContaining({ status: 'shown' }));
  });
});
