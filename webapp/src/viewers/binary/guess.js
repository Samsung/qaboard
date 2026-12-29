// What a file without a header we know may be: numbers (which type), an image dumped from memory (its size), an array of
// structs (how long each is). The same answers as guess() in qaboard/binary.py, on tests/fixtures/binary/.
//
// Nothing here knows what files are about. What tells:
// - a type: read as the right one, neighbours are close to each other. We count the bits that the difference with the previous
//   number takes: 1.5 bits per byte for a smooth 12-bit image read as uint16, 7 for noise, or for the wrong type. Floats
//   also have to make sense: bytes read as float32 by mistake are 1e-37 as often as 1.
// - rows: the pixel above is close too. At a distance of one row, differences fall.
// - what's left: rows of the right size fill the file, or leave a small header.
// Guesses say why (`why`), and how sure we are: people check them at a glance, and change them.
import { COLORS, DTYPES, as_layout, format_layout, frame_bytes, read_numbers } from './layout';
import { entropy_of, histogram_of } from './stats';
import { identify, is_text } from './signatures';

// Floats first: at the same cost, bytes that make sense as floats are floats. Signs are decided after
const TYPES = [['float32', false], ['float32', true], ['float64', false], ['float64', true], ['uint8', false], ['uint16', false], ['uint16', true], ['uint32', false], ['uint32', true]];
const SAMPLED = 8192;
// What types are ranked on: enough, and quick
const RANKED = 64 * 1024;
const LAGS = [1, 2, 3, 4];

// Numbers whose differences count the steps between floats: from 1.0 to the next float is 1
const steps_of = (bytes, dtype, big) => {
  if (!DTYPES[dtype].float) return read_numbers(bytes, dtype, big);
  const top = dtype === 'float64' ? 2 ** 63 : 2 ** 31;
  return Float64Array.from(read_numbers(bytes, dtype === 'float64' ? 'uint64' : 'uint32', big), v => (v >= top ? top - v : v));
};

/**
 * The bits that differences take, between numbers `lag` apart: { mean, lanes }, lanes: for each of the `lag` numbers of a group.
 * Equal numbers are left out: flat areas are flat whatever the type. Integers wrap: -1 and 1 are close as uint16 too.
 */
const bits_between = (values, lag, range = Infinity) => {
  const pairs = values.length - lag;
  if (pairs < 8) return null;
  const count = Math.min(pairs, SAMPLED);
  const sums = new Float64Array(lag), used = new Uint32Array(lag);
  for (let k = 0; k < count; k++) {
    const i = lag + Math.floor(k * pairs / count);
    let step = Math.abs(values[i] - values[i - lag]);
    if (step === 0 || step !== step) continue;
    if (range - step < step) step = range - step;
    sums[i % lag] += Math.log2(1 + step);
    used[i % lag]++;
  }
  const all = used.reduce((a, b) => a + b, 0);
  if (all < 8) return null;
  return { mean: sums.reduce((a, b) => a + b, 0) / all, lanes: Array.from(sums, (sum, i) => (used[i] > 4 ? sum / used[i] : 0)) };
};

// The share of floats that make sense: neither 1e-37 nor 1e35. NaN and 0 do
const RANGES = { float16: [2 ** -14, 4096], float32: [1e-12, 1e12], float64: [1e-30, 1e30] };
export const sensible_share = (values, dtype) => {
  const [low, high] = RANGES[dtype] ?? RANGES.float32;
  const count = Math.min(values.length, SAMPLED);
  let sensible = 0, nonzero = 0, missing = 0;
  for (let k = 0; k < count; k++) {
    const v = values[Math.floor(k * values.length / count)];
    if (v === 0) continue;
    nonzero++;
    const size = Math.abs(v);
    if (size >= low && size <= high) sensible++;
    else if (v !== v) missing++;
  }
  // missing values: some, not most
  return nonzero < 8 || missing > nonzero * 0.6 ? 0 : (sensible + missing) / nonzero;
};

