// Polygon files (.ply), as Open3D, PCL, CloudCompare and most scanners write them: the vertices, in ascii or binary
// (little or big endian). Reads x y z, and colors (red green blue), intensity, label and normals when they're there.
// Faces and other elements are skipped: meshes show as their vertices.
// http://paulbourke.net/dataformats/ply/
import { MAX_POINTS, accessors, as_bytes, ascii_columns, binary_reader, build_cloud, header_lines, step_for } from './cloud';

// PLY's types, as [PCD-like type, size]
const TYPES = {
  char: ['I', 1], int8: ['I', 1], uchar: ['U', 1], uint8: ['U', 1],
  short: ['I', 2], int16: ['I', 2], ushort: ['U', 2], uint16: ['U', 2],
  int: ['I', 4], int32: ['I', 4], uint: ['U', 4], uint32: ['U', 4],
  float: ['F', 4], float32: ['F', 4], double: ['F', 8], float64: ['F', 8],
};
const type_of = name => {
  const type = TYPES[name];
  if (!type) throw new Error(`Unknown PLY type: ${name}`);
  return type;
};

export const parse_ply_header = bytes => {
  const { lines, data_start } = header_lines(bytes, line => line === 'end_header');
  if (lines[0] !== 'ply' || data_start < 0)
    throw new Error('Not a PLY file: no "ply" or "end_header" line');
  let format;
  const elements = [];
  for (const line of lines.slice(1)) {
    const [keyword, ...words] = line.split(/\s+/);
    if (keyword === 'format') format = words[0];
    else if (keyword === 'element') elements.push({ name: words[0], count: Number(words[1]), properties: [] });
    else if (keyword === 'property') {
      const element = elements[elements.length - 1];
      if (!element) throw new Error('PLY property before any element');
      if (words[0] === 'list')
        element.properties.push({ name: words[3], list: true, count_type: type_of(words[1]), type: type_of(words[2]) });
      else
        element.properties.push({ name: words[1], type: type_of(words[0]) });
    }
  }
  if (!['ascii', 'binary_little_endian', 'binary_big_endian'].includes(format))
    throw new Error(`Unknown PLY format: ${format}`);
  return { format, elements, data_start };
};

// Returns a cloud (see cloud.js) of the vertices. Keeps at most `max_points` points, evenly.
export const parsePly = (data, { max_points = MAX_POINTS } = {}) => {
  const bytes = as_bytes(data);
  const { format, elements, data_start } = parse_ply_header(bytes);
  const index = elements.findIndex(element => element.name === 'vertex');
  if (index < 0) throw new Error('The PLY file has no vertices');
  const vertex = elements[index];
  if (vertex.properties.some(p => p.list))
    throw new Error('PLY vertices with list properties are not supported');
  const names = vertex.properties.map(p => p.name);
  const is_float = f => vertex.properties[f].type[0] === 'F';
  const max_of = f => (is_float(f) ? 1 : 2 ** (8 * vertex.properties[f].type[1]) - 1);
  const step = step_for(vertex.count, max_points);
  const described = { fields: names, format: `PLY ${format.replace(/_/g, ' ')}` };

  if (format === 'ascii') {
    // skip the lines of the elements before the vertices
    let start = data_start;
    let lines = elements.slice(0, index).reduce((sum, element) => sum + element.count, 0);
    while (lines > 0 && start < bytes.length) {
      if (bytes[start] === 10) lines--;
      start++;
    }
    const wanted = [];
    const field = f => {
      const k = wanted.length;
      wanted.push(f);
      return i => columns[k][i];
    };
    const fields_of = accessors(names, field, { is_float, max_of });
    const table = ascii_columns(bytes, start, wanted, { rows: vertex.count, step });
    const columns = table.columns;
    return build_cloud({ ...described, ...fields_of, rows: table.kept, total: table.rows, reported_step: step });
  }

  const little_endian = format === 'binary_little_endian';
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  // skip the elements before the vertices: their size is fixed, or we read their lists' counts
  let offset = data_start;
  for (const element of elements.slice(0, index)) {
    if (!element.properties.some(p => p.list)) {
      offset += element.count * element.properties.reduce((sum, p) => sum + p.type[1], 0);
      continue;
    }
    for (let e = 0; e < element.count; e++) {
      for (const p of element.properties) {
        if (!p.list) { offset += p.type[1]; continue; }
        const n = binary_reader(view, p.count_type[0], p.count_type[1], offset, 0, little_endian)(0);
        offset += p.count_type[1] + n * p.type[1];
      }
    }
  }
  const stride = vertex.properties.reduce((sum, p) => sum + p.type[1], 0);
  const offsets = vertex.properties.map((_, f) => vertex.properties.slice(0, f).reduce((sum, p) => sum + p.type[1], 0));
  const rows = Math.min(vertex.count, Math.floor((bytes.length - offset) / stride));
  const field = f => binary_reader(view, vertex.properties[f].type[0], vertex.properties[f].type[1], offset + offsets[f], stride, little_endian);
  const fields_of = accessors(names, field, { is_float, max_of });
  return build_cloud({ ...described, ...fields_of, rows, step, total: vertex.count });
};
