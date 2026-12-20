// What the point cloud parsers (pcd.js, ply.js, las.js) share: one shape for every format, typed arrays only.
//
// A cloud is
//   { count,        // the points kept
//     total,        // the points in the file
//     step,         // 1, or N when only every Nth point was kept (MAX_POINTS)
//     invalid,      // points read but skipped: a coordinate isn't a finite number (NaN in organized clouds)
//     origin,       // [x, y, z] added to positions: big coordinates (UTM, LAS) keep their precision in 32 bits
//     positions,    // Float32Array, x y z
//     rgb,          // Uint8Array, r g b, when the file has colors
//     intensity,    // Float32Array, when the file has intensities
//     label,        // Float32Array, when the file has labels (classes, instances)
//     normals,      // Float32Array, x y z, when the file has normals
//     fields,       // the fields the file has, by their names in the file
//     format }      // e.g. "PCD binary_compressed"

// Above this many points, clouds are read with only every Nth point, N the smallest that keeps them under it
export const MAX_POINTS = 5_000_000;

// Coordinates farther than this from 0 are read relative to an origin (rounded first point), else float32 loses them
const FAR = 10_000;

const name_of = name => name.toLowerCase().replace(/^scalar_/, '');
// The fields we read, by their usual names in PCL, Open3D, CloudCompare, PDAL, ROS
const ALIASES = {
  intensity: ['intensity', 'intensities', 'reflectance', 'reflectivity', 'i'],
  label: ['label', 'labels', 'class', 'classification', 'semantic', 'semantic_label', 'category', 'instance', 'object'],
};
// The index of the first field named like this, in `names`
export const find_field = (names, kind) => {
  const lower = names.map(name_of);
  for (const alias of ALIASES[kind] ?? [kind]) {
    const index = lower.indexOf(alias);
    if (index >= 0) return index;
  }
  return -1;
};

// Reads one value of a binary field at a byte offset: little endian unless told
const GETTERS = {
  F4: 'getFloat32', F8: 'getFloat64',
  I1: 'getInt8', I2: 'getInt16', I4: 'getInt32', I8: 'getBigInt64',
  U1: 'getUint8', U2: 'getUint16', U4: 'getUint32', U8: 'getBigUint64',
};
// An accessor i => value of the field at `offset + i * stride` in the DataView
export const binary_reader = (view, type, size, offset, stride, little_endian = true) => {
  const getter = GETTERS[`${type}${size}`];
  if (!getter) throw new Error(`Unsupported field type ${type}${size}`);
  // one closure per type, so that V8 can inline them in the loops
  switch (getter) {
    case 'getFloat32': return i => view.getFloat32(offset + i * stride, little_endian);
    case 'getFloat64': return i => view.getFloat64(offset + i * stride, little_endian);
    case 'getUint8': return i => view.getUint8(offset + i * stride);
    case 'getInt8': return i => view.getInt8(offset + i * stride);
    case 'getUint16': return i => view.getUint16(offset + i * stride, little_endian);
    case 'getInt16': return i => view.getInt16(offset + i * stride, little_endian);
    case 'getUint32': return i => view.getUint32(offset + i * stride, little_endian);
    case 'getInt32': return i => view.getInt32(offset + i * stride, little_endian);
    default: return i => Number(view[getter](offset + i * stride, little_endian));
  }
};

// The bits of a float32, as an integer: PCL packs colors as 0x00RRGGBB in float fields
const f32 = new Float32Array(1);
const u32 = new Uint32Array(f32.buffer);
export const float_bits = value => { f32[0] = value; return u32[0]; };

// The step that keeps at most `max` of `total` points
export const step_for = (total, max = MAX_POINTS) => (max && total > max ? Math.ceil(total / max) : 1);