/** How well bytes read as each type: [{ dtype, big, cost, lag, bits }], the best first. cost: bits per byte */
export const rank_types = bytes => {
  const ranked = [];
  for (const [dtype, big] of TYPES) {
    const { size, float } = DTYPES[dtype];
    if (bytes.length < 16 * size) continue;
    const slice = bytes.subarray(0, Math.floor(bytes.length / size) * size);
    if (float && sensible_share(read_numbers(slice, dtype, big), dtype) < 0.97) continue;
    const steps = steps_of(slice, dtype, big);
    const bits = {}, lanes = {};
    for (const lag of LAGS) {
      const found = bits_between(steps, lag, float ? Infinity : 2 ** (8 * size));
      // one of the numbers of the group is noise and another isn't: they are the low and high halves of a larger number
      const noise = 8 * size - 2.6;
      const used = found?.lanes.filter(lane => lane > 0) ?? [];
      const halves = Math.max(...used) > noise || (dtype === 'uint8' && lag % 2 === 0) ? 2.2 : Infinity;
      if (found && Math.max(...used) - Math.min(...used) < halves) [bits[lag], lanes[lag]] = [found.mean, found.lanes];
    }
    // the distance between numbers of the same kind: 3 for RGB, 2 for the two halves of a complex number
    let lag = null;
    for (const k of LAGS) if (bits[k] !== undefined && (lag === null || bits[k] < bits[lag] - (lag === 1 ? 0.5 : 0.3))) lag = k;
    if (lag === null) continue;
    const type = float ? dtype : signed_type(slice, { dtype, big });
    ranked.push({ dtype: type, big, lag, bits, lanes: lanes[lag], float: !!DTYPES[type].float, cost: (bits[lag] + 1) / size });
  }
  // Floats that make sense are rarely a coincidence: integers must read far better. At about the same cost, the first of TYPES
  const better = (a, b) => (b.float && !a.float ? a.cost < 0.8 * b.cost : a.float && !b.float ? 0.8 * a.cost <= b.cost : a.cost < 0.98 * b.cost);
  const kept = [];
  for (const candidate of ranked) {
    const at = kept.findIndex(other => better(candidate, other));
    kept.splice(at < 0 ? kept.length : at, 0, candidate);
  }
  return kept;
};

// uint16, int16 or float16? The one whose values stay close together: -1 and 1 are far apart as uint16
const spread_of = values => {
  const sample = Float64Array.from({ length: Math.min(4096, values.length) }, (_, k) => values[Math.floor(k * values.length / Math.min(4096, values.length))]).sort();
  return sample[Math.floor(0.995 * (sample.length - 1))] - sample[Math.floor(0.005 * (sample.length - 1))];
};
const signed_type = (bytes, { dtype, big }) => {
  const slice = bytes.subarray(0, Math.floor(bytes.length / DTYPES[dtype].size) * DTYPES[dtype].size);
  const signed = dtype.replace('uint', 'int');
  const values = read_numbers(slice, signed, big);
  if (dtype === 'uint16') {
    // half floats of both signs: as integers, there would be large ones, negative and positive, and none in between
    let negative = 0, small = 0, large = 0;
    for (const v of values) {
      if (v < 0) negative++;
      const size = v & 0x7fff;
      if (size > 0 && size < 0x1000) small++;
      if (size > 0x4c00) large++;
    }
    const n = values.length;
    if (negative > 0.05 * n && negative < 0.95 * n && small < 0.05 * n && large < 0.01 * n && sensible_share(read_numbers(slice, 'float16', big), 'float16') > 0.97) return 'float16';
    // from 0 to 1, few under 1/64: as integers they'd stop at 15360, and leave out the dark half
    let most = 0, used = 0, usual = 0;
    for (const v of values) {
      if (v === 0) continue;
      used++;
      if (v < 0 || v > most) most = v < 0 ? Infinity : v;
      if (v >= 0x2400) usual++;
    }
    if (most > 0x3800 && most <= 0x3c00 && usual > 0.97 * used) return 'float16';
  }
  return spread_of(values) < 0.7 * spread_of(read_numbers(slice, dtype, big)) ? signed : dtype;
};

// ---- packed sensors' pixels
// The last byte of each group has the low bits of its pixels: noise, next to bytes that aren't
const packed_type = bytes => {
  const is_packed = period => {
    const found = bits_between(bytes, period, 256);
    if (!found || bits_between(bytes, 1, 256).mean < found.mean - 0.5) return false;
    const others = found.lanes.slice(0, -1);
    return found.lanes.at(-1) > Math.max(...others) + 1.2 && found.lanes.at(-1) > 4.4 && Math.max(...others) - Math.min(...others) < 0.8;
  };
  return is_packed(5) ? 'raw10' : is_packed(3) ? 'raw12' : null;
};

