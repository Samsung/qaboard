// NumPy's files: an array (.npy, versions 1 to 3 of the format), or several (.npz, a zip of them).
// https://numpy.org/doc/stable/reference/generated/numpy.lib.format.html
//
// Arrays are drawn like matplotlib's imshow: the first row at the top. The last two dimensions are the rows and the
// columns, people step along the others. Small last dimensions of 3D arrays (h, w, 3) are channels: they step along them.
import { inflate } from './inflate';
import { BYTES, complex_parts, typed_values } from './values';

const MAGIC = [0x93, 0x4e, 0x55, 0x4d, 0x50, 0x59];
export const is_npy = bytes => MAGIC.every((byte, i) => bytes[i] === byte);
export const is_zip = bytes => bytes[0] === 0x50 && bytes[1] === 0x4b && (bytes[2] === 3 || bytes[2] === 5);

const TYPES = {
  b1: 'bool', i1: 'int8', u1: 'uint8', i2: 'int16', u2: 'uint16', i4: 'int32', u4: 'uint32', i8: 'int64', u8: 'uint64',
  f2: 'float16', f4: 'float32', f8: 'float64', c8: 'complex64', c16: 'complex128',
};
const REFUSED = {
  O: 'Python objects (pickle), which only Python can read: save numbers, e.g. array.astype("float32")',
  U: 'text', S: 'text', a: 'text', V: 'records', M: 'dates', m: 'durations',
};

// The header: a Python dictionary, { 'descr': '<f4', 'fortran_order': False, 'shape': (3, 4), }
const parse_header = bytes => {
  if (!is_npy(bytes)) throw new Error("This isn't a NumPy file (.npy)");
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const major = bytes[6];
  if (major < 1 || major > 3) throw new Error(`Version ${major} of NumPy's format isn't supported`);
  const start = major === 1 ? 10 : 12;
  if (bytes.length < start) throw new Error('The file is cut: it ends in its header');
  const end = start + (major === 1 ? view.getUint16(8, true) : view.getUint32(8, true));
  if (bytes.length < end) throw new Error('The file is cut: it ends in its header');
  const header = new TextDecoder(major === 3 ? 'utf-8' : 'latin1').decode(bytes.subarray(start, end));
  if (/'descr'\s*:\s*\[/.test(header)) throw new Error("This array has named fields (a structured dtype): save each one as an array of its own, e.g. np.savez(path, **{name: array[name] for name in array.dtype.names})");
  const descr = /'descr'\s*:\s*'([^']*)'/.exec(header)?.[1];
  const shape = /'shape'\s*:\s*\(([^)]*)\)/.exec(header)?.[1];
  const fortran = /'fortran_order'\s*:\s*(True|False)/.exec(header)?.[1];
  if (descr === undefined || shape === undefined || fortran === undefined) throw new Error("The file's header can't be read");
  const [, order, code] = /^([<>|=]?)(.*)$/.exec(descr);
  const type = TYPES[code];
  if (!type) throw new Error(REFUSED[code[0]] ? `This array has ${REFUSED[code[0]]}` : `Values of type ${descr} aren't supported`);
  return {
    type,
    little_endian: order !== '>',
    fortran: fortran === 'True',
    shape: shape.split(',').map(n => n.trim()).filter(Boolean).map(Number),
    offset: end,
  };
};

const MAX_CHANNELS = 4;
const shape_text = shape => `(${shape.join(', ')}${shape.length === 1 ? ',' : ''})`;

