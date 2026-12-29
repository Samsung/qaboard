// NetCDF files: classic ones (CDF-1 and CDF-2, read with netcdfjs) and NetCDF-4, which are HDF5 files (read with h5wasm, the
// HDF5 library itself in WebAssembly). Other HDF5 files open too, when they have arrays of numbers. Each library loads with the first
// file that needs it. What the variables mean is in cf.js.
import { cf_variables } from './cf';
import { getter } from './values';

const starts_with = (bytes, magic, at = 0) => [...magic].every((c, i) => bytes[at + i] === c.charCodeAt(0));
export const is_classic = bytes => starts_with(bytes, 'CDF') && bytes[3] >= 1 && bytes[3] <= 5;
// the signature can be after a block people reserved: at 512, 1024...
export const is_hdf5 = bytes => {
  for (let at = 0; at + 8 <= bytes.length && at <= 2 ** 20; at = at ? 2 * at : 512) if (starts_with(bytes, '\x89HDF\r\n\x1a\n', at)) return true;
  return false;
};

const CLASSIC_TYPES = { byte: ['int8', 1], short: ['int16', 2], int: ['int32', 4], float: ['float32', 4], double: ['float64', 8] };

const open_classic = async bytes => {
  if (bytes[3] === 5) throw new Error("This NetCDF file is in the CDF-5 format (64-bit data), which the viewer doesn't read: convert it with nccopy -k nc4");
  const { NetCDFReader } = await import('netcdfjs');
  const { header } = new NetCDFReader(bytes.buffer.byteLength === bytes.length ? bytes : bytes.slice());
  const { recordDimension: record } = header;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const entries = header.variables.map(({ name, dimensions, attributes, type, offset, record: is_record }) => {
    const [datatype, size] = CLASSIC_TYPES[type] ?? [type, 1];
    const sizes = dimensions.map(i => (i === record.id && is_record ? record.length : header.dimensions[i].size));
    const read = CLASSIC_TYPES[type] && getter(view, datatype, false);
    // the values of a record are together, the records are apart
    const inner = is_record ? sizes.slice(1).reduce((total, n) => total * n, 1) : Infinity;
    const at_index = i => {
      const at = is_record ? offset + Math.floor(i / inner) * record.recordStep + (i % inner) * size : offset + i * size;
      if (at + size > bytes.length) throw new Error('The file is cut: it ends before its last values');
      return read(at);
    };
    const strides = sizes.map((_, axis) => sizes.slice(axis + 1).reduce((total, n) => total * n, 1));
    return {
      name,
      type: datatype,
      dimensions: dimensions.map((i, axis) => ({ name: header.dimensions[i].name, size: sizes[axis] })),
      attributes: Object.fromEntries(attributes.map(({ name: key, value }) => [key, value])),
      values: () => Array.from({ length: sizes.reduce((total, n) => total * n, 1) }, (_, i) => at_index(i)),
      slab: at => {
        const start = at.reduce((total, index, axis) => total + (index ?? 0) * strides[axis], 0);
        const [outer, within] = at.map((index, axis) => (index === null ? axis : -1)).filter(axis => axis >= 0);
        return { source: { at: i => at_index(start + Math.floor(i / sizes[within]) * strides[outer] + (i % sizes[within]) * strides[within]) } };
      },
    };
  });
  return { format: 'NetCDF', variables: cf_variables(entries) };
};

const HDF5_TYPES = { b: 'int8', B: 'uint8', h: 'int16', H: 'uint16', i: 'int32', I: 'uint32', l: 'int32', L: 'uint32', q: 'int64', Q: 'uint64', e: 'float16', f: 'float32', d: 'float64' };
const NO_VARIABLE = /^This is a netCDF dimension but not a netCDF variable/;
let opened = 0;

const open_hdf5 = async bytes => {
  const { ready, File, Dataset, Group } = await import('h5wasm');
  const { FS } = await ready;
  const path = `/field-${++opened}.h5`;
  FS.writeFile(path, bytes);
  const file = new File(path, 'r');
  const close = () => {
    file.close();
    FS.unlink(path);
  };
  try {
    const entries = [];
    const refused = [];
    const visit = (group, prefix) => {
      for (const key of group.keys()) {
        const item = group.get(key);
        const name = prefix + key;
        if (item instanceof Group) visit(item, `${name}/`);
        if (!(item instanceof Dataset) || !item.shape) continue;
        const dtype = typeof item.dtype === 'string' ? item.dtype : '';
        const attributes = Object.fromEntries(Object.entries(item.attrs)
          .filter(([attribute]) => !['DIMENSION_LIST', 'REFERENCE_LIST'].includes(attribute))
          .map(([attribute, { value }]) => [attribute, value]));
        if (NO_VARIABLE.test(attributes.NAME)) continue;
        entries.push({
          name,
          type: HDF5_TYPES[/^[<>|=]?([a-zA-Z])$/.exec(dtype)?.[1]] ?? dtype,
          dimensions: item.shape.map((size, i) => {
            const scale = item.get_attached_scales(i)[0];
            // a coordinate is its own dimension
            const own = item.shape.length === 1 && attributes.CLASS === 'DIMENSION_SCALE';
            return { name: scale ? scale.split('/').pop() : own ? key : `axis ${i}`, size };
          }),
          attributes,
          values: () => item.value,
          slab: at => {
            const source = item.slice(at.map((index, i) => (index === null ? [0, item.shape[i]] : [index, index + 1])));
            if (!source) throw new Error(`${name} can't be decompressed: it uses a filter the viewer doesn't have (gzip, shuffle and szip work). Rewrite it with nccopy -d 1`);
            return { source };
          },
        });
      }
    };
    visit(file, '');
    return { format: entries.some(({ attributes }) => attributes.CLASS === 'DIMENSION_SCALE') ? 'NetCDF' : 'HDF5', variables: cf_variables(entries), refused, close };
  } catch (error) {
    close();
    throw error;
  }
};

export const open_netcdf = async bytes => {
  const file = is_classic(bytes) ? await open_classic(bytes) : await open_hdf5(bytes);
  if (!file.variables.length) {
    file.close?.();
    throw new Error(`This ${file.format} file has no variable of numbers with 2 dimensions or more`);
  }
  return file;
};