// ---- rows
const LONGEST_ROW = 26000;
const POSITIONS = 320;

/**
 * The number of values from a pixel to the one under it: { row, strength, near(distance), usually }, or null. lag: the values
 * of a pixel. strength: how much closer they are than any two pixels, from 0 to 1. near: the mean difference at a distance
 */
export const find_rows = (numbers, lag = 1) => {
  // always the same kind of array: engines make the loops much faster
  const values = Float64Array.from(numbers);
  const n = values.length;
  const longest = Math.min(LONGEST_ROW, Math.floor(n / 2));
  if (longest < 24) return null;
  const places = many => {
    const count = Math.min(many, n - longest);
    return Array.from({ length: count }, (_, k) => longest + Math.floor(k * (n - longest) / count));
  };
  const at = Int32Array.from(places(POSITIONS));
  const steps = Array.from(at, i => Math.abs(values[i] - values[i - lag])).filter(Number.isFinite).sort((a, b) => a - b);
  if (steps.length < at.length / 4) return null;
  // differences are cut at a few times the usual one between neighbours: how far apart two objects are says nothing
  let usual = steps[steps.length >> 1];
  if (!(usual > 0)) usual = steps.find(step => step > 0) ?? 0;
  if (!(usual > 0)) return null;
  const most = 4 * usual;
  const near_at = (positions, distance) => {
    let sum = 0;
    for (let k = 0; k < positions.length; k++) {
      const i = positions[k];
      const d = Math.abs(values[i] - values[i - distance]);
      if (d < most) sum += d;
      // missing values: on both sides they are the same
      else if (d === d || !(Number.isNaN(values[i]) && Number.isNaN(values[i - distance]))) sum += most;
    }
    return sum / positions.length / most;
  };
  // whole pixels only
  const count = Math.floor(longest / lag);
  const near = new Float64Array(count + 1).fill(1);
  for (let k = 1; k <= count; k++) near[k] = near_at(at, k * lag);
  const usually = Float64Array.from(near.subarray(1)).sort()[count >> 1];
  if (!(usually > 0.05)) return null;
  // pixels of the same row are close too: we look past them
  let first = 1;
  while (first < count && near[first] < 0.8 * usually) first++;
  first = Math.max(Math.ceil(8 / lag), first);
  if (first > count) return null;
  // the same with more pixels, for the rows about as long
  const more = Int32Array.from(places(16384));
  const measured = new Map();
  const closely = k => {
    if (!measured.has(k)) measured.set(k, k >= first && k <= count ? near_at(more, k * lag) : 1);
    return measured.get(k);
  };
  const refined = around => {
    let best = around;
    for (let k = around - 3; k <= around + 3; k++) if (closely(k) < closely(best)) best = k;
    return best;
  };
  // few pixels told which distances are worth a better look
  const closest = Array.from({ length: count - first + 1 }, (_, i) => first + i).sort((a, b) => near[a] - near[b] || a - b).slice(0, 24);
  let row = refined(closest.reduce((best, k) => (closely(k) < closely(best) ? k : best)));
  const lowest = closely(row);
  // two rows below is close as well: the shortest distance that is
  for (let k = Math.floor(row / first); k >= 2; k--) {
    const shorter = refined(Math.round(row / k));
    if (shorter >= first && Math.abs(shorter * k - row) <= k / 2 && closely(shorter) <= lowest + 0.3 * (usually - lowest)) {
      row = shorter;
      break;
    }
  }
  return { row: row * lag, strength: 1 - closely(row) / usually, near: distance => (distance > 0 && distance <= longest ? near_at(more, distance) : 1), usually };
};

// ---- sizes of images
const near_to = (a, b, tolerance) => Math.abs(a - b) <= tolerance * b;
const USUAL_SHAPES = [4 / 3, 16 / 9, 1, 3 / 2, 3 / 4, 2, 9 / 16, 16 / 10, 5 / 4, 2 / 3, 1 / 2];
const is_usual_shape = (width, height) => USUAL_SHAPES.some(shape => near_to(width / height, shape, 0.012));
const USUAL_WIDTHS = new Set([64, 96, 128, 160, 176, 224, 240, 256, 299, 320, 352, 384, 400, 416, 448, 480, 512, 576, 600, 608, 640, 720, 752, 768, 800, 848, 864, 960, 1024, 1080, 1152, 1200, 1216, 1224, 1280, 1344, 1366,
  1392, 1440, 1456, 1536, 1600, 1632, 1680, 1920, 1936, 2000, 2016, 2028, 2040, 2048, 2160, 2304, 2448, 2560, 2592, 2688, 3000, 3024, 3072, 3264, 3280, 3840, 4000, 4032, 4056, 4096, 4208, 4608, 5120, 5184, 5472, 6000, 6016, 7680, 8000, 8064, 8192, 9216, 12000, 12288, 16320]);

