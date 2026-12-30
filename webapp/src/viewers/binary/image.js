// Draws images from numbers, for the image viewer's tiles: gray levels through a colormap, colors, and the difference.
import { COLORS } from './layout';
import { usual_range } from './stats';
import { colormap } from '../../image-viewer/colormaps';

export const COLORMAPS = ['gray', 'viridis', 'turbo', 'inferno'];
const GRAY = Uint8Array.from({ length: 768 }, (_, i) => Math.floor(i / 3));
const colors_of = name => (name && name !== 'gray' && COLORMAPS.includes(name) ? colormap(name) : GRAY);
const MISSING = [214, 60, 180];
const CELLS = 256;

// Which color each cell of a mosaic has: 0 1 2 for red green blue, by [row % 2, column % 2]
const MOSAICS = { rggb: [0, 1, 1, 2], bggr: [2, 1, 1, 0], grbg: [1, 0, 2, 1], gbrg: [1, 2, 0, 1] };
export const is_mosaic = layout => !!COLORS[layout.colors]?.cfa;
const mosaic_of = layout => {
  const cells = MOSAICS[layout.colors];
  // transposed, rows are columns
  return layout.transpose ? [cells[0], cells[2], cells[1], cells[3]] : cells;
};

/** Gray world: what makes a mosaic's green cast go. For display only */
const balance_of = ({ data, width, height }, cells, low) => {
  const sums = [0, 0, 0], counts = [0, 0, 0];
  const step = Math.max(1, Math.floor(Math.sqrt(width * height / 100_000)));
  for (let y = 0; y < height - 1; y += 2 * step)
    for (let x = 0; x < width - 1; x += 2 * step)
      for (let k = 0; k < 4; k++) {
        const color = cells[k];
        sums[color] += Math.max(0, data[(y + (k >> 1)) * width + x + (k & 1)] - low);
        counts[color]++;
      }
  const means = sums.map((sum, i) => sum / Math.max(1, counts[i]));
  return means.map(mean => (mean > 0 ? Math.min(8, Math.max(0.125, means[1] / mean)) : 1));
};

/** The values black and white (or the first and last color) stand for, when people didn't choose */
export const default_window = (frame, layout) => {
  if (COLORS[layout.colors]?.yuv) return [0, 255];
  if ((layout.dtype === 'uint8' && frame.channels >= 3)) return [0, 255];
  const [low, high] = usual_range(frame.data);
  if (layout.dtype === 'uint8' && high - low > 64) return [0, 255];
  return high > low ? [low, high] : [low - (low === 0 ? 0 : 0.5), low + 1];
};

/** How the frame is drawn: 'color' or a channel's number */
export const default_channel = (frame, layout) => (frame.channels === 3 || (frame.channels === 4 && (layout.dtype === 'uint8' || layout.colors)) || is_mosaic(layout) ? 'color' : 0);

const canvas_of = (width, height) => {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  return canvas;
};

const CLAMP = v => (v < 0 ? 0 : v > 255 ? 255 : v);
// frame => (x, y, rgb): writes the color of a pixel
const painter = (frame, { layout, window: [low, high], colormap: name, channel }) => {
  const { data, width, height, channels } = frame;
  const scale = 255 / ((high - low) || 1);
  if (channel === 'color' && is_mosaic(layout)) {
    const cells = mosaic_of(layout);
    const gains = balance_of(frame, cells, low);
    return (x, y, rgb) => {
      const sums = [0, 0, 0], counts = [0, 0, 0];
      for (let j = Math.max(0, y - 1); j <= Math.min(height - 1, y + 1); j++)
        for (let i = Math.max(0, x - 1); i <= Math.min(width - 1, x + 1); i++) {
          const color = cells[2 * (j & 1) + (i & 1)];
          // the pixel's own color weighs more
          const weight = i === x && j === y ? 4 : 1;
          sums[color] += weight * data[j * width + i];
          counts[color] += weight;
        }
      for (let c = 0; c < 3; c++) rgb[c] = CLAMP((sums[c] / Math.max(1, counts[c]) - low) * gains[c] * scale);
    };
  }
  if (channel === 'color' && channels >= 3) {
    if (COLORS[layout.colors]?.yuv) return (x, y, rgb) => {
      const i = (y * width + x) * 3;
      // full range, BT.601: what most sensors' pipelines write
      const luma = (data[i] - low) * scale, u = data[i + 1] - 128, v = data[i + 2] - 128;
      rgb[0] = CLAMP(luma + 1.402 * v);
      rgb[1] = CLAMP(luma - 0.344136 * u - 0.714136 * v);
      rgb[2] = CLAMP(luma + 1.772 * u);
    };
    const [r, b] = layout.colors === 'bgr' || layout.colors === 'bgra' ? [2, 0] : [0, 2];
    return (x, y, rgb) => {
      const i = (y * width + x) * channels;
      rgb[0] = CLAMP((data[i + r] - low) * scale);
      rgb[1] = CLAMP((data[i + 1] - low) * scale);
      rgb[2] = CLAMP((data[i + b] - low) * scale);
    };
  }
  const lut = colors_of(name);
  const which = channel === 'color' ? 0 : Math.min(channels - 1, channel);
  return (x, y, rgb) => {
    const v = data[(y * width + x) * channels + which];
    if (v !== v) { [rgb[0], rgb[1], rgb[2]] = MISSING; return; }
    const at = 3 * Math.round(CLAMP((v - low) * scale));
    rgb[0] = lut[at]; rgb[1] = lut[at + 1]; rgb[2] = lut[at + 2];
  };
};

