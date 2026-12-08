// The analysis of the image's own values over the view (the "Image values" of the analysis panel): what the sensor
// is (CFA, bit depth, black level), and the statistics, profiles and histograms of each of its channels.
//
// Apps that can aggregate the values where they are give getImageAnalysis (QA-Board's server does, for all the pixels of
// the view): then only a patch is read here, for the sensor. Otherwise the view is read with getPixels (regionValues.js)
// and aggregated here: large views in strips across them.
//
// What we know about the sensor comes, in this order, from:
// 1. users: the `sensor` prop, e.g. saved for the project,
// 2. the image's metadata: what getPixels returns as `sensor`, e.g. from the image's reader on the server,
// 3. the pixels: the CFA guessed from a patch of the view (cfa.js), the bit depth from the largest value.
// Each value says where it comes from, for the panel to tell.
import { bitDepthOf, cfaChannels, ChannelValues, guessCfaChecked, normalizeCfa, planeOf, subPixelLevels } from './cfa';
import { binOf, countSorted, histogramEdges } from './histogramScale';
import { readAll, readPlan, readRegion } from './regionValues';
import { imageKey } from './sources';

// the patch the CFA is guessed from
const GUESS_SIZE = 256;
const mod = (a, n) => ((a % n) + n) % n;

// What users set: { kind?: 'auto' | 'mosaic' | 'mono', pattern?, block?, offset?, blackLevel?, grouping?, cfaFrom? }
// cfaFrom: 'pixels' when users asked to guess the CFA from the view: the guess wins over the metadata
export const normalizeSensorSetting = setting => ({
  kind: ['mosaic', 'mono'].includes(setting?.kind) ? setting.kind : 'auto',
  cfaFrom: setting?.cfaFrom === 'pixels' ? 'pixels' : 'auto',
  pattern: setting?.pattern ?? null,
  block: setting?.block ?? null,
  offset: setting?.offset ?? null,
  blackLevel: Number.isFinite(setting?.blackLevel) ? setting.blackLevel : null,
  grouping: ['rgb', 'cfa', 'sub'].includes(setting?.grouping) ? setting.grouping : 'cfa',
});

// The guesses of the CFA, by image: they don't change as users pan, until they guess again
const guesses = new Map();
// The largest value seen in the analyses of an image, by image: the bit depth guessed from the values grows with it
const seen_max = new Map();
// each guess has an id: the panel tells when a new one arrives
let guess_count = 0;
export const forgetGuess = image => {
  guesses.delete(imageKey(image));
  seen_max.delete(imageKey(image));
};

const guessRegion = (region, size) => {
  const cx = region.x + region.w / 2;
  const cy = region.y + region.h / 2;
  const w = Math.min(GUESS_SIZE, size?.width ?? GUESS_SIZE);
  const h = Math.min(GUESS_SIZE, size?.height ?? GUESS_SIZE);
  const x = Math.max(0, Math.min((size?.width ?? Infinity) - w, Math.round(cx - w / 2)));
  const y = Math.max(0, Math.min((size?.height ?? Infinity) - h, Math.round(cy - h / 2)));
  return { x, y, w, h };
};