/** What a file's name says: depth_640x480_u16.bin, frame.1920x1080.rggb.raw10 */
export const hints_of = path => {
  const name = String(path ?? '').split('/').at(-1).toLowerCase();
  const size = /(?:^|[^\d.])(\d{2,5})[x×](\d{2,5})(?:[x×](\d{1,2}))?(?![\d.]*\d)/.exec(name);
  const hints = { width: size ? Number(size[1]) : null, height: size ? Number(size[2]) : null, channels: size?.[3] ? Number(size[3]) : null, dtype: null, big: false, colors: null };
  for (const word of name.split(/[^a-z0-9]+/)) {
    const type = /^(?:u?int(?:8|16|32|64)|[uif](?:8|16|32|64)|b?float(?:16|32|64)|float|double|raw1[02]|mipi1[02])(?:le|be)?$/.test(word) ? as_layout(word) : null;
    if (type && !hints.dtype) Object.assign(hints, { dtype: type.dtype, big: type.big });
    if (word === 'be') hints.big = true;
    if (COLORS[word]) hints.colors = word;
    if (word === 'yuv420' || word === 'yuv420p' || word === 'yuv') hints.colors = 'i420';
  }
  return hints;
};

const layout_of = values => ({ big: false, offset: 0, width: null, height: null, channels: 1, stride: null, colors: null, planar: false, transpose: false, flip: false, ...values });
const HEADER = 4096;
const words_for = confidence => confidence >= 0.65 ? 'likely' : 'maybe';
const guess = (kind, layout, confidence, why, more) => ({ kind, layout, text: format_layout(layout), confidence: Math.min(0.99, Math.round(confidence * 100) / 100), sure: words_for(confidence), why, ...more });

// Where a row starts: where values jump from the end of a row to the start of the next. null when nothing jumps
const row_start = (values, first_index, row, lag) => jump_of(values, first_index, row, lag).start;
const jump_of = (values, first_index, row, lag) => {
  const sums = new Float64Array(row), counts = new Uint32Array(row);
  const steps = [];
  for (let i = lag; i < values.length; i += 1) {
    const step = Math.abs(values[i] - values[i - lag]);
    if (!Number.isFinite(step)) continue;
    const column = (first_index + i) % row;
    sums[column] += step;
    counts[column]++;
    if (i % 97 === 0) steps.push(step);
  }
  const means = sums.map((sum, i) => (counts[i] ? sum / counts[i] : 0));
  const usual = Float64Array.from(means).sort()[row >> 1];
  let best = 0;
  for (let i = 0; i < row; i++) if (means[i] > means[best]) best = i;
  // the first of the pixel's channels
  const sharp = means[best] / (usual || 1e-300);
  best -= best % lag;
  return { start: means[best] > 0 && means[best] >= 1.6 * (usual || 1e-300) ? best : null, sharp };
};

