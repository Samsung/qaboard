// The numbers of a file as floats, whatever their type, byte order and layout. Missing values are NaN.
//
// float32 keeps every value of the types it holds exactly (up to 16-bit integers, float16). The others are read as
// float64: exact but for integers of 64 bits beyond 2^53.

export const BYTES = {
  bool: 1, int8: 1, uint8: 1, int16: 2, uint16: 2, int32: 4, uint32: 4, int64: 8, uint64: 8,
  float16: 2, float32: 4, float64: 8, complex64: 8, complex128: 16,
};
const NATIVE = {
  int8: Int8Array, uint8: Uint8Array, int16: Int16Array, uint16: Uint16Array, int32: Int32Array, uint32: Uint32Array,
  float32: Float32Array, float64: Float64Array,
};
const IN_FLOAT32 = new Set(['bool', 'int8', 'uint8', 'int16', 'uint16', 'float16', 'float32']);
const host_little_endian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;

export const complex_parts = [
  { part: 'magnitude', label: 'magnitude' },
  { part: 'real', label: 'real part' },
  { part: 'imaginary', label: 'imaginary part' },
];

const float16 = bits => {
  const sign = bits & 0x8000 ? -1 : 1;
  const exponent = (bits >> 10) & 0x1f;
  const fraction = bits & 0x3ff;
  if (exponent === 0) return sign * fraction * 2 ** -24;
  if (exponent === 31) return fraction ? NaN : sign * Infinity;
  return sign * (1 + fraction / 1024) * 2 ** (exponent - 15);
};

// A function that reads the value at a byte offset
export const getter = (view, type, little_endian, part) => {
  switch (type) {
    case 'bool': return at => (view.getUint8(at) ? 1 : 0);
    case 'int8': return at => view.getInt8(at);
    case 'uint8': return at => view.getUint8(at);
    case 'int16': return at => view.getInt16(at, little_endian);
    case 'uint16': return at => view.getUint16(at, little_endian);
    case 'int32': return at => view.getInt32(at, little_endian);
    case 'uint32': return at => view.getUint32(at, little_endian);
    case 'int64': return at => Number(view.getBigInt64(at, little_endian));
    case 'uint64': return at => Number(view.getBigUint64(at, little_endian));
    case 'float16': return at => float16(view.getUint16(at, little_endian));
    case 'float32': return at => view.getFloat32(at, little_endian);
    case 'float64': return at => view.getFloat64(at, little_endian);
    default: {
      const half = type === 'complex64' ? 4 : 8;
      const read = getter(view, half === 4 ? 'float32' : 'float64', little_endian);
      if (part === 'real') return read;
      if (part === 'imaginary') return at => read(at + half);
      return at => Math.hypot(read(at), read(at + half));
    }
  }
};

// The plane of an array: `width` x `height` values, the first one at index `start`, the next ones of its row every
// `dx`, the next rows every `dy` (they can be negative). bytes: a Uint8Array with the array at `offset`, `count` values.
// missing(raw): whether the value written in the file means there is none. scale, add: value = raw * scale + add.
// float32 or float64: a view of the file when it has them as they are, without a copy.
export const typed_values = (bytes, offset, { type, little_endian = true, part, missing, scale = 1, add = 0 }, { count, width, height, start, dx, dy }) => {
  const size = BYTES[type];
  const as_is = scale === 1 && add === 0;
  const Output = IN_FLOAT32.has(type) && as_is ? Float32Array : type === 'complex64' ? Float32Array : Float64Array;
  const native = NATIVE[type] && (size === 1 || little_endian === host_little_endian) && (bytes.byteOffset + offset) % size === 0
    ? new NATIVE[type](bytes.buffer, bytes.byteOffset + offset, count) : null;
  if (native instanceof Output && as_is && !missing && dx === 1 && dy === width) return native.subarray(start, start + width * height);
  const read = native ? null : getter(new DataView(bytes.buffer, bytes.byteOffset + offset, count * size), type, little_endian, part);
  return plane_of(native ?? { at: i => read(i * size) }, { Output, missing, scale, add }, { width, height, start, dx, dy });
};

// The same from an array of numbers, or any { at(i) }
export const plane_of = (source, { Output = Float64Array, missing, scale = 1, add = 0 }, { width, height, start = 0, dx = 1, dy = width }) => {
  const output = new Output(width * height);
  const get = ArrayBuffer.isView(source) ? null : i => Number(source.at(i));
  const as_is = scale === 1 && add === 0;
  let o = 0;
  for (let j = 0; j < height; j++) {
    let i = start + j * dy;
    for (let k = 0; k < width; k++, i += dx, o++) {
      const raw = get ? get(i) : Number(source[i]);
      output[o] = missing?.(raw) ? NaN : as_is ? raw : raw * scale + add;
    }
  }
  return output;
};