// The sensor of an image, from what users set, its metadata and its pixels
const sensorOf = async (getPixels, image, region, size, setting, signal) => {
  const key = imageKey(image);
  if (!guesses.has(key)) {
    const patch_region = guessRegion(region, size);
    guesses.set(key, readRegion(getPixels, image, patch_region, signal).then(patch => {
      const { kind, plane, colors } = planeOf(patch);
      const guess = kind === 'rgb' ? null : guessCfaChecked(plane, patch.w, patch.h, patch.x, patch.y, colors);
      let max = -Infinity;
      // color values too: their bit depth (RGB;16)
      const values = plane ?? patch.data;
      for (let i = 0; i < values.length; i++) if (values[i] > max) max = values[i];
      return { patch: { ...patch_region, w: patch.w, h: patch.h }, kind, plane, guess: guess && { ...guess, id: ++guess_count }, meta: patch.sensor, mode: patch.mode, max };
    }).catch(error => {
      guesses.delete(key);
      throw error;
    }));
  }
  const { patch, kind: values_kind, plane, guess, meta, mode, max: patch_max } = await guesses.get(key);
  // the patch is a part of the view: a dark one would make a 16-bit image look 8-bit
  const max = Math.max(patch_max, seen_max.get(key) ?? -Infinity);
  const sources = {};
  // users asked for the pixels' guess: it wins over the metadata, when the pixels show a mosaic
  const from_pixels = setting.cfaFrom === 'pixels' && !!guess?.mosaic;
  // what the values are: a mosaic (one channel, through a CFA), one channel (no CFA), or color (RGB)
  const meta_cfa = normalizeCfa(meta?.cfa);
  const user_cfa = setting.pattern || setting.block ? normalizeCfa({
    pattern: setting.pattern ?? meta_cfa?.pattern ?? guess?.cfa?.pattern ?? 'GRBG',
    block: setting.block ?? meta_cfa?.block ?? guess?.cfa?.block ?? 1,
    offset: setting.offset ?? meta_cfa?.offset ?? (setting.block ? { x: 0, y: 0 } : guess?.cfa?.offset),
  }) : null;
  let kind;
  if (values_kind === 'rgb') {
    kind = 'rgb';
    sources.kind = 'values';
  } else if (setting.kind !== 'auto') {
    kind = setting.kind;
    sources.kind = 'user';
  } else if (from_pixels) {
    kind = 'mosaic';
    sources.kind = 'pixels';
  } else if (meta?.mono) {
    kind = 'mono';
    sources.kind = 'metadata';
  } else if (user_cfa || meta_cfa || guess?.mosaic) {
    kind = 'mosaic';
    sources.kind = user_cfa ? 'user' : meta_cfa ? 'metadata' : 'pixels';
  } else {
    kind = 'mono';
    sources.kind = 'pixels';
  }
  let cfa = null;
  if (kind === 'mosaic') {
    cfa = from_pixels ? guess.cfa : user_cfa ?? meta_cfa ?? guess?.cfa ?? normalizeCfa({ pattern: 'GRBG', block: 1 });
    sources.cfa = from_pixels ? 'pixels' : user_cfa ? 'user' : meta_cfa ? 'metadata' : guess?.mosaic ? 'pixels' : 'default';
  }
  // the bit depth, and the levels
  let bits = null;
  if (meta?.bitDepth) {
    bits = meta.bitDepth;
    sources.bits = 'metadata';
  } else {
    const depth = bitDepthOf(max, mode);
    if (depth) {
      bits = depth.bits;
      sources.bits = depth.source === 'mode' ? 'mode' : 'pixels';
    }
  }
  let white = null;
  if (meta?.whiteLevel) {
    white = meta.whiteLevel;
    sources.white = 'metadata';
  } else if (bits && bits <= 16) {
    white = 2 ** bits - 1;
    sources.white = sources.bits;
  }
  let black = null;
  if (setting.blackLevel !== null) {
    black = setting.blackLevel;
    sources.black = 'user';
  } else if (meta?.blackLevel) {
    black = meta.blackLevel;
    sources.black = 'metadata';
  }
  // do the pixels agree with the metadata, or what users set?
  let check = null;
  if (cfa && guess?.mosaic && sources.cfa !== 'pixels') {
    const g = guess.cfa;
    const greens = p => [...p].map(c => c === 'G').join();
    if (g.block !== cfa.block) check = { agree: false, text: `The pixels look like cells of ${g.block}×${g.block}` };
    else if (greens(g.pattern) !== greens(cfa.pattern) || g.offset.x !== cfa.offset.x || g.offset.y !== cfa.offset.y)
      check = { agree: false, text: `The pixels put the greens elsewhere: like ${g.pattern}${g.offset.x || g.offset.y ? ` from (${g.offset.x}, ${g.offset.y})` : ''}` };
    else check = { agree: true, text: 'The pixels agree' };
  } else if (cfa && guess && !guess.mosaic && sources.cfa !== 'pixels') {
    check = { agree: null, text: "The pixels don't show a clear mosaic here: a flat or gray area?" };
  } else if (cfa && sources.cfa === 'pixels' && meta_cfa) {
    // guessed when the metadata knows: do they agree?
    const greens = p => [...p].map(c => c === 'G').join();
    const same = meta_cfa.block === cfa.block && greens(meta_cfa.pattern) === greens(cfa.pattern) && meta_cfa.offset.x === cfa.offset.x && meta_cfa.offset.y === cfa.offset.y;
    check = same ? { agree: true, text: 'The metadata agrees' } : { agree: false, text: 'The metadata says otherwise', metadata: meta_cfa };
  }
  // asked to guess, but the pixels show no mosaic: what's used instead
  const guess_failed = setting.cfaFrom === 'pixels' && !from_pixels;
  const levels = kind === 'mosaic' && cfa.block > 1 && plane ? subPixelLevels(plane, patch.w, patch.h, cfa, patch.x, patch.y, black ?? 0) : null;
  return { kind, cfa, bits, white, black, sources, guess, meta, mode, patch, check, levels, max, guessFailed: guess_failed, valuesKind: values_kind };
};