const MOSAIC = 'Every second value of every second row goes together: the mosaic of a sensor (which color is first is a guess)';
const CHANNELS = { 3: ['rgb', 'Every third value goes together: red, green, blue'], 4: ['rgba', 'Every fourth value goes together: red, green, blue, alpha'] };
const image_guess = ({ window, from, size, hints, tail }, { dtype, big, lag, bits }) => {
  const { size: bytes_per, packed } = DTYPES[dtype];
  const values = packed ? window : read_numbers(window, dtype, big);
  const value_size = packed ? 1 : bytes_per;
  const group = packed ? packed[1] : lag;
  // a mosaic with little color looks like an image of one color, whose second row below is closer than the next one
  const rows = find_rows(values, group);
  if (!rows || rows.strength < 0.25) return null;
  let { row } = rows;
  const { near, usually, strength } = rows;
  // rows about as long fit the file better: neighbours in the row below are nearly as close
  const leftover = length => size % (length * value_size);
  if (leftover(row) > 0) {
    const others = [1, -1, 2, -2].map(k => row + k * group).filter(length => length > 8 && leftover(length) === 0 && near(length) < near(row) + 0.12 * usually);
    if (others.length) [row] = others;
    // there is a header: with the right length, all rows start at the same place, and values jump there
    else if (from % value_size === 0) {
      let sharpest = 0;
      for (const length of [0, 1, -1, 2, -2].map(k => rows.row + k * group)) {
        const { sharp } = length > 8 && near(length) < near(rows.row) + 0.2 * usually ? jump_of(values, from / value_size, length, group) : { sharp: 0 };
        if (sharp > 1.15 * sharpest) {
          sharpest = sharp;
          row = length;
        }
      }
    }
  }
  const why = [`Values are close to the ones ${row} further, as with the pixel below`];
  let channels = 1, colors = null, width = row;
  // half as far would be the next row, of other colors: diagonal neighbours have the same green
  const is_mosaic = () => row % 2 === 0 && row > 32 && Math.min(near(row / 2 - 1), near(row / 2), near(row / 2 + 1)) < 0.85 * usually;
  if (packed) width = row / packed[1] * packed[0];
  else if ((lag === 2 || (lag === 4 && near(2) < 1.2 * near(4)) || (lag === 1 && bits[2] < bits[1] - 0.2)) && is_mosaic()) {
    row /= 2;
    width = row;
    colors = 'rggb';
    why.push(MOSAIC);
  } else if (lag > 1) {
    channels = lag;
    width = row / lag;
    if (CHANNELS[lag]) {
      colors = CHANNELS[lag][0];
      why.push(CHANNELS[lag][1]);
    }
  }
  if (!Number.isInteger(width) || width < 16) return null;
  const row_size = row * value_size;
  if (size / row_size < 8) return null;

  // the header, or what's after the image
  let height = Math.floor(size / row_size), offset = 0;
  const left = size - height * row_size;
  const starts = from % value_size === 0 ? row_start(values, from / value_size, row, group) : null;
  if (left > 0) {
    const jump = starts === null ? null : starts * value_size;
    if (jump === 0) offset = 0;
    else if (jump !== null && jump <= left) offset = jump;
    else offset = left <= HEADER ? left : 0;
    height = Math.floor((size - offset) / row_size);
  }
  let confidence = 0.4 * Math.min(1, strength / 0.6) + (left === 0 ? 0.3 : left <= 1024 ? 0.18 : 0);
  why.push(left === 0 ? `Rows of ${width} pixels fill the file` : `Rows of ${width} pixels fill the file but ${left} bytes${offset ? ', a header' : ' at its end'}`);
  if (left > 0) confidence += starts === null ? -0.12 : offset === left ? 0.08 : 0;
  if (USUAL_WIDTHS.has(width)) confidence += 0.1;

  // several images one after the other, or chroma after the luma
  let frames = 1;
  if (dtype === 'uint8' && channels === 1 && !colors && height % 3 === 0 && width % 4 === 0 && tail.length >= 4 * width) {
    // U and V in turn, or one after the other in rows half as long
    const chroma = tail.subarray(Math.max(0, tail.length - Math.floor(size / 3)));  // small files' tail has some luma
    const one = bits_between(chroma, 1, 256)?.mean, two = bits_between(chroma, 2, 256)?.mean;
    const half = mean_step(chroma, width / 2), between = mean_step(chroma, width / 2 + width / 4);
    colors = two < one - 0.3 ? 'nv12' : half < 0.6 * between ? 'i420' : null;
    if (colors) {
      height = height * 2 / 3;
      confidence += 0.1;
      why.push(`After ${height} rows, its colors at half the resolution`);
    }
  }
  if (!is_usual_shape(width, height) && height > width && !COLORS[colors]?.yuv) {
    for (const shape of USUAL_SHAPES) {
      const one = Math.round(width / shape);
      if (one > 1 && height % one === 0 && near_to(width / one, shape, 0.004)) {
        frames = height / one;
        height = one;
        why.push(`${frames} images, if they are ${width}x${one}`);
        break;
      }
    }
  }
  if (is_usual_shape(width, height)) confidence += frames > 1 ? 0.05 : 0.12;
  if (height > 6 * width || width > 12 * height) confidence -= 0.2;
  // what's next to a pixel is close too. In an array of structs, only what's under is
  if (!packed && near(colors && !COLORS[colors].channels && !COLORS[colors].yuv ? 2 : group) > 0.75 * usually) confidence -= 0.35;
  // images of two channels of bytes are rare, 16-bit ones aren't
  if (channels === 2 && bytes_per === 1) confidence -= 0.15;
  if (hints.width === width && hints.height === height) confidence += 0.3;
  const layout = layout_of({ dtype, big, offset, width, height, channels, colors: hints.colors && (!COLORS[hints.colors].channels || COLORS[hints.colors].channels === channels) && !(COLORS[hints.colors].yuv && dtype !== 'uint8') ? hints.colors : colors });
  return confidence >= 0.4 ? guess('image', layout, confidence, why, { frames }) : null;
};

