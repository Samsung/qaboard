// Which .tif files are fields of numbers, from their header: the others stay images, as they always were.
//
// - floats, with one value per pixel, or georeferenced: images don't have them, and a server can only guess how to show them
// - georeferenced, with more than 8 bits: elevations, satellites' reflectances
// Not photos and maps in color (RGB, palettes), 8-bit images, 16-bit gray images (microscopes, cameras), nor HDR images.
export const HEADER_BYTES = 65536;

const [BITS, PHOTOMETRIC, SAMPLES, FORMAT] = [258, 262, 277, 339];
const GEOREFERENCED = [33550, 33922, 34264];
const COLOR = [2, 3, 5, 6, 8];
const FLOAT = 3;

// bytes: the first ones of the file. => true, false, or { offset }: where the directory is, when it's further. Call again with the
// bytes from there, and `from`: that offset
export const is_tiff_field = (bytes, from = 0, header = bytes) => {
  const start = new DataView(header.buffer, header.byteOffset, header.byteLength);
  if (header.length < 16) return false;
  const little = start.getUint16(0) === 0x4949;
  if (!little && start.getUint16(0) !== 0x4d4d) return false;
  const version = start.getUint16(2, little);
  if (version !== 42 && version !== 43) return false;
  const is_big = version === 43;
  const offset = is_big ? Number(start.getBigUint64(8, little)) : start.getUint32(4, little);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const at = offset - from;
  const inside = (position, size) => position >= 0 && position + size <= bytes.length;
  if (!inside(at, 8)) return from ? false : { offset };
  const count = is_big ? Number(view.getBigUint64(at, little)) : view.getUint16(at, little);
  const [first, size, value_at, inline] = is_big ? [at + 8, 20, 12, 8] : [at + 2, 12, 8, 4];
  if (!inside(first, count * size)) return from ? false : { offset };
  const tags = new Map();
  for (let i = 0; i < count; i++) {
    const entry = first + i * size;
    const tag = view.getUint16(entry, little);
    if (GEOREFERENCED.includes(tag)) tags.set(tag, true);
    if (![BITS, PHOTOMETRIC, SAMPLES, FORMAT].includes(tag)) continue;
    // 16-bit integers: the first one says enough
    const values = is_big ? Number(view.getBigUint64(entry + 4, little)) : view.getUint32(entry + 4, little);
    let position = entry + value_at;
    if (2 * values > inline) position = (is_big ? Number(view.getBigUint64(position, little)) : view.getUint32(position, little)) - from;
    if (inside(position, 2)) tags.set(tag, view.getUint16(position, little));
  }
  if (COLOR.includes(tags.get(PHOTOMETRIC))) return false;
  const georeferenced = GEOREFERENCED.some(tag => tags.has(tag));
  if (tags.get(FORMAT) === FLOAT) return georeferenced || (tags.get(SAMPLES) ?? 1) === 1;
  return georeferenced && (tags.get(BITS) ?? 1) > 8;
};
