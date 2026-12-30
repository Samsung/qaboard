// How bytes are read as numbers, and numbers as an image: a layout, written like `uint16 640x480 +32`. People type it,
// links and qaboard.yaml keep it, and `qa mcp` takes it: qaboard/binary.py reads the same texts (tests/fixtures/binary/).
//
//   <type>[be] [<width>x<height>[x<channels>]] [+<bytes to skip>] [stride=<bytes per row>] [<colors>] [planar] [transpose] [flip]
//
// Types: uint8... float64, and C's names (u16, float, double); raw10 and raw12: MIPI's packed pixels.
// Colors: rgb, bgr, rgba, bgra; rggb, bggr, grbg, gbrg: a sensor's mosaic; nv12, nv21, i420, yuyv, uyvy.

export const DTYPES = {
  uint8: { size: 1, min: 0, max: 255 },
  int8: { size: 1, signed: true, min: -128, max: 127 },
  uint16: { size: 2, min: 0, max: 65535 },
  int16: { size: 2, signed: true, min: -32768, max: 32767 },
  uint32: { size: 4, min: 0, max: 2 ** 32 - 1 },
  int32: { size: 4, signed: true, min: -(2 ** 31), max: 2 ** 31 - 1 },
  uint64: { size: 8, min: 0, max: 2 ** 64 },
  int64: { size: 8, signed: true, min: -(2 ** 63), max: 2 ** 63 },
  float16: { size: 2, float: true },
  bfloat16: { size: 2, float: true },
  float32: { size: 4, float: true },
  float64: { size: 8, float: true },
  // [pixels, bytes] of a group
  raw10: { size: 1.25, packed: [4, 5], min: 0, max: 1023 },
  raw12: { size: 1.5, packed: [2, 3], min: 0, max: 4095 },
};
const ALIASES = {
  u8: 'uint8', byte: 'uint8', uchar: 'uint8', i8: 'int8', s8: 'int8', char: 'int8',
  u16: 'uint16', ushort: 'uint16', i16: 'int16', s16: 'int16', short: 'int16',
  u32: 'uint32', uint: 'uint32', i32: 'int32', s32: 'int32', int: 'int32',
  u64: 'uint64', i64: 'int64', s64: 'int64',
  f16: 'float16', half: 'float16', bf16: 'bfloat16', f32: 'float32', float: 'float32', f64: 'float64', double: 'float64',
  mipi10: 'raw10', mipi12: 'raw12',
};
export const COLORS = {
  rgb: { channels: 3 }, bgr: { channels: 3 }, rgba: { channels: 4 }, bgra: { channels: 4 },
  rggb: { cfa: true }, bggr: { cfa: true }, grbg: { cfa: true }, gbrg: { cfa: true },
  nv12: { yuv: 1.5 }, nv21: { yuv: 1.5 }, i420: { yuv: 1.5 }, yuyv: { yuv: 2 }, uyvy: { yuv: 2 },
};

export class LayoutError extends Error { name = 'LayoutError'; }

const number_of = text => Number(text);
const NUMBER = '(0x[0-9a-f]+|\\d+)';
const SIZE = /^(\d+)[x×](\d+)(?:[x×](\d+))?$/;
const OFFSET = new RegExp(`^(?:\\+|offset=|skip=)${NUMBER}$`);
const STRIDE = new RegExp(`^stride=${NUMBER}$`);

const dtype_of = word => {
  // double ends with "le"
  if (DTYPES[word] || ALIASES[word]) return { dtype: ALIASES[word] ?? word, big: false };
  const [, name, order] = /^(.*?)[-_]?(le|be)?$/.exec(word);
  const dtype = DTYPES[name] ? name : ALIASES[name];
  return dtype ? { dtype, big: order === 'be' } : null;
};