// Each cell is the mean of a few of its pixels: zoomed out, thin lines don't come and go
const draw = (paint, { width, height }, { scale, x, y }) => {
  const [left, top] = [CELLS * scale * x, CELLS * scale * y];
  const [columns, rows] = [Math.min(CELLS, Math.ceil((width - left) / scale)), Math.min(CELLS, Math.ceil((height - top) / scale))];
  const canvas = canvas_of(Math.max(1, columns), Math.max(1, rows));
  const context = canvas.getContext('2d');
  const image = context.createImageData(canvas.width, canvas.height);
  const taken = Math.min(scale, 3);
  const rgb = [0, 0, 0];
  for (let j = 0, o = 0; j < rows; j++)
    for (let i = 0; i < columns; i++, o += 4) {
      let r = 0, g = 0, b = 0;
      for (let k = 0; k < taken * taken; k++) {
        const px = Math.min(width - 1, left + i * scale + Math.floor((k % taken + 0.5) * scale / taken));
        const py = Math.min(height - 1, top + j * scale + Math.floor((Math.floor(k / taken) + 0.5) * scale / taken));
        paint(px, py, rgb);
        r += rgb[0]; g += rgb[1]; b += rgb[2];
      }
      const n = taken * taken;
      image.data[o] = r / n; image.data[o + 1] = g / n; image.data[o + 2] = b / n; image.data[o + 3] = 255;
    }
  context.putImageData(image, 0, 0);
  return canvas;
};

export const tile_loader = (frame, options) => {
  const paint = painter(frame, options);
  return async tile => draw(paint, frame, tile);
};

/** The difference, largest channel: red where the first has more, blue where it has less. reach: what the last color stands for */
export const difference_tile = (a, b, { channel }, reach, tile) => {
  const lut = colormap('diverging');
  const paint = (x, y, rgb) => {
    const at = (y * a.width + x) * a.channels, other = (y * b.width + x) * b.channels;
    let d = 0;
    if (x < b.width && y < b.height) {
      if (channel === 'color') {
        for (let c = 0; c < a.channels; c++) {
          const step = a.data[at + c] - b.data[other + c];
          if (Math.abs(step) > Math.abs(d) || step !== step) d = step;
        }
      } else d = a.data[at + channel] - b.data[other + channel];
    }
    // infinite on both sides, or missing on both: the same
    if (d !== d) {
      const [v, w] = [a.data[at + (channel === 'color' ? 0 : channel)], b.data[other + (channel === 'color' ? 0 : channel)]];
      if (Object.is(v, w)) d = 0;
      else { [rgb[0], rgb[1], rgb[2]] = MISSING; return; }
    }
    const i = 3 * Math.round(255 * Math.min(1, Math.max(0, 0.5 + 0.5 * d / reach)));
    rgb[0] = lut[i]; rgb[1] = lut[i + 1]; rgb[2] = lut[i + 2];
  };
  return draw(paint, a, tile);
};

/** The values of a region, for the numbers written on pixels */
export const region_values = ({ data, width, channels }, { x, y, w, h }) => {
  const values = new Float64Array(w * h * channels);
  for (let j = 0; j < h; j++) for (let i = 0; i < w * channels; i++) values[j * w * channels + i] = data[((y + j) * width + x) * channels + i];
  return { width: w, height: h, channels, data: values };
};

/** The whole frame in a small canvas, for the guesses */
export const thumbnail = (frame, options, most = 160) => {
  const scale = Math.max(1, Math.ceil(Math.max(frame.width, frame.height) / most));
  return draw(painter(frame, options), frame, { scale, x: 0, y: 0 });
};