// The variables of one array: itself, or for complex numbers its magnitude, real and imaginary parts
const array_variables = (bytes, name) => {
  const { type, little_endian, fortran, shape, offset } = parse_header(bytes);
  if (shape.length < 2) throw new Error(`This array has ${shape.length === 1 ? '1 dimension' : 'a single value'}, ${shape_text(shape)}: the viewer shows arrays of 2 dimensions or more`);
  const count = shape.reduce((total, n) => total * n, 1);
  if (!count) throw new Error(`This array is empty: its shape is ${shape_text(shape)}`);
  const size = count * BYTES[type];
  if (offset + size > bytes.length) throw new Error(`The file is cut: ${count.toLocaleString('en')} values need ${size.toLocaleString('en')} bytes, it has ${(bytes.length - offset).toLocaleString('en')}`);
  // e.g. (h, w, 3)
  const last = shape.length - 1;
  const has_channels = shape.length === 3 && shape[2] <= MAX_CHANNELS && shape[0] > MAX_CHANNELS && shape[1] > MAX_CHANNELS;
  const [rows, columns] = has_channels ? [0, 1] : [last - 1, last];
  const stepped = shape.map((_, axis) => axis).filter(axis => axis !== rows && axis !== columns);
  const strides = Array.from({ length: shape.length }, () => 1);
  if (fortran) for (let axis = 1; axis < shape.length; axis++) strides[axis] = strides[axis - 1] * shape[axis - 1];
  else for (let axis = last - 1; axis >= 0; axis--) strides[axis] = strides[axis + 1] * shape[axis + 1];
  const layout = at => ({
    count,
    width: shape[columns],
    height: shape[rows],
    start: stepped.reduce((total, axis, i) => total + (at[i] ?? 0) * strides[axis], 0),
    dx: strides[columns],
    dy: strides[rows],
  });
  const variable = (part, label) => ({
    name: part ? `${name ? `${name} ` : ''}${label}` : name,
    datatype: type,
    width: shape[columns],
    height: shape[rows],
    steps: stepped.map(axis => ({ name: has_channels ? 'channel' : `axis ${axis}`, size: shape[axis] })),
    read: at => ({ data: typed_values(bytes, offset, { type, little_endian, part }, layout(at)) }),
  });
  return type.startsWith('complex') ? complex_parts.map(({ part, label }) => variable(part, label)) : [variable()];
};

// The files of a zip, from its central directory: [{ name, compressed, method, size }]
export const zip_entries = bytes => {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let end = bytes.length - 22;
  while (end >= 0 && end > bytes.length - 22 - 65536 && view.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0 || view.getUint32(end, true) !== 0x06054b50) throw new Error('The .npz file is cut, or not a zip');
  const count = view.getUint16(end + 10, true);
  let at = view.getUint32(end + 16, true);
  const entries = [];
  for (let i = 0; i < count; i++) {
    if (at + 46 > bytes.length || view.getUint32(at, true) !== 0x02014b50) throw new Error('Large .npz files (zip64) aren\'t supported: save the arrays as .npy');
    const [name_length, extra_length, comment_length] = [28, 30, 32].map(field => view.getUint16(at + field, true));
    const [compressed_size, size, header] = [20, 24, 42].map(field => view.getUint32(at + field, true));
    if ([compressed_size, size, header].includes(0xffffffff)) throw new Error('Large .npz files (zip64) aren\'t supported: save the arrays as .npy');
    const data = header + 30 + view.getUint16(header + 26, true) + view.getUint16(header + 28, true);
    entries.push({
      name: new TextDecoder().decode(bytes.subarray(at + 46, at + 46 + name_length)),
      method: view.getUint16(at + 10, true),
      size,
      compressed: bytes.subarray(data, data + compressed_size),
    });
    at += 46 + name_length + extra_length + comment_length;
  }
  return entries;
};
const unzip = ({ name, method, compressed }) => {
  if (method === 0) return compressed;
  if (method === 8) return inflate(compressed, 'deflate-raw');
  throw new Error(`${name} is compressed with a method the viewer doesn't read`);
};

export const open_npy = bytes => ({ format: 'NumPy', variables: array_variables(bytes, '') });

export const open_npz = async bytes => {
  const variables = [];
  const refused = [];
  for (const entry of zip_entries(bytes)) {
    if (!entry.name.endsWith('.npy')) continue;
    const name = entry.name.slice(0, -4);
    try {
      variables.push(...array_variables(await unzip(entry), name));
    } catch (error) {
      refused.push(`${name}: ${error.message}`);
    }
  }
  if (!variables.length) throw new Error(refused.length ? `No array to show. ${refused.join('. ')}` : 'This .npz file has no arrays');
  return { format: 'NumPy', variables, refused };
};