// Builds a cloud from accessors i => value, for i in 0, step, 2 * step... < rows:
//   x, y, z: required
//   packed: the colors as 0xRRGGBB (PCD's rgb), or r, g, b (with `rgb_scale` to bring them to 0-255)
//   intensity, label; nx, ny, nz
// `total` is the number of points in the file, when the accessors only see some (see ascii_columns)
export const build_cloud = ({ rows, step = 1, total = rows, reported_step = step, fields, format, x, y, z, packed, r, g, b, rgb_scale = 1, intensity, label, nx, ny, nz }) => {
  const capacity = Math.ceil(rows / step);
  const positions = new Float32Array(capacity * 3);
  const rgb = packed || r ? new Uint8Array(capacity * 3) : undefined;
  const intensities = intensity ? new Float32Array(capacity) : undefined;
  const labels = label ? new Float32Array(capacity) : undefined;
  const normals = nx ? new Float32Array(capacity * 3) : undefined;
  let origin;
  let n = 0;
  let invalid = 0;
  for (let i = 0; i < rows; i += step) {
    const px = x(i), py = y(i), pz = z(i);
    // NaN, or infinite: organized clouds mark missing points this way
    if (!(px - px === 0 && py - py === 0 && pz - pz === 0)) { invalid++; continue; }
    if (!origin) origin = [px, py, pz].map(v => (Math.abs(v) >= FAR ? Math.round(v) : 0));
    positions[3 * n] = px - origin[0];
    positions[3 * n + 1] = py - origin[1];
    positions[3 * n + 2] = pz - origin[2];
    if (packed) {
      const c = packed(i);
      rgb[3 * n] = (c >> 16) & 255;
      rgb[3 * n + 1] = (c >> 8) & 255;
      rgb[3 * n + 2] = c & 255;
    } else if (r) {
      rgb[3 * n] = r(i) * rgb_scale;
      rgb[3 * n + 1] = g(i) * rgb_scale;
      rgb[3 * n + 2] = b(i) * rgb_scale;
    }
    if (intensity) intensities[n] = intensity(i);
    if (label) labels[n] = label(i);
    if (nx) {
      normals[3 * n] = nx(i);
      normals[3 * n + 1] = ny(i);
      normals[3 * n + 2] = nz(i);
    }
    n++;
  }
  // don't keep the memory of skipped points
  const fit = (array, k) => (!array ? undefined : n === capacity ? array : array.slice(0, k * n));
  return {
    count: n,
    total,
    step: reported_step,
    invalid,
    origin: origin ?? [0, 0, 0],
    positions: fit(positions, 3),
    rgb: fit(rgb, 3),
    intensity: fit(intensities, 1),
    label: fit(labels, 1),
    normals: fit(normals, 3),
    fields,
    format,
  };
};

// The accessors of the fields a file has, by their names: x y z, colors, intensity, label, normals.
// `field(name or index)` returns an accessor, `type_of(index)` the field's type ('F' for floats)
export const accessors = (names, field, { is_float, max_of }) => {
  const index = name => names.findIndex(n => name_of(n) === name);
  const [x, y, z] = ['x', 'y', 'z'].map(index);
  if (x < 0 || y < 0 || z < 0)
    throw new Error(`No x, y and z fields: ${names.join(' ')}`);
  const result = { x: field(x), y: field(y), z: field(z) };
  const packed = ['rgb', 'rgba'].map(index).find(i => i >= 0);
  if (packed !== undefined) {
    const read = field(packed);
    result.packed = is_float(packed) ? i => float_bits(read(i)) : read;
  } else {
    const channels = [['red', 'green', 'blue'], ['r', 'g', 'b'], ['diffuse_red', 'diffuse_green', 'diffuse_blue']]
      .map(names => names.map(index)).find(found => found.every(i => i >= 0));
    if (channels) {
      [result.r, result.g, result.b] = channels.map(field);
      // 8 bits, 16 bits, or floats from 0 to 1
      const max = max_of(channels[0]);
      result.rgb_scale = max <= 1 ? 255 : max > 255 ? 255 / 65535 : 1;
    }
  }
  const intensity = find_field(names, 'intensity');
  if (intensity >= 0) result.intensity = field(intensity);
  const label = find_field(names, 'label');
  if (label >= 0) result.label = field(label);
  const normal = [['normal_x', 'normal_y', 'normal_z'], ['nx', 'ny', 'nz']].map(names => names.map(index)).find(found => found.every(i => i >= 0));
  if (normal) [result.nx, result.ny, result.nz] = normal.map(field);
  return result;
};