/** A layout from its text. Throws a LayoutError that says which word isn't one */
export const parse_layout = text => {
  const words = String(text ?? '').trim().toLowerCase().split(/[\s,]+/).filter(Boolean);
  const layout = { dtype: null, big: false, offset: 0, width: null, height: null, channels: 1, stride: null, colors: null, planar: false, transpose: false, flip: false };
  let channels = null;
  for (const word of words) {
    const type = dtype_of(word);
    let match;
    if (type) Object.assign(layout, { dtype: type.dtype, big: type.big || layout.big });
    else if (word === 'be' || word === 'big') layout.big = true;
    else if (word === 'le' || word === 'little') layout.big = false;
    else if ((match = SIZE.exec(word))) {
      layout.width = number_of(match[1]);
      layout.height = number_of(match[2]);
      if (match[3]) channels = number_of(match[3]);
    } else if ((match = OFFSET.exec(word))) layout.offset = number_of(match[1]);
    else if ((match = STRIDE.exec(word))) layout.stride = number_of(match[1]);
    else if (COLORS[word]) layout.colors = word;
    else if (word === 'planar' || word === 'transpose' || word === 'flip') layout[word] = true;
    else throw new LayoutError(`“${word}” isn't a type, a size like 640x480, a number of bytes to skip like +32, or a color order`);
  }
  if (!layout.dtype) throw new LayoutError('Which type are the numbers? For example uint16 or float32');
  if (layout.width === 0 || layout.height === 0 || channels === 0) throw new LayoutError('The image is empty');
  const colors = COLORS[layout.colors];
  if (colors?.channels && channels && channels !== colors.channels) throw new LayoutError(`${layout.colors} has ${colors.channels} channels, not ${channels}`);
  if ((colors?.cfa || colors?.yuv) && channels > 1) throw new LayoutError(`${layout.colors} has one value per pixel, not ${channels}`);
  layout.channels = colors?.channels ?? channels ?? 1;
  if (layout.channels > 64) throw new LayoutError('At most 64 channels');
  if (colors?.yuv && layout.dtype !== 'uint8') throw new LayoutError(`${layout.colors} is read as uint8`);
  if (DTYPES[layout.dtype].packed && (layout.channels > 1 || layout.planar)) throw new LayoutError(`${layout.dtype} has one value per pixel`);
  if (layout.channels === 1) layout.planar = false;
  if (DTYPES[layout.dtype].size === 1 || DTYPES[layout.dtype].packed) layout.big = false;
  if (layout.stride !== null && layout.width && layout.stride < natural_stride(layout)) throw new LayoutError(`A row has ${natural_stride(layout)} bytes: the stride can't be less`);
  return layout;
};

/** The text of a layout, always the same for the same layout */
/** The reference's layout, when it has the same numbers in the other byte order */
export const other_order = (layout, swapped) => (swapped && layout && DTYPES[layout.dtype].size > 1 ? { ...layout, big: !layout.big } : layout);

export const format_layout = ({ dtype, big, offset, width, height, channels, stride, colors, planar, transpose, flip }) => [
  `${dtype}${big ? 'be' : ''}`,
  width && height && `${width}x${height}${channels > 1 && !COLORS[colors]?.channels ? `x${channels}` : ''}`,
  offset > 0 && `+${offset}`,
  stride && `stride=${stride}`,
  colors, planar && 'planar', transpose && 'transpose', flip && 'flip',
].filter(Boolean).join(' ');

export const as_layout = text => {
  try {
    return parse_layout(text);
  } catch {
    return null;
  }
};

// ---- bytes of rows and frames
const packed_bytes = (count, [pixels, bytes]) => Math.ceil(count / pixels) * bytes;
export const natural_stride = ({ dtype, width, channels, colors, planar }) => {
  const { size, packed } = DTYPES[dtype];
  if (packed) return packed_bytes(width, packed);
  if (COLORS[colors]?.yuv === 2) return 4 * Math.ceil(width / 2);
  return width * size * (planar ? 1 : channels);
};
export const row_bytes = layout => layout.stride ?? natural_stride(layout);
export const frame_bytes = layout => {
  const rows = row_bytes(layout) * layout.height;
  if (COLORS[layout.colors]?.yuv === 1.5) return rows + 2 * Math.ceil(row_bytes(layout) / 2) * Math.ceil(layout.height / 2);
  return rows * (layout.planar ? layout.channels : 1);
};
/** How many whole images the file has after its header. 0: not even one, its end is missing */
export const count_frames = (layout, size) => Math.floor(Math.max(0, size - layout.offset) / frame_bytes(layout));