// The channels of the analysis, and the channel of a pixel
const channelsOf = (sensor, grouping) => {
  if (sensor.kind === 'mosaic') {
    const { channels, table, period } = cfaChannels(sensor.cfa, grouping);
    const { offset } = sensor.cfa;
    return { channels, period, channelAt: (x, y) => table[period * mod(y + offset.y, period) + mod(x + offset.x, period)] };
  }
  if (sensor.kind === 'rgb')
    return { channels: ['R', 'G', 'B'].map(name => ({ key: name, name, color: { R: '#e5484d', G: '#30a46c', B: '#3e63dd' }[name] })), period: 1, perChannel: true };
  return { channels: [{ key: 'V', name: 'Values', color: null }], period: 1, channelAt: () => 0 };
};

// Which channel each value is in, for getImageAnalysis: the pixels' own channels, or the channel of each pixel of a
// period of the CFA from the image's first pixel, in a single plane (an image with channels: the first one, or the
// largest of the first 3 for "colored" raws)
const layoutOf = (sensor, channels, period, channelAt, perChannel) => {
  if (perChannel) return { kind: 'channels', count: channels.length };
  const cells = [];
  for (let y = 0; y < period; y++) for (let x = 0; x < period; x++) cells.push(channelAt(x, y));
  return { kind: 'cfa', period, cells, plane: sensor.valuesKind === 'onehot' ? 'max' : 'first' };
};

// The statistics with the signal (the mean without the black level) and the SNR
const withSignal = (stats, black) => stats && (() => {
  const signal = stats.mean - (black ?? 0);
  return { ...stats, signal, snr: stats.std > 0 && signal > 0 ? 20 * Math.log10(signal / stats.std) : signal > 0 ? Infinity : null };
})();

// The axis of the histograms: from 0 (or the min) to the white level (or the max). Values above the white level, e.g.
// when it is guessed from a dark part of the image, are not cut.
const axisRange = (values, white) => {
  const lo = Math.min(0, values[0]);
  let hi = Math.max(values[1], white ?? -Infinity);
  if (!(hi > lo)) hi = lo + 1;
  return [lo, hi];
};

const fromServer = (result, sensor, region) => {
  const histogram = h => h && { edges: Float64Array.from(h.edges), c: h.c ?? null, counts: h.counts.map(c => Float64Array.from(c)) };
  const linear = histogram(result.histograms.linear);
  const top = linear.edges[linear.edges.length - 1];
  return {
    stats: result.stats.map(stats => withSignal(stats, sensor.black)),
    columns: result.columns,
    rows: result.rows,
    histograms: { linear, log: histogram(result.histograms.log) },
    values: result.range,
    range: [linear.edges[0], result.integers ? top - 1 : top],
    integers: result.integers,
    plan: { region: result.region ?? region, requests: [], sampled: false, rows: result.region?.h ?? region.h, columns: result.region?.w ?? region.w, server: true },
  };
};

