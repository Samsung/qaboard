// LAS files (ASPRS LiDAR, versions 1.0 to 1.4, point formats 0 to 10), not compressed (not LAZ): x y z, intensity,
// classification (as labels), and colors in the formats that have them.
// https://www.asprs.org/wp-content/uploads/2019/07/LAS_1_4_r15.pdf
import { MAX_POINTS, build_cloud, step_for } from './cloud';

// Where each point format has its colors: 16 bits per channel
const RGB_OFFSET = { 2: 20, 3: 28, 5: 28, 7: 30, 8: 30, 10: 30 };

export const is_las = bytes => bytes.length >= 4 && bytes[0] === 0x4c && bytes[1] === 0x41 && bytes[2] === 0x53 && bytes[3] === 0x46;  // LASF

const max_channel = (view, at, offset, rows) => {
  let max = 0;
  for (let i = 0; i < Math.min(rows, 10_000); i++)
    for (let c = 0; c < 3; c++) max = Math.max(max, view.getUint16(at(i, offset + 2 * c), true));
  return max;
};

export const parseLas = (data, { max_points = MAX_POINTS } = {}) => {
  const bytes = data instanceof ArrayBuffer ? new Uint8Array(data) : data;
  if (!is_las(bytes)) throw new Error('Not a LAS file: no LASF signature');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const minor = view.getUint8(25);
  const data_offset = view.getUint32(96, true);
  // the 2 high bits say the points are compressed (LAZ)
  const point_format = view.getUint8(104);
  if (point_format & 0xc0)
    throw new Error('Compressed LAS files (LAZ) are not supported: decompress them with laszip or PDAL');
  if (point_format > 10) throw new Error(`Unknown LAS point format: ${point_format}`);
  const record = view.getUint16(105, true);
  let points = view.getUint32(107, true);
  if (minor >= 4 && view.byteLength >= 255) {
    const count = Number(view.getBigUint64(247, true));
    if (count) points = count;
  }
  const [sx, sy, sz, ox, oy, oz] = [131, 139, 147, 155, 163, 171].map(at => view.getFloat64(at, true));
  const rows = Math.min(points, Math.floor((bytes.length - data_offset) / record));
  const at = (i, offset) => data_offset + i * record + offset;
  const modern = point_format >= 6;
  const rgb = RGB_OFFSET[point_format];
  const fields = ['x', 'y', 'z', 'intensity', 'classification', ...(rgb ? ['red', 'green', 'blue'] : [])];
  return build_cloud({
    fields,
    format: `LAS ${view.getUint8(24)}.${minor}, point format ${point_format}`,
    rows,
    total: points,
    step: step_for(rows, max_points),
    x: i => view.getInt32(at(i, 0), true) * sx + ox,
    y: i => view.getInt32(at(i, 4), true) * sy + oy,
    z: i => view.getInt32(at(i, 8), true) * sz + oz,
    intensity: i => view.getUint16(at(i, 12), true),
    // formats 0-5: the low 5 bits of a byte with flags; 6-10: a byte
    label: modern ? i => view.getUint8(at(i, 16)) : i => view.getUint8(at(i, 15)) & 0x1f,
    ...(rgb ? {
      r: i => view.getUint16(at(i, rgb), true),
      g: i => view.getUint16(at(i, rgb + 2), true),
      b: i => view.getUint16(at(i, rgb + 4), true),
      // the standard says 16 bits, some writers use 8: we look at the first points
      rgb_scale: max_channel(view, at, rgb, rows) > 255 ? 255 / 65535 : 1,
    } : {}),
  });
};