// Text tables, e.g. the points of ascii PCD and PLY files: numbers separated by spaces, one row per line.
// Reads the columns asked for, of every `step`th row among the first `rows`. Returns Float64Arrays, and how many
// rows there were. Faster than split() + parseFloat(), and without their garbage: files have millions of lines.
const pow10 = Array.from({ length: 23 }, (_, k) => 10 ** k);
export const ascii_columns = (bytes, start, wanted, { rows = Infinity, step = 1 } = {}) => {
  const want = new Int32Array(Math.max(-1, ...wanted) + 1).fill(-1);
  wanted.forEach((column, k) => { want[column] = k; });
  // how many rows we'll keep, at most: a guess from the lines if we don't know
  let capacity = rows;
  if (!Number.isFinite(capacity)) {
    capacity = 0;
    for (let i = start; i < bytes.length; i++) if (bytes[i] === 10) capacity++;
    capacity++;
  }
  capacity = Math.ceil(capacity / step);
  const columns = wanted.map(() => new Float64Array(capacity));
  let row = 0;       // rows read
  let kept = 0;      // rows kept
  let column = 0;
  let keep = true;
  let i = start;
  const n = bytes.length;
  while (i < n && row < rows) {
    const c = bytes[i];
    if (c === 10 || c === 13) {
      // the end of a row, if it had values
      if (column > 0) {
        if (keep) kept++;
        row++;
        keep = row % step === 0;
        column = 0;
      }
      i++;
      continue;
    }
    if (c === 32 || c === 9 || c === 44) { i++; continue; }
    // a value
    const token_start = i;
    while (i < n && bytes[i] !== 32 && bytes[i] !== 9 && bytes[i] !== 10 && bytes[i] !== 13 && bytes[i] !== 44) i++;
    const k = column < want.length ? want[column] : -1;
    if (keep && k >= 0 && kept < capacity) columns[k][kept] = parse_number(bytes, token_start, i);
    column++;
  }
  if (column > 0 && row < rows) { if (keep) kept++; row++; }
  return { columns: columns.map(values => values.subarray(0, kept)), rows: row, kept };
};

const parse_number = (bytes, start, end) => {
  let i = start;
  let sign = 1;
  if (bytes[i] === 45) { sign = -1; i++; } else if (bytes[i] === 43) i++;
  let mantissa = 0;
  let digits = 0;
  let decimals = 0;
  let seen_dot = false;
  for (; i < end; i++) {
    const c = bytes[i];
    if (c >= 48 && c <= 57) {
      // more than 15 significant digits: rare, parseFloat rounds them right
      if (digits >= 15) return slow_number(bytes, start, end);
      mantissa = mantissa * 10 + (c - 48);
      digits += mantissa > 0 ? 1 : 0;
      if (seen_dot) decimals++;
    } else if (c === 46 && !seen_dot) {
      seen_dot = true;
    } else break;
  }
  let exponent = 0;
  if (i < end && (bytes[i] === 101 || bytes[i] === 69)) {
    i++;
    let exponent_sign = 1;
    if (bytes[i] === 45) { exponent_sign = -1; i++; } else if (bytes[i] === 43) i++;
    const exponent_start = i;
    for (; i < end && bytes[i] >= 48 && bytes[i] <= 57; i++) exponent = exponent * 10 + (bytes[i] - 48);
    if (i === exponent_start) return slow_number(bytes, start, end);
    exponent *= exponent_sign;
  }
  // nan, inf, 0x...: what we don't expect
  if (i !== end || (digits === 0 && mantissa === 0 && !has_zero(bytes, start, end))) return slow_number(bytes, start, end);
  const power = exponent - decimals;
  if (power === 0) return sign * mantissa;
  if (power < 0 && power >= -22) return sign * mantissa / pow10[-power];
  if (power > 0 && power <= 22) return sign * mantissa * pow10[power];
  return sign * mantissa * 10 ** power;
};
const has_zero = (bytes, start, end) => {
  for (let i = start; i < end; i++) if (bytes[i] === 48) return true;
  return false;
};
const slow_number = (bytes, start, end) => {
  const text = String.fromCharCode(...bytes.subarray(start, end)).toLowerCase();
  if (text.includes('nan')) return NaN;
  if (text.includes('inf')) return text.startsWith('-') ? -Infinity : Infinity;
  return parseFloat(text);
};

// Reads the header lines of PCD and PLY files: ascii lines up to and including the one `is_last` accepts.
// Returns the lines (trimmed, without empty ones) and where the data starts
export const header_lines = (bytes, is_last, limit = 64 * 1024) => {
  const lines = [];
  let line_start = 0;
  const end = Math.min(bytes.length, limit);
  for (let i = 0; i < end; i++) {
    if (bytes[i] !== 10) continue;
    const line = String.fromCharCode(...bytes.subarray(line_start, i)).trim();
    line_start = i + 1;
    if (!line) continue;
    lines.push(line);
    if (is_last(line)) return { lines, data_start: i + 1 };
  }
  return { lines, data_start: -1 };
};

export const as_bytes = data => {
  if (data instanceof Uint8Array) return data;
  if (data instanceof ArrayBuffer) return new Uint8Array(data);
  if (ArrayBuffer.isView(data)) return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  return new TextEncoder().encode(data);
};