// ---- numbers
const f16_table = new Float32Array(65536);
let f16_ready = false;
const f16_values = () => {
  if (f16_ready) return f16_table;
  for (let bits = 0; bits < 65536; bits++) {
    const exponent = (bits >> 10) & 31, fraction = bits & 1023;
    const magnitude = exponent === 0 ? fraction * 2 ** -24 : exponent === 31 ? (fraction ? NaN : Infinity) : (1 + fraction / 1024) * 2 ** (exponent - 15);
    f16_table[bits] = bits & 0x8000 ? -magnitude : magnitude;
  }
  f16_ready = true;
  return f16_table;
};

const swap = (bytes, size) => {
  for (let i = 0; i + size <= bytes.length; i += size)
    for (let a = i, b = i + size - 1; a < b; a++, b--) {
      const t = bytes[a];
      bytes[a] = bytes[b];
      bytes[b] = t;
    }
};

const NATIVE = { uint8: Uint8Array, int8: Int8Array, uint16: Uint16Array, int16: Int16Array, uint32: Uint32Array, int32: Int32Array, float32: Float32Array, float64: Float64Array };

/** The numbers in bytes, as an array of JavaScript numbers (64-bit integers lose what doubles don't have) */
export const read_numbers = (bytes, dtype, big = false) => {
  const { size, packed } = DTYPES[dtype];
  if (packed) return unpack(bytes, dtype, Math.floor(bytes.length / packed[1]) * packed[0]);
  const count = Math.floor(bytes.length / size);
  // aligned, and ours to swap. Bytes are read where they are
  const copy = size === 1 ? bytes : bytes.slice(0, count * size);
  if (big && size > 1) swap(copy, size);
  if (NATIVE[dtype]) return new NATIVE[dtype](copy.buffer, copy.byteOffset, count);
  if (dtype === 'float16') {
    const table = f16_values();
    return Float32Array.from(new Uint16Array(copy.buffer, copy.byteOffset, count), bits => table[bits]);
  }
  if (dtype === 'bfloat16') {
    const words = new Uint32Array(count);
    const halves = new Uint16Array(copy.buffer, copy.byteOffset, count);
    for (let i = 0; i < count; i++) words[i] = halves[i] << 16;
    return new Float32Array(words.buffer);
  }
  const words = new Uint32Array(copy.buffer, copy.byteOffset, 2 * count);
  const values = new Float64Array(count);
  const signed = dtype === 'int64';
  for (let i = 0; i < count; i++) values[i] = (signed ? words[2 * i + 1] | 0 : words[2 * i + 1]) * 2 ** 32 + words[2 * i];
  return values;
};

// MIPI CSI-2's packing: the high bits of each pixel of the group, then a byte with their low bits
const unpack = (bytes, dtype, count) => {
  const values = new Uint16Array(count);
  const ten = dtype === 'raw10';
  for (let i = 0; i < count; i++) {
    const group = ten ? 5 * (i >> 2) : 3 * (i >> 1);
    const at = ten ? i & 3 : i & 1;
    const low = bytes[group + (ten ? 4 : 2)];
    values[i] = ten ? (bytes[group + at] << 2) | ((low >> (2 * at)) & 3) : (bytes[group + at] << 4) | ((low >> (4 * at)) & 15);
  }
  return values;
};

/** One number, for the data inspector: 64-bit integers are exact. null past the end */
export const read_one = (bytes, at, dtype, big = false) => {
  const { size } = DTYPES[dtype];
  if (at < 0 || at + size > bytes.length) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset + at, size);
  switch (dtype) {
    case 'uint8': return view.getUint8(0);
    case 'int8': return view.getInt8(0);
    case 'uint16': return view.getUint16(0, !big);
    case 'int16': return view.getInt16(0, !big);
    case 'uint32': return view.getUint32(0, !big);
    case 'int32': return view.getInt32(0, !big);
    case 'uint64': return view.getBigUint64(0, !big);
    case 'int64': return view.getBigInt64(0, !big);
    case 'float32': return view.getFloat32(0, !big);
    case 'float64': return view.getFloat64(0, !big);
    case 'float16': return f16_values()[view.getUint16(0, !big)];
    default: return read_numbers(bytes.slice(at, at + size), dtype, big)[0];
  }
};

