// A plane of numbers: its statistics, its smaller versions for when people zoom out, its colors, and its difference with
// another. No DOM, no file format, and nothing about the viewer: the files are read in readers.js, and what's drawn over
// a field (labels, boxes) is the image viewer's, like over any image.
//
// Missing values are NaN: left out of every statistic, and of the averages. Infinite values are left out too, and counted.
// A plane is { width, height, data } (rows from the top of the screen).

const SAMPLE = 500_000;

// The 1st and 99th percentiles of a sample of the values
const percentiles = data => {
  // a step that doesn't fall on the same columns of each row
  const every = Math.max(1, Math.floor(data.length / SAMPLE)) | 1;
  const picked = new Float64Array(Math.ceil(data.length / every));
  let n = 0;
  for (let i = 0; i < data.length; i += every) if (Number.isFinite(data[i])) picked[n++] = data[i];
  if (!n) return null;
  const sorted = picked.subarray(0, n).sort();
  const at = q => sorted[Math.min(n - 1, Math.round(q * (n - 1)))];
  return [at(0.01), at(0.99)];
};

// => { count, missing, infinite, min, max, mean, rms, low, high }: count is how many values the others are about, and
// they are null when there are none. low, high: the 1st and 99th percentiles
export const plane_stats = ({ data }) => {
  let [min, max, sum, squares, count, infinite] = [Infinity, -Infinity, 0, 0, 0, 0];
  for (let i = 0; i < data.length; i++) {
    const v = data[i];
    if (v !== v) continue;
    if (v === Infinity || v === -Infinity) {
      infinite++;
      continue;
    }
    if (v < min) min = v;
    if (v > max) max = v;
    sum += v;
    squares += v * v;
    count++;
  }
  const missing = data.length - count - infinite;
  if (!count) return { count, missing, infinite, min: null, max: null, mean: null, rms: null, low: null, high: null };
  const [low, high] = percentiles(data) ?? [min, max];
  return { count, missing, infinite, min, max, mean: sum / count, rms: Math.sqrt(squares / count), low, high };
};

// The values from the first to the last color, the same for all the planes compared: from the lowest to the highest,
// unless a few outliers would leave the others a tenth of the colors. Then their 1st and 99th percentiles.
const STRETCHED = 10;
export const default_window = all_stats => {
  const known = all_stats.filter(stats => stats?.count);
  if (!known.length) return [0, 1];
  const least = key => Math.min(...known.map(stats => stats[key]));
  const most = key => Math.max(...known.map(stats => stats[key]));
  const [min, max, low, high] = [least('min'), most('max'), least('low'), most('high')];
  if (!(max > min)) return [min, max];
  return high > low && max - min > STRETCHED * (high - low) ? [low, high] : [min, max];
};


// --- The difference: first - second ---

// Where only one of them has a value, there's no difference: these stand for it, in the difference's values
export const ONLY_FIRST = Infinity;
export const ONLY_SECOND = -Infinity;
const subtract = (a, b) => {
  const d = a - b;
  if (Number.isFinite(d)) return d;
  const [has_a, has_b] = [Number.isFinite(a), Number.isFinite(b)];
  return has_a && !has_b ? ONLY_FIRST : has_b && !has_a ? ONLY_SECOND : NaN;
};

// => { count, missing, only_first, only_second, differ, min, max, largest, at: [x, y] (where the largest is), mean, rms }
export const difference_stats = (first, second) => {
  const [a, b] = [first.data, second.data];
  let [min, max, largest, where, sum, squares] = [Infinity, -Infinity, 0, -1, 0, 0];
  let [count, only_first, only_second, differ] = [0, 0, 0, 0];
  for (let i = 0; i < a.length; i++) {
    const d = a[i] - b[i];
    if (d - d !== 0) {  // NaN or infinite
      const mark = subtract(a[i], b[i]);
      if (mark === ONLY_FIRST) only_first++;
      else if (mark === ONLY_SECOND) only_second++;
      continue;
    }
    count++;
    if (d < min) min = d;
    if (d > max) max = d;
    if (d === 0) continue;
    differ++;
    sum += d;
    squares += d * d;
    if (d > largest || -d > largest) {
      largest = Math.abs(d);
      where = i;
    }
  }
  const missing = a.length - count - only_first - only_second;
  if (!count) return { count, missing, only_first, only_second, differ, min: null, max: null, largest: null, at: null, mean: null, rms: null };
  return {
    count, missing, only_first, only_second, differ, min, max,
    largest: where < 0 ? 0 : a[where] - b[where],
    at: where < 0 ? null : [where % first.width, Math.floor(where / first.width)],
    mean: sum / count,
    rms: Math.sqrt(squares / count),
  };
};


// --- Zoomed out ---

