// Point Cloud Data files (PCL's .pcd): an ascii header, then the points in ascii, binary or binary_compressed (LZF,
// what PCL writes by default). Reads x y z, and colors (rgb, rgba), intensity, label and normals when they're there.
// https://pointclouds.org/documentation/tutorials/pcd_file_format.html
import { MAX_POINTS, accessors, as_bytes, ascii_columns, binary_reader, build_cloud, header_lines, step_for } from './cloud';

// LZF, as in PCL's lzf.cpp (liblzf): literal runs and back references. Returns `length` bytes.
export const lzf_decompress = (input, length) => {
  const output = new Uint8Array(length);
  let i = 0;
  let o = 0;
  while (i < input.length) {
    let control = input[i++];
    if (control < 32) {
      // a literal run of control + 1 bytes
      control++;
      if (o + control > length || i + control > input.length)
        throw new Error('Corrupted binary_compressed PCD data');
      if (control < 16) {
        while (control--) output[o++] = input[i++];
      } else {
        output.set(input.subarray(i, i + control), o);
        i += control;
        o += control;
      }
    } else {
      // a back reference: copy `len` bytes from earlier output, maybe overlapping
      let len = control >> 5;
      let reference = o - ((control & 0x1f) << 8) - 1;
      if (len === 7) len += input[i++];
      reference -= input[i++];
      len += 2;
      if (reference < 0 || o + len > length || i > input.length)
        throw new Error('Corrupted binary_compressed PCD data');
      while (len--) output[o++] = output[reference++];
    }
  }
  if (o !== length) throw new Error(`Corrupted binary_compressed PCD data: ${o} bytes instead of ${length}`);
  return output;
};

// The header's fields, and where the data starts
export const parse_pcd_header = bytes => {
  const { lines, data_start } = header_lines(bytes, line => /^DATA\s/i.test(line));
  if (data_start < 0)
    throw new Error('Not a PCD file: no DATA line');
  const header = {};
  for (const line of lines) {
    if (line.startsWith('#')) continue;
    const [key, ...values] = line.split(/\s+/);
    header[key.toUpperCase()] = values;
  }
  const fields = header.FIELDS ?? [];
  const sizes = (header.SIZE ?? fields.map(() => '4')).map(Number);
  const types = (header.TYPE ?? fields.map(() => 'F')).map(t => t.toUpperCase());
  const counts = (header.COUNT ?? fields.map(() => '1')).map(Number);
  const width = Number(header.WIDTH?.[0] ?? 0);
  const height = Number(header.HEIGHT?.[0] ?? 1);
  const points = Number(header.POINTS?.[0] ?? width * height);
  return { fields, sizes, types, counts, width, height, points, data: header.DATA[0].toLowerCase(), data_start };
};

// The points of a binary_compressed file as a binary file has them, one point after the other (for tof/PCDLoader.js)
export const binary_compressed_rows = data => {
  const bytes = as_bytes(data);
  const { fields, sizes, counts, points, data: format, data_start } = parse_pcd_header(bytes);
  if (format !== 'binary_compressed') throw new Error(`Not a binary_compressed PCD file: ${format}`);
  const head = new DataView(bytes.buffer, bytes.byteOffset + data_start, 8);
  const columns = lzf_decompress(bytes.subarray(data_start + 8, data_start + 8 + head.getUint32(0, true)), head.getUint32(4, true));
  const widths = fields.map((_, f) => sizes[f] * counts[f]);
  const stride = widths.reduce((sum, w) => sum + w, 0);
  const rows = new Uint8Array(points * stride);
  let column_start = 0;
  let row_offset = 0;
  widths.forEach(width => {
    for (let i = 0; i < points; i++)
      rows.set(columns.subarray(column_start + i * width, column_start + (i + 1) * width), i * stride + row_offset);
    column_start += points * width;
    row_offset += width;
  });
  return rows;
};

// Returns a cloud (see cloud.js). Keeps at most `max_points` points, evenly.
export const parsePcd = (data, { max_points = MAX_POINTS } = {}) => {
  const bytes = as_bytes(data);
  const header = parse_pcd_header(bytes);
  const { fields, sizes, types, counts, points, data: format } = header;
  const step = step_for(points, max_points);
  const is_float = f => types[f] === 'F';
  const described = { fields, format: `PCD ${format}` };

  if (format === 'ascii') {
    // a field with a COUNT takes several columns: we read their first
    const columns = [];
    let column = 0;
    fields.forEach((_, f) => { columns.push(column); column += counts[f]; });
    const wanted = [];
    const field = f => {
      const k = wanted.length;
      wanted.push(columns[f]);
      return i => table.columns[k][i];
    };
    let table;
    const fields_of = accessors(fields, field, { is_float, max_of: f => (is_float(f) ? 1 : 2 ** (8 * sizes[f]) - 1) });
    table = ascii_columns(bytes, header.data_start, wanted, { rows: points, step });
    return build_cloud({ ...described, ...fields_of, rows: table.kept, total: table.rows, reported_step: step });
  }

  if (format === 'binary' || format === 'binary_compressed') {
    // binary: one point after the other (x y z x y z...); binary_compressed: one field after the other (x x... y y...)
    let view;
    let rows = points;
    let field;
    const width_of = f => sizes[f] * counts[f];
    if (format === 'binary') {
      const stride = fields.reduce((sum, _, f) => sum + width_of(f), 0);
      view = new DataView(bytes.buffer, bytes.byteOffset + header.data_start);
      rows = Math.min(points, Math.floor(view.byteLength / stride));
      const offsets = fields.map((_, f) => fields.slice(0, f).reduce((sum, __, g) => sum + width_of(g), 0));
      field = f => binary_reader(view, types[f], sizes[f], offsets[f], stride);
    } else {
      const head = new DataView(bytes.buffer, bytes.byteOffset + header.data_start, 8);
      const compressed_size = head.getUint32(0, true);
      const size = head.getUint32(4, true);
      const start = header.data_start + 8;
      const decompressed = lzf_decompress(bytes.subarray(start, start + compressed_size), size);
      view = new DataView(decompressed.buffer);
      const offsets = fields.map((_, f) => points * fields.slice(0, f).reduce((sum, __, g) => sum + width_of(g), 0));
      field = f => binary_reader(view, types[f], sizes[f], offsets[f], width_of(f));
    }
    const fields_of = accessors(fields, field, { is_float, max_of: f => (is_float(f) ? 1 : 2 ** (8 * sizes[f]) - 1) });
    return build_cloud({ ...described, ...fields_of, rows, step });
  }
  throw new Error(`Unknown PCD DATA format: ${format}`);
};