const mean_step = (values, distance) => {
  let sum = 0;
  for (let i = distance; i < values.length; i++) sum += Math.abs(values[i] - values[i - distance]);
  return sum / (values.length - distance);
};

// The size is in the file's name: which type makes it fit?
const named_guess = ({ size, hints, types }) => {
  const { width, height } = hints;
  if (!width || !height) return null;
  const candidates = [];
  const channels = hints.channels ? [hints.channels] : COLORS[hints.colors]?.channels ? [COLORS[hints.colors].channels] : [1, 3, 4, 2];
  const dtypes = hints.dtype ? [[hints.dtype, hints.big]] : [...types.map(({ dtype, big }) => [dtype, big]), ...TYPES, ['raw10', false], ['raw12', false]];
  const colors_of = c => [hints.colors, ...(hints.colors ? [] : c === 3 ? ['rgb'] : c === 4 ? ['rgba'] : [null, 'nv12'])];
  for (const [dtype, big] of dtypes)
    for (const c of channels)
      for (const colors of colors_of(c)) {
        const { yuv, channels: of_colors, cfa } = COLORS[colors] ?? {};
        if ((yuv && (dtype !== 'uint8' || c > 1)) || (of_colors && of_colors !== c) || (cfa && c > 1) || (DTYPES[dtype].packed && c > 1)) continue;
        const layout = layout_of({ dtype, big, width, height, channels: c, colors });
        const bytes = frame_bytes(layout);
        const left = size % bytes;
        const frames = Math.floor(size / bytes);
        if (frames >= 1 && left <= HEADER) candidates.push({ layout: { ...layout, offset: left }, frames, left });
      }
  // one image, without a header; then as the types were ranked
  const rank = ({ left, frames }) => (left ? 2 : 0) + (frames > 1 ? 1 : 0);
  const [best] = candidates.sort((a, b) => rank(a) - rank(b));
  if (!best) return null;
  const why = [`Its name says ${width}x${height}${hints.dtype ? ` and ${hints.dtype}` : ''}`, best.left ? `That leaves a header of ${best.left} bytes` : best.frames > 1 ? `That makes ${best.frames} images` : 'That is exactly its size'];
  return guess('image', best.layout, best.left ? 0.75 : best.frames > 1 ? 0.8 : 0.95, why, { frames: best.frames });
};

/** The length of a struct, when the file is an array of them: { stride, strength }, or null */
export const find_stride = bytes => {
  const longest = Math.min(1024, Math.floor(bytes.length / 4));
  if (longest < 12) return null;
  const count = Math.min(4096, bytes.length - longest);
  const same = new Float64Array(longest + 1);
  for (let distance = 1; distance <= longest; distance++) {
    let equal = 0;
    for (let k = 0; k < count; k++) {
      const i = longest + Math.floor(k * (bytes.length - longest) / count);
      if (bytes[i] === bytes[i - distance]) equal++;
    }
    same[distance] = equal / count;
  }
  const usually = Float64Array.from(same.subarray(1)).sort()[longest >> 1];
  let most = 0;
  for (let distance = 1; distance <= longest; distance++) most = Math.max(most, same[distance]);
  if (most < usually + 0.12) return null;
  let stride = 1;
  while (same[stride] < most - 0.12 * (most - usually)) stride++;
  return { stride, strength: (most - usually) / (1 - usually) };
};

/**
 * What a file may be. head, window, tail: its first bytes, a part of its middle (`from`: where it starts, window_of()), its last.
 * => { format, text, entropy, guesses }: the format it says it has, whether it's text, and guesses, the most likely first, each
 * { kind: 'image' | 'numbers' | 'records' | 'compressed' | 'empty', layout?, text?, stride?, confidence, sure, why }
 */
