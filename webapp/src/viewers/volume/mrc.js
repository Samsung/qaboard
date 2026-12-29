// Reads MRC maps (.mrc, .map, gzipped or not), what cryo-EM programs and CCP4 write: a header of 1024 bytes, then the
// voxels. The format: https://www.ccpem.ac.uk/mrc-format/mrc2014/. Returns what nifti.js does. Files are written along any
// axes (MAPC, MAPR, MAPS): the voxels come out along x, y and z. The origin (NXSTART, ORIGIN) isn't read.
import { ascii, nifti_header, read_voxels, VolumeError } from './nifti';

const HEADER_BYTES = 1024;
const MODES = {
  0: { name: 'int8', array: Int8Array },
  1: { name: 'int16', array: Int16Array },
  2: { name: 'float32', array: Float32Array },
  6: { name: 'uint16', array: Uint16Array },
  12: { name: 'float16', array: Uint16Array },  // converted
};
const NOT_READ = { 3: 'complex int16', 4: 'complex64', 101: '4-bit' };

// "MAP " is there since MRC2000. NIfTI's magic is looked at too: at byte 208, it has a description people write
const is_mrc = head => ascii(head, 208, 4) === 'MAP' && !['n+1', 'ni1'].includes(ascii(head, 344, 4));

// The machine stamp says the byte order; some programs don't write it, or a wrong one: a map isn't 65536 voxels wide
const is_little_endian = (view, bytes) => {
  const [little, big] = [view.getInt32(0, true), view.getInt32(0, false)];
  const possible = n => n > 0 && n < 65536;
  if (possible(little) !== possible(big)) return possible(little);
  return bytes[212] !== 0x11;
};

export const parse_mrc_header = bytes => {
  const view = new DataView(bytes.buffer, bytes.byteOffset, HEADER_BYTES);
  const little_endian = is_little_endian(view, bytes);
  const int = word => view.getInt32(4 * (word - 1), little_endian);  // the specification counts words from 1
  const float = word => view.getFloat32(4 * (word - 1), little_endian);

  const sizes = [int(1), int(2), int(3)];  // columns, rows, sections
  if (sizes.some(n => !(n >= 1))) throw new VolumeError(`This MRC file has no voxels: its dimensions are ${sizes.join(' × ')}`);
  const mode = MODES[int(4)];
  if (!mode) {
    const name = NOT_READ[int(4)] ? `${NOT_READ[int(4)]} voxels` : `voxels of mode ${int(4)}`;
    throw new VolumeError(`The viewer doesn't read ${name}: save the map as ${Object.values(MODES).map(m => m.name).join(', ')}`);
  }
  // IMOD wrote bytes from 0 to 255, and says so
  const unsigned = mode.name === 'int8' && int(39) === 1146047817 && !(int(40) & 1);

  // which of x, y, z the columns, rows and sections are
  let axes = [int(17) - 1, int(18) - 1, int(19) - 1];
  if ([0, 1, 2].some(axis => !axes.includes(axis))) axes = [0, 1, 2];
  // several volumes, one after the other
  let volumes = 1;
  if (int(23) >= 401 && int(10) >= 1 && sizes[2] % int(10) === 0) {
    volumes = sizes[2] / int(10);
    sizes[2] = int(10);
  }
  // the cell's size along x, y, z over its number of voxels
  const spacing = [0, 1, 2].map(i => Math.abs(float(11 + i)) / int(8 + i));
  const has_spacing = spacing.every(size => Number.isFinite(size) && size > 0);

  return {
    little_endian,
    dims: sizes,
    axes,
    volumes,
    spacing: has_spacing ? spacing : [1, 1, 1],
    unit: has_spacing ? 'Å' : 'voxel',
    datatype: unsigned ? 'uint8' : mode.name,
    array: unsigned ? Uint8Array : mode.array,
    vox_offset: HEADER_BYTES + Math.max(0, int(24)),
    slope: 1,
    inter: 0,
    description: int(56) > 0 ? ascii(bytes, 224, 80) : '',
  };
};

const float16 = Float32Array.from({ length: 65536 }, (_, bits) => {
  const sign = bits & 0x8000 ? -1 : 1, exponent = (bits >> 10) & 31, fraction = bits & 1023;
  if (exponent === 31) return fraction ? NaN : sign * Infinity;
  return sign * (exponent ? 2 ** (exponent - 15) * (1 + fraction / 1024) : 2 ** -14 * fraction / 1024);
});

// Voxels stored along `axes` => with x the fastest, then y
const along_xyz = ({ data, dims: sizes, axes, ...volume }) => {
  const dims = [];
  axes.forEach((axis, i) => { dims[axis] = sizes[i]; });
  if (axes.every((axis, i) => axis === i)) return { ...volume, dims, data };
  const steps = [1, dims[0], dims[0] * dims[1]];
  const [column, row, section] = axes.map(axis => steps[axis]);
  const moved = new data.constructor(data.length);
  let from = 0;
  for (let s = 0; s < sizes[2]; s++)
    for (let r = 0; r < sizes[1]; r++)
      for (let c = 0, to = s * section + r * row; c < sizes[0]; c++, to += column) moved[to] = data[from++];
  return { ...volume, dims, data: moved };
};

// The volume of a NIfTI or MRC file's bytes: the content says which it is
export const parseVolume = async bytes => {
  // the shortest NIfTI file has 352 bytes: before, we can't tell
  const volume = await read_voxels(bytes, head => head.length < 348 ? undefined
    : !is_mrc(head) ? nifti_header(head)
    : head.length < HEADER_BYTES ? undefined : parse_mrc_header(head));
  if (!volume.axes) return volume;
  const { data } = volume;
  return along_xyz(volume.datatype === 'float16' ? { ...volume, data: Float32Array.from(data, bits => float16[bits]) } : volume);
};