// Half the size: each cell from (up to) 2 x 2 of the values, merged by `merge(values, n)`
const halve = ({ width, height, at, Output }, merge) => {
  const [w, h] = [Math.ceil(width / 2), Math.ceil(height / 2)];
  const data = new Output(w * h);
  const cell = new Float64Array(4);
  for (let y = 0; y < h; y++) {
    const [top, bottom] = [2 * y * width, 2 * y + 1 < height ? (2 * y + 1) * width : -1];
    for (let x = 0; x < w; x++) {
      const right = 2 * x + 1 < width;
      let n = 0;
      cell[n++] = at(top + 2 * x);
      if (right) cell[n++] = at(top + 2 * x + 1);
      if (bottom >= 0) cell[n++] = at(bottom + 2 * x);
      if (right && bottom >= 0) cell[n++] = at(bottom + 2 * x + 1);
      data[y * w + x] = merge(cell, n);
    }
  }
  return { width: w, height: h, data };
};
// the mean of the values there are
const mean_of = (cell, n) => {
  let [sum, count] = [0, 0];
  for (let i = 0; i < n; i++) if (Number.isFinite(cell[i])) {
    sum += cell[i];
    count++;
  }
  // infinite values show where nothing else does
  return count ? sum / count : cell[0];
};
// the largest difference: one pixel that differs shows from afar. And first, a value that only one of them has
const largest_of = (cell, n) => {
  let largest = NaN;
  for (let i = 0; i < n; i++) {
    const v = cell[i];
    if (v !== v) continue;
    if (largest !== largest || Math.abs(v) > Math.abs(largest)) largest = v;
  }
  return largest;
};

// What tiles are drawn from: level(scale) is the plane with cells of scale x scale values (scale: a power of 2), made
// when it's first needed
const pyramid = first => {
  const levels = [first];
  return scale => {
    const index = Math.round(Math.log2(scale));
    while (levels.length <= index) levels.push(first.next(levels[levels.length - 1]));
    return levels[index];
  };
};
export const plane_levels = plane => pyramid({
  ...plane,
  at: i => plane.data[i],
  next: ({ width, height, data }) => halve({ width, height, at: i => data[i], Output: Float32Array }, mean_of),
});
export const difference_levels = (first, second) => pyramid({
  width: first.width,
  height: first.height,
  at: i => subtract(first.data[i], second.data[i]),
  next: ({ width, height, data, at }) => halve({ width, height, at: data ? i => data[i] : at, Output: Float32Array }, largest_of),
});


// --- Colors ---

export const TILE = 256;
// Missing values are a gray checkerboard, that no colormap has. In a difference, a color says who has a value.
export const MISSING = [[125, 135, 150], [165, 173, 186]];
export const ONLY_FIRST_COLOR = [224, 158, 0];
export const ONLY_SECOND_COLOR = [0, 158, 115];

// The tile (x, y) of a level, as r g b a. window: the values of the first and last colors, lut: 256 colors, r g b.
// is_difference: infinite values say that only one side has a value
export const draw_tile = (level, { x, y, window: [low, high], lut, is_difference = false }) => {
  const [left, top] = [x * TILE, y * TILE];
  const width = Math.min(TILE, level.width - left);
  const height = Math.min(TILE, level.height - top);
  if (!(width > 0 && height > 0)) throw new Error('This tile is out of the field');
  const at = level.data ? null : level.at;
  const { data } = level;
  const pixels = new Uint8ClampedArray(4 * width * height);
  const span = high - low;
  let o = 0;
  for (let j = top; j < top + height; j++)
    for (let i = left; i < left + width; i++, o += 4) {
      const v = at ? at(j * level.width + i) : data[j * level.width + i];
      pixels[o + 3] = 255;
      if (v !== v || (is_difference && (v === ONLY_FIRST || v === ONLY_SECOND))) {
        const color = v !== v ? MISSING[(i + j) & 1] : v === ONLY_FIRST ? ONLY_FIRST_COLOR : ONLY_SECOND_COLOR;
        pixels[o] = color[0];
        pixels[o + 1] = color[1];
        pixels[o + 2] = color[2];
        continue;
      }
      // a window of one value: the middle color for it
      const t = span > 0 ? (v - low) / span : v < low ? 0 : v > low ? 1 : 0.5;
      const c = 3 * Math.round(255 * (t < 0 ? 0 : t > 1 ? 1 : t));
      pixels[o] = lut[c];
      pixels[o + 1] = lut[c + 1];
      pixels[o + 2] = lut[c + 2];
    }
  return { width, height, pixels };
};

// The values of a region of the plane, row by row
export const region_values = (plane, { x, y, w, h }) => {
  const values = new Float64Array(w * h);
  for (let j = 0; j < h; j++) values.set(plane.data.subarray((y + j) * plane.width + x, (y + j) * plane.width + x + w), j * w);
  return values;
};
