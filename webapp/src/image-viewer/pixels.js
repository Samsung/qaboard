// Pixel values: the displayed ones, read from what the viewer draws (8-bit RGB), and the image's own values (e.g.
// 16-bit, raw Bayer...) that apps can give with the `getPixels(image, region, { signal })` prop: see pixelTiles.js.

export const formatNumber = (value, base = 10) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return String(value);
  if (base === 16 && Number.isInteger(value)) return `0x${value.toString(16)}`;
  if (Number.isInteger(value)) return String(value);
  return value.toPrecision(4).replace(/\.?0+$/, '');
};

export const formatSigned = value => `${value > 0 ? '+' : value < 0 ? '−' : ''}${formatNumber(Math.abs(value))}`;

// Black or white, whichever is readable on this color
export const textColorOn = (r, g, b) => (0.299 * r + 0.587 * g + 0.114 * b) > 140 ? '#000' : '#fff';

// The image pixels visible in a view, given where the image is drawn:
//   origin: the view coordinates of the image's top-left corner, scale: view pixels per image pixel
// Returns { x0, y0, x1, y1 } (x1, y1 excluded), or null when nothing is visible
export const visiblePixels = ({ origin, scale }, view, size) => {
  if (!(scale > 0)) return null;
  const x0 = Math.max(0, Math.floor(-origin.x / scale));
  const y0 = Math.max(0, Math.floor(-origin.y / scale));
  const x1 = Math.min(size.width, Math.ceil((view.width - origin.x) / scale));
  const y1 = Math.min(size.height, Math.ceil((view.height - origin.y) / scale));
  if (x1 <= x0 || y1 <= y0) return null;
  return { x0, y0, x1, y1 };
};

// The size of the text in a pixel, or null when it doesn't fit: we show values when users zoomed in enough
export const MIN_CELL = 30;
export const cellFont = (cell, lines, digits) => {
  if (cell < MIN_CELL) return null;
  const by_height = (cell * 0.85) / (lines * 1.15);
  const by_width = (cell * 0.9) / (Math.max(digits, 1) * 0.62);
  const size = Math.min(16, by_height, by_width);
  // several lines of tiny text are unreadable
  return size >= (lines > 1 ? 9 : 7) ? Math.floor(size * 2) / 2 : null;
};

// The difference of two pixels' own values, channel by channel: first − second, or null when they can't be compared.
// Pixels with as many channels are subtracted as they are. Otherwise, by their number of channels: 1 is gray, 2 gray
// and alpha, 3 RGB, 4 RGBA: gray counts in each color channel (like the server's comparison, and like the display),
// and alpha is compared only when both have it, e.g. a gray image (raw) and an RGB one give 3 values.
// Other numbers of channels (e.g. 5 bands and 3) can't be compared: null. A missing value (null) stays null.
const color_channels = n => n === 1 || n === 2 ? [0, 0, 0] : n === 3 || n === 4 ? [0, 1, 2] : null;
export const subtractValues = (first, second) => {
  if (!first || !second || first.length === 0 || second.length === 0) return null;
  const sub = (x, y) => x === null || x === undefined || y === null || y === undefined ? null : x - y;
  if (first.length === second.length) return first.map((v, c) => sub(v, second[c]));
  const colors_first = color_channels(first.length);
  const colors_second = color_channels(second.length);
  if (!colors_first || !colors_second) return null;
  const delta = [0, 1, 2].map(c => sub(first[colors_first[c]], second[colors_second[c]]));
  const has_alpha = n => n === 2 || n === 4;
  if (has_alpha(first.length) && has_alpha(second.length)) delta.push(sub(first[first.length - 1], second[second.length - 1]));
  return delta;
};

// Whether every change of the image's own values changes what the screen shows: images of 8 bits or less, from the
// values' type (a typed array), else from their mode (e.g. "L", "RGB"). 16-bit, float and raw images are shown in 8
// bits: their small changes don't show. null when we don't know.
const EIGHT_BIT_MODES = ['1', 'L', 'LA', 'La', 'P', 'PA', 'RGB', 'RGBA', 'RGBa', 'RGBX', 'CMYK', 'YCbCr', 'LAB', 'HSV'];
export const displayKeepsChanges = ({ mode, data } = {}) => {
  if (data instanceof Uint8Array || data instanceof Uint8ClampedArray || data instanceof Int8Array) return true;
  if (ArrayBuffer.isView(data) && !(data instanceof DataView)) return false;
  if (mode) return EIGHT_BIT_MODES.includes(mode);
  return null;
};