// The statistics, profiles and histograms of an image's values over a region. With getImageAnalysis, computed by the
// app (e.g. its server) over all the pixels of the region.
export const analyzeImage = async (getPixels, image, region, size, setting, { signal, onProgress, getImageAnalysis = null, retried = false } = {}) => {
  const sensor = await sensorOf(getPixels, image, region, size, setting, signal);
  const grouping = sensor.kind === 'mosaic' ? setting.grouping : null;
  const { channels, period, channelAt, perChannel } = channelsOf(sensor, grouping);
  let analysis = null;
  if (getImageAnalysis) {
    const plan = roundedRegion(region);
    onProgress?.(0, 1);
    const layout = layoutOf(sensor, channels, period, channelAt, perChannel);
    const result = await getImageAnalysis(image, { region: plan, layout, black: sensor.black, white: sensor.white }, { signal });
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    // null: the app can't for this image (e.g. a server without it), the values are read here
    if (result) {
      onProgress?.(1, 1);
      // nothing read here: the app highlights a range of values too (highlightFromApp)
      analysis = { ...fromServer(result, sensor, plan), chunks: null, layout };
    }
  }
  analysis ??= await analyzeHere(getPixels, image, region, sensor, channels, period, channelAt, perChannel, { signal, onProgress });
  // values above the white level guessed from the values: the bit depth is more, e.g. a dark patch of a 12-bit image
  if (!retried && sensor.sources.bits === 'pixels' && sensor.white !== null && analysis.values[1] > sensor.white) {
    const key = imageKey(image);
    seen_max.set(key, Math.max(seen_max.get(key) ?? -Infinity, analysis.values[1]));
    return analyzeImage(getPixels, image, region, size, setting, { signal, onProgress, getImageAnalysis, retried: true });
  }
  return { sensor, grouping, channels, ...analysis, channelAt: perChannel ? null : channelAt };
};

const roundedRegion = region => {
  const x = Math.max(0, Math.floor(region.x));
  const y = Math.max(0, Math.floor(region.y));
  return { x, y, w: Math.max(1, Math.ceil(region.x + region.w) - x), h: Math.max(1, Math.ceil(region.y + region.h) - y) };
};

// The analysis from the values read with getPixels
const analyzeHere = async (getPixels, image, region, sensor, channels, period, channelAt, perChannel, { signal, onProgress }) => {
  const plan = readPlan(region);
  const chunks = await readAll(getPixels, image, plan.requests, { signal, onProgress });
  const values = new ChannelValues(channels.length, plan.region, period);
  // what was read, to highlight a range of values on the image (see highlightMask)
  const read = [];
  for (const chunk of chunks) {
    if (perChannel) {
      const n = chunk.w * chunk.h;
      for (let c = 0; c < channels.length; c++) {
        const plane = new Float64Array(n);
        for (let i = 0; i < n; i++) plane[i] = chunk.data[chunk.channels * i + c];
        values.add(plane, chunk.x, chunk.y, chunk.w, chunk.h, () => c, chunk.use);
      }
      read.push({ x: chunk.x, y: chunk.y, w: chunk.w, h: chunk.h, data: chunk.data, channels: chunk.channels, use: chunk.use });
      continue;
    }
    const { plane } = planeOf(chunk);
    values.add(plane ?? chunk.data, chunk.x, chunk.y, chunk.w, chunk.h, channelAt, chunk.use);
    read.push({ x: chunk.x, y: chunk.y, w: chunk.w, h: chunk.h, data: plane ?? chunk.data, channels: 1, use: chunk.use });
  }
  const result = values.finish({ black: sensor.black, white: sensor.white });
  let lo = Infinity;
  let hi = -Infinity;
  for (const sorted of result.sorted)
    if (sorted.length) {
      lo = Math.min(lo, sorted[0]);
      hi = Math.max(hi, sorted[sorted.length - 1]);
    }
  const data_range = lo <= hi ? [lo, hi] : [0, 0];
  const integers = result.sorted.every(sorted => sorted.length === 0 || (Number.isInteger(sorted[0]) && Number.isInteger(sorted[sorted.length - 1])));
  const range = axisRange(data_range, sensor.white);
  const histogram = log => {
    const scale = histogramEdges(range[0], range[1], integers, log);
    return scale && { ...scale, counts: result.sorted.map(sorted => countSorted(sorted, scale.edges)) };
  };
  return {
    plan, stats: result.stats, columns: result.columns, rows: result.rows, integers,
    histograms: { linear: histogram(false), log: histogram(true) },
    values: data_range,
    range,
    chunks: read,
  };
};