/** Where in the file a pixel's value is, null for the packed and subsampled ones we don't point at */
export const pixel_offset = (layout, x, y, { frame = 0, channel = 0 } = {}) => {
  const [column, row] = layout.transpose ? [y, x] : [x, y];
  const line = layout.flip ? layout.height - 1 - row : row;
  const { size, packed } = DTYPES[layout.dtype];
  const start = layout.offset + frame * frame_bytes(layout);
  const stride = row_bytes(layout);
  if (packed) return start + line * stride + Math.floor(column / packed[0]) * packed[1];
  if (COLORS[layout.colors]?.yuv === 2) return start + line * stride + 2 * column;
  if (layout.planar) return start + (channel * layout.height + line) * stride + column * size;
  return start + line * stride + (column * layout.channels + channel) * size;
};

/**
 * An image from its bytes: { width, height, channels, data }, its values row by row, the channels of a pixel together.
 * YUV images have 3 channels, y u v, each pixel with the chroma of its block. Missing bytes are zeros.
 */
export const read_frame = (bytes, layout) => {
  const { dtype, big, width, height, planar, colors } = layout;
  const { size, packed } = DTYPES[dtype];
  const stride = row_bytes(layout);
  const yuv = COLORS[colors]?.yuv;
  const channels = yuv ? 3 : layout.channels;
  const needed = frame_bytes(layout);
  if (bytes.length < needed) {
    const padded = new Uint8Array(needed);
    padded.set(bytes);
    bytes = padded;
  }
  let data;
  if (yuv) {
    data = new Uint8Array(width * height * 3);
    const chroma = stride * height;
    const half = Math.ceil(stride / 2);
    const quarter = half * Math.ceil(height / 2);
    for (let y = 0, o = 0; y < height; y++)
      for (let x = 0; x < width; x++, o += 3) {
        if (yuv === 2) {
          const group = y * stride + 4 * (x >> 1);
          const [luma, u, v] = colors === 'yuyv' ? [2 * (x & 1), 1, 3] : [2 * (x & 1) + 1, 0, 2];
          data[o] = bytes[group + luma];
          data[o + 1] = bytes[group + u];
          data[o + 2] = bytes[group + v];
        } else {
          data[o] = bytes[y * stride + x];
          if (colors === 'i420') {
            const at = chroma + (y >> 1) * half + (x >> 1);
            data[o + 1] = bytes[at];
            data[o + 2] = bytes[at + quarter];
          } else {
            const at = chroma + (y >> 1) * 2 * half + 2 * (x >> 1);
            data[o + 1] = bytes[at + (colors === 'nv12' ? 0 : 1)];
            data[o + 2] = bytes[at + (colors === 'nv12' ? 1 : 0)];
          }
        }
      }
  } else {
    const natural = natural_stride(layout);
    const row_values = width * (planar ? 1 : channels);
    const rows = height * (planar ? channels : 1);
    if (!packed && stride === natural) data = read_numbers(bytes.subarray(0, needed), dtype, big);
    else
      for (let y = 0; y < rows; y++) {
        const row = bytes.subarray(y * stride, y * stride + natural);
        const values = packed ? unpack(row, dtype, row_values) : read_numbers(row.subarray(0, row_values * size), dtype, big);
        data ??= new values.constructor(row_values * rows);
        data.set(values, y * row_values);
      }
    if (planar) {
      const mixed = new data.constructor(data.length);
      const plane = width * height;
      for (let c = 0; c < channels; c++) for (let i = 0; i < plane; i++) mixed[i * channels + c] = data[c * plane + i];
      data = mixed;
    }
  }
  if (!layout.transpose && !layout.flip) return { width, height, channels, data };
  const turned = new data.constructor(width * height * channels);
  const [w, h] = layout.transpose ? [height, width] : [width, height];
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const [column, row] = layout.transpose ? [y, x] : [x, y];
      const from = ((layout.flip ? height - 1 - row : row) * width + column) * channels;
      for (let c = 0; c < channels; c++) turned[(y * w + x) * channels + c] = data[from + c];
    }
  return { width: w, height: h, channels, data: turned };
};
