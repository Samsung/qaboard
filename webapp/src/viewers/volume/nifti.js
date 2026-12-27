// Reads NIfTI-1 and NIfTI-2 volumes (.nii, .nii.gz): https://nifti.nimh.nih.gov/nifti-1, as nibabel, SimpleITK and
// ITK-SNAP write them. Returns the first 3D volume of the file, with its voxels as they are stored:
//   { dims: [nx, ny, nz], spacing: [dx, dy, dz], unit, data, slope, inter, datatype, version, volumes, description }
// A voxel's value is data[x + nx * (y + ny * z)] * slope + inter. The header's orientation (qform, sform) isn't read:
// the viewer shows the voxels along the file's axes.

// What the viewer reads: 512 x 512 x 512 voxels. Beyond, pages run out of memory before people see anything.
export const MAX_VOXELS = 512 ** 3;

const DATATYPES = {
  2: { name: 'uint8', array: Uint8Array },
  4: { name: 'int16', array: Int16Array },
  8: { name: 'int32', array: Int32Array },
  16: { name: 'float32', array: Float32Array },
  64: { name: 'float64', array: Float64Array },
  256: { name: 'int8', array: Int8Array },
  512: { name: 'uint16', array: Uint16Array },
  768: { name: 'uint32', array: Uint32Array },
};
const NOT_READ = {
  1: 'binary (1 bit)', 32: 'complex64', 128: 'RGB', 1024: 'int64', 1280: 'uint64', 1536: 'float128', 1792: 'complex128',
  2048: 'complex256', 2304: 'RGBA',
};
// xyzt_units' 3 lowest bits. Files that don't say are in millimeters almost always
const UNITS = { 0: '', 1: 'm', 2: 'mm', 3: 'µm' };

// Errors whose message is for people: not a NIfTI file, a data type we don't read, a file too large
export class VolumeError extends Error {
  constructor(message) {
    super(message);
    this.name = 'VolumeError';
  }
}

export const as_bytes = data => (data instanceof Uint8Array ? data : new Uint8Array(data.buffer ?? data, data.byteOffset ?? 0, data.byteLength));
const is_gzip = bytes => bytes[0] === 0x1f && bytes[1] === 0x8b;

export const NOT_A_VOLUME = 'This is not a NIfTI file (.nii or .nii.gz, NIfTI-1 or NIfTI-2), nor an MRC map (.mrc or .map, gzipped or not)';

// 348 (NIfTI-1) or 540 (NIfTI-2), from the header's first 4 bytes, in the file's byte order
const header_size = bytes => {
  const view = new DataView(bytes.buffer, bytes.byteOffset, 4);
  for (const little_endian of [true, false]) {
    const size = view.getInt32(0, little_endian);
    if (size === 348 || size === 540) return { size, little_endian };
  }
  throw new VolumeError(NOT_A_VOLUME);
};

export const ascii = (bytes, from, length) => {
  let text = '';
  for (let i = from; i < from + length && bytes[i]; i++) text += String.fromCharCode(bytes[i]);
  return text.trim();
};

// The header, from the file's first bytes (348 or 540 at least)
export const parse_header = data => {
  const bytes = as_bytes(data);
  if (bytes.length < 4) throw new VolumeError(NOT_A_VOLUME);
  const { size, little_endian } = header_size(bytes);
  if (bytes.length < size) throw new VolumeError(NOT_A_VOLUME);
  const view = new DataView(bytes.buffer, bytes.byteOffset, size);
  const version = size === 348 ? 1 : 2;
  const magic = version === 1 ? ascii(bytes, 344, 4) : ascii(bytes, 4, 4);
  if (magic === 'ni1' || magic === 'ni2')
    throw new VolumeError('This is the header of a NIfTI pair (.hdr and .img): the viewer reads volumes saved as one .nii or .nii.gz file');
  if (magic !== `n+${version}`) throw new VolumeError(NOT_A_VOLUME);

  const int64 = at => Number(view.getBigInt64(at, little_endian));
  const dim = Array.from({ length: 8 }, (_, i) => (version === 1 ? view.getInt16(40 + 2 * i, little_endian) : int64(16 + 8 * i)));
  const pixdim = Array.from({ length: 8 }, (_, i) => (version === 1 ? view.getFloat32(76 + 4 * i, little_endian) : view.getFloat64(104 + 8 * i, little_endian)));
  const code = view.getInt16(version === 1 ? 70 : 12, little_endian);
  const vox_offset = version === 1 ? view.getFloat32(108, little_endian) : int64(168);
  let slope = version === 1 ? view.getFloat32(112, little_endian) : view.getFloat64(176, little_endian);
  let inter = version === 1 ? view.getFloat32(116, little_endian) : view.getFloat64(184, little_endian);
  const units = version === 1 ? bytes[123] : view.getInt32(500, little_endian);
  const description = version === 1 ? ascii(bytes, 148, 80) : ascii(bytes, 240, 80);

  const rank = dim[0];
  if (!(rank >= 1 && rank <= 7)) throw new VolumeError(NOT_A_VOLUME);
  const sizes = dim.slice(1, rank + 1);
  if (sizes.some(n => !(n >= 1))) throw new VolumeError(`This NIfTI file has no voxels: its dimensions are ${sizes.join(' × ')}`);
  const dims = [0, 1, 2].map(i => sizes[i] ?? 1);
  const volumes = sizes.slice(3).reduce((a, b) => a * b, 1);

  const datatype = DATATYPES[code];
  if (!datatype) {
    const name = NOT_READ[code] ? `${NOT_READ[code]} voxels` : `voxels of type ${code}`;
    throw new VolumeError(`The viewer doesn't read ${name}: save the volume as ${Object.values(DATATYPES).map(t => t.name).join(', ')}`);
  }
  // a slope of 0 means the values aren't scaled
  if (!Number.isFinite(slope) || slope === 0 || !Number.isFinite(inter)) [slope, inter] = [1, 0];

  return {
    version,
    little_endian,
    dims,
    volumes,
    // a voxel's size: 0 or missing in files that don't say; negative in some files that flip an axis
    spacing: [1, 2, 3].map(i => (i <= rank && Number.isFinite(pixdim[i]) && pixdim[i] !== 0 ? Math.abs(pixdim[i]) : 1)),
    unit: UNITS[units & 7] ?? '',
    datatype: datatype.name,
    array: datatype.array,
    vox_offset: Math.max(size, vox_offset),
    slope,
    inter,
    description,
  };
};