export const guess_contents = ({ head, window, from, tail, size, path }) => {
  const format = identify(head, size);
  const entropy = entropy_of(histogram_of([{ bytes: window }]));
  if (!size) return { format: null, text: false, entropy: 0, guesses: [{ kind: 'empty', confidence: 1, sure: 'likely', why: ['It has no bytes'] }] };
  if (!format && is_text(head) && is_text(window.subarray(0, 65536))) return { format, text: true, entropy, guesses: [] };
  const first = window[0];
  if (window.every(byte => byte === first)) return { format, text: false, entropy, guesses: [{ kind: 'constant', value: first, confidence: 0.99, sure: 'likely', why: [`Every byte read is ${first.toString(16).padStart(2, '0').toUpperCase()}`] }] };
  if (format) return { format, text: false, entropy, guesses: [] };
  const hints = hints_of(path);
  // from a multiple of the largest type's size
  const start = Math.max(0, Math.floor((window.length - RANKED) / 2 / 240) * 240);
  const middle = window.subarray(start, start + RANKED);
  const types = rank_types(middle);
  const guesses = [];
  const named = named_guess({ size, hints, types });
  if (named) guesses.push(named);
  const context = { window, from, size, hints, tail };
  const packed = packed_type(middle);
  const packed_image = packed && image_guess(context, { dtype: packed, big: false, lag: 1, bits: {} });
  // the types that read about as well as the best one
  const images = packed_image ? [packed_image] : types.slice(0, 2).filter(({ cost }) => cost < 1.35 * types[0].cost).map(type => image_guess(context, type)).filter(Boolean);
  // the bits of floats, as integers, look about the same
  if (images[1] && DTYPES[images[0].layout.dtype].float && !DTYPES[images[1].layout.dtype].float && images[0].layout.width === images[1].layout.width) images.pop();
  images.forEach((image, i) => { image.confidence = Math.round((image.confidence - 0.12 * i) * 100) / 100; });
  for (const image of images) if (!guesses.some(({ layout }) => layout && layout.width === image.layout.width && layout.height === image.layout.height && layout.dtype === image.layout.dtype) && guesses.length < 3) guesses.push(image);
  const [best] = types;
  const noise = entropy > 7.9 || (entropy > 7.5 && size < 4096);
  const is_float = best?.float;
  const records = find_stride(middle);
  const is_records = records && records.strength > 0.3 && records.stride > 8 && records.stride % (best && is_float ? DTYPES[best.dtype].size : 1) === 0;
  const likely_image = guesses.some(({ confidence }) => confidence >= 0.65);
  if (is_records && !likely_image && !(is_float && best.cost < 5 && records.strength < 0.5)) {
    const left = size % records.stride;
    guesses.push(guess('records', layout_of({ dtype: 'uint8', offset: left }), 0.35 + 0.45 * records.strength + (left === 0 ? 0.15 : 0),
      [`Bytes come back every ${records.stride}`, left ? `${Math.floor(size / records.stride)} of them, after ${left} bytes` : `${size / records.stride} of them fill the file`], { stride: records.stride, text: `every ${records.stride} bytes` }));
  }
  if (best && (is_float || best.cost < 5.5) && !(noise && !is_float)) {
    const left = size % DTYPES[best.dtype].size;
    const why = [is_float ? 'Read as such, all its values make sense' : `Read as such, neighbours are close: ${best.cost.toFixed(1)} bits per byte to say the next one`];
    if (best.lag > 1) why.push(`Every ${best.lag === 2 ? 'second' : best.lag === 3 ? 'third' : 'fourth'} value goes together`);
    guesses.push(guess('numbers', layout_of({ dtype: best.dtype, big: best.big, channels: 1 }), Math.min(likely_image ? 0.6 : 1, is_float ? 0.85 : 0.9 - best.cost / 12) - (left ? 0.1 : 0), why, { lag: best.lag }));
  }
  if (noise && !likely_image && !(is_float && best.cost < 7))
    guesses.push({ kind: 'compressed', confidence: 0.8, sure: 'likely', why: [`${entropy.toFixed(2)} bits of entropy per byte, of 8: nothing to predict`] });
  guesses.sort((a, b) => b.confidence - a.confidence);
  return { format, text: false, entropy, guesses: guesses.slice(0, 5) };
};