// --- Highlighting a range of values on the image ---

// The range of values of the histogram's bins k0 to k1 (of its linear or log bins): { lo, hi }, both included.
// Integers: the integers in the bins.
export const binsToRange = (analysis, k0, k1, scale = 'linear') => {
  const { edges } = analysis.histograms[scale] ?? analysis.histograms.linear;
  const from = edges[k0];
  const to = edges[k1 + 1];
  if (analysis.integers) return { lo: Math.ceil(from), hi: Math.max(Math.ceil(from), Math.ceil(to) - 1) };
  return { lo: from, hi: to };
};

// Where a range is on the histogram: its first and last bins, clamped to it
export const rangeToBins = (analysis, range, scale = 'linear') => {
  const { edges } = analysis.histograms[scale] ?? analysis.histograms.linear;
  const bins = edges.length - 1;
  const first = binOf(edges, range.lo);
  // the last bin with values in the range: for floats, the one that ends at range.hi isn't
  let last = binOf(edges, range.hi);
  if (!analysis.integers && last > first && range.hi <= edges[last] + 1e-9 * Math.abs(edges[last] || 1)) last--;
  return [Math.min(bins - 1, first), Math.min(bins - 1, Math.max(first, last))];
};

export const MASK = { none: 0, out: 1, in: 2 };

// The pixels read, within the range or not: [{ x, y, w, h, states: Uint8Array of MASK }], and how many pixels of the
// statistics are in it. A pixel is in the range when its channel is shown (shown(channel)) and its value in the range;
// for color values, when all the channels shown are. Pixels without a value (NaN), or no channel, are none.
export const highlightMask = (analysis, range, shown) => {
  const { chunks, channels, channelAt } = analysis;
  const visible = channels.map(shown);
  const inRange = v => v >= range.lo && v <= range.hi;
  let selected = 0;
  let total = 0;
  const masks = chunks.map(({ x, y, w, h, data, channels: per_pixel, use }) => {
    const states = new Uint8Array(w * h);
    for (let j = 0; j < h; j++)
      for (let i = 0; i < w; i++) {
        const p = j * w + i;
        let state;
        if (per_pixel > 1 || !channelAt) {
          // color values: all the channels shown in the range
          state = MASK.in;
          for (let c = 0; c < channels.length; c++) {
            const v = data[per_pixel * p + c];
            if (v === null || v === undefined || Number.isNaN(v)) {
              state = MASK.none;
              break;
            }
            if (visible[c] && !inRange(v)) state = MASK.out;
          }
        } else {
          const v = data[p];
          const c = channelAt(x + i, y + j);
          if (c < 0 || v === null || v === undefined || Number.isNaN(v)) state = MASK.none;
          else state = visible[c] && inRange(v) ? MASK.in : MASK.out;
        }
        states[p] = state;
        if (use?.stats !== false && state !== MASK.none) {
          total++;
          if (state === MASK.in) selected++;
        }
      }
    return { x, y, w, h, states };
  });
  return { chunks: masks, selected, total, sampled: !!analysis.plan?.sampled };
};

// The pixels in a range, from the app (getImageHighlight), for an analysis it computed: one chunk over the region,
// downsampled by `scale`, with the share of each cell's pixels in the range and out of it (0 to 255)
export const highlightFromApp = async (getImageHighlight, image, analysis, range, shown, { signal, maxPixels } = {}) => {
  const result = await getImageHighlight(image, {
    region: analysis.plan.region, layout: analysis.layout, lo: range.lo, hi: range.hi, shown: analysis.channels.map(shown), maxPixels,
  }, { signal });
  const { x, y, w, h, scale, inside, outside, selected, total } = result;
  return { chunks: [{ x, y, w, h, scale, inside, outside }], selected, total, sampled: false };
};