const check_size = ({ dims }) => {
  const count = dims[0] * dims[1] * dims[2];
  if (count > MAX_VOXELS) {
    const side = Math.round(Math.cbrt(MAX_VOXELS));
    throw new VolumeError(`This volume is too large to show: ${dims.join(' × ')} voxels. The viewer reads up to ${side} × ${side} × ${side} (${MAX_VOXELS.toLocaleString('en')} voxels): save a cropped or downsampled copy for the review`);
  }
  return count;
};

// The decompressed bytes of a gzip file, chunk by chunk, so that we stop when we have the voxels we show
async function* gunzip(bytes) {
  if (typeof DecompressionStream === 'undefined')
    throw new VolumeError("This browser can't decompress .gz files: update it, or save the volume without compression");
  const stream = new DecompressionStream('gzip');
  const writer = stream.writable.getWriter();
  // errors show when we read; when we stop reading early, the write is aborted
  writer.write(bytes).then(() => writer.close()).catch(() => {});
  const reader = stream.readable.getReader();
  try {
    for (;;) {
      let chunk;
      try {
        chunk = await reader.read();
      } catch (error) {
        throw new VolumeError(`Could not decompress the file: ${error?.message ?? error}`);
      }
      if (chunk.done) return;
      yield chunk.value;
    }
  } finally {
    reader.cancel().catch(() => {});
    writer.abort().catch(() => {});
  }
}

const swap_bytes = (bytes, size) => {
  for (let i = 0; i < bytes.length; i += size)
    for (let a = 0, b = size - 1; a < b; a++, b--) {
      const t = bytes[i + a];
      bytes[i + a] = bytes[i + b];
      bytes[i + b] = t;
    }
};
const system_is_little_endian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;

// undefined until we have it all
export const nifti_header = head => head.length < 4 || head.length < header_size(head).size ? undefined : parse_header(head);

// The volume of a .nii or .nii.gz file's bytes
export const parseNifti = data => read_voxels(data, nifti_header);

// The header, then the voxels, of a file gzipped or not. header_of: the header from the file's first bytes, undefined
// when it needs more. { dims, array, vox_offset, little_endian }, and what else describes the volume
export const read_voxels = async (data, header_of) => {
  const bytes = as_bytes(data);
  let header;
  let head = new Uint8Array(0);   // the file's start, until we have its header
  let voxels;
  let filled = 0;
  let position = 0;               // in the file, of the next chunk

  const chunks = is_gzip(bytes) ? gunzip(bytes) : [bytes];
  for await (const chunk of chunks) {
    let rest = chunk;
    if (!header) {
      if (head.length) {
        const joined = new Uint8Array(head.length + chunk.length);
        joined.set(head);
        joined.set(chunk, head.length);
        head = joined;
      } else head = chunk;
      header = header_of(head);
      if (!header) continue;
      voxels = new Uint8Array(check_size(header) * header.array.BYTES_PER_ELEMENT);
      rest = head;
    }
    const from = Math.max(0, header.vox_offset - position);
    if (from < rest.length) {
      const part = rest.subarray(from, from + voxels.length - filled);
      voxels.set(part, filled);
      filled += part.length;
    }
    position += rest.length;
    if (filled === voxels.length) break;
  }
  if (!header) throw new VolumeError(NOT_A_VOLUME);
  if (filled < voxels.length) {
    const count = voxels.length / header.array.BYTES_PER_ELEMENT;
    throw new VolumeError(`This file is cut short: it has ${Math.floor(filled / header.array.BYTES_PER_ELEMENT).toLocaleString('en')} of its ${count.toLocaleString('en')} voxels`);
  }

  const { array, little_endian, vox_offset: _, ...described } = header;
  if (array.BYTES_PER_ELEMENT > 1 && little_endian !== system_is_little_endian) swap_bytes(voxels, array.BYTES_PER_ELEMENT);
  return { ...described, data: new array(voxels.buffer) };
};
