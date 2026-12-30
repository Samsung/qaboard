// Files that say what they are: the bytes they start with. The same table as in qaboard/binary.py (tests/fixtures/binary/signatures.json).
// Not those of one or two bytes: dumps of matrices start with their size, and 640 is 80 02, like Python's pickles.
// [offset, bytes in hexadecimal (?? is any byte), name, kind, whether it's worth looking for inside other files]
export const SIGNATURES = [
  [0, '7f454c46', 'ELF', 'program', true],
  [0, '4d5a', 'Windows program (PE)', 'program', false],
  [0, 'cffaedfe', 'Mach-O program', 'program', true],
  [0, 'cefaedfe', 'Mach-O program', 'program', true],
  [0, 'cafebabe000000', 'Mach-O universal program', 'program', false],
  [0, 'cafebabe', 'Java class', 'program', false],
  [0, '0061736d01000000', 'WebAssembly', 'program', true],
  [0, '213c617263683e0a', 'Static library (ar)', 'program', true],
  [0, '504b0304', 'ZIP', 'archive', true],
  [0, '504b0506', 'ZIP (empty)', 'archive', false],
  [0, '1f8b08', 'gzip', 'compressed', true],
  [0, '28b52ffd', 'Zstandard', 'compressed', true],
  [0, 'fd377a585a00', 'xz', 'compressed', true],
  [0, '425a68??314159265359', 'bzip2', 'compressed', true],
  [0, '04224d18', 'LZ4', 'compressed', true],
  [0, '377abcaf271c', '7-Zip', 'archive', true],
  [0, '526172211a07', 'RAR', 'archive', true],
  [257, '7573746172', 'tar', 'archive', false],
  [0, '89504e470d0a1a0a', 'PNG', 'image', true],
  [0, 'ffd8ff', 'JPEG', 'image', true],
  [0, '474946383961', 'GIF', 'image', true],
  [0, '474946383761', 'GIF', 'image', true],
  [0, '424d????????00000000', 'BMP', 'image', false],
  [0, '49492a00', 'TIFF', 'image', true],
  [0, '4d4d002a', 'TIFF', 'image', true],
  [0, '49492b00', 'BigTIFF', 'image', true],
  [0, '52494646????????57454250', 'WebP', 'image', true],
  [0, '762f3101', 'OpenEXR', 'image', true],
  [0, '0000000c4a584c200d0a870a', 'JPEG XL', 'image', true],
  [0, '0000000c6a5020200d0a870a', 'JPEG 2000', 'image', true],
  [0, '38425053', 'Photoshop', 'image', false],
  [0, '52494646????????57415645', 'WAV', 'audio', true],
  [0, '664c6143', 'FLAC', 'audio', true],
  [0, '4f676753', 'Ogg', 'audio', true],
  [0, '494433', 'MP3', 'audio', false],
  [0, '52494646????????41564920', 'AVI', 'video', true],
  [4, '66747970', 'MP4', 'video', false],
  [0, '1a45dfa3', 'Matroska or WebM', 'video', true],
  [0, '0000000167', 'H.264 stream', 'video', false],
  [0, '000000014001', 'H.265 stream', 'video', false],
  [0, '444b4946', 'IVF video', 'video', false],
  [0, '59555634', 'YUV4MPEG video', 'video', false],
  [0, '47475546', 'GGUF model', 'model', true],
  [4, '54464c33', 'TensorFlow Lite model', 'model', false],
  [0, '894844460d0a1a0a', 'HDF5', 'data', true],
  [0, '934e554d5059', 'NumPy array', 'data', true],
  [0, '43444601', 'NetCDF', 'data', false],
  [0, '43444602', 'NetCDF', 'data', false],
  [0, '43444605', 'NetCDF', 'data', false],
  [0, '50415231', 'Parquet', 'data', false],
  [0, '4152524f5731', 'Arrow', 'data', false],
  [0, '53514c69746520666f726d6174203300', 'SQLite database', 'data', true],
  [0, '53494d504c4520203d', 'FITS', 'data', true],
  [0, '4d41544c414220352e30', 'MATLAB file', 'data', false],
  [0, '894d434150300d0a', 'MCAP recording', 'data', false],
  [0, 'd4c3b2a1', 'pcap capture', 'data', false],
  [0, 'a1b2c3d4', 'pcap capture', 'data', false],
  [0, '0a0d0d0a', 'pcapng capture', 'data', false],
  [0, '80049500000000', 'Python pickle', 'data', false],
  [0, '255044462d', 'PDF', 'document', true],
  [0, '27051956', 'U-Boot image', 'firmware', true],
  [0, 'd00dfeed', 'Device tree', 'firmware', true],
  [0, '68737173', 'SquashFS', 'firmware', true],
  [0, '414e44524f494421', 'Android boot image', 'firmware', true],
  [0, '3aff26ed', 'Android sparse image', 'firmware', false],
  [0, '44445320', 'DDS texture', 'image', false],
  [0, 'ab4b5458', 'KTX texture', 'image', true],
  [0, '676c5446', 'glTF scene', 'data', false],
  [0, '774f4632', 'WOFF2 font', 'document', false],
  [0, '4f54544f', 'OpenType font', 'document', false],
];

const compiled = SIGNATURES.map(([offset, hex, name, kind, inside]) => ({
  offset, name, kind, inside,
  // null: any byte
  bytes: hex.match(/../g).map(byte => byte === '??' ? null : parseInt(byte, 16)),
}));
const matches = (bytes, at, pattern) => {
  if (at + pattern.length > bytes.length) return false;
  for (let i = 0; i < pattern.length; i++) if (pattern[i] !== null && bytes[at + i] !== pattern[i]) return false;
  return true;
};

const word = (bytes, at) => bytes[at] | (bytes[at + 1] << 8) | (bytes[at + 2] << 16) | (bytes[at + 3] << 24);

// "MZ" is only two bytes: they lead to the real header
const is_pe = head => {
  const at = head.length >= 64 ? word(head, 60) >>> 0 : 0;
  return at >= 64 && at + 4 <= head.length && word(head, at) === 0x00004550;
};

/** { name, kind } from the first bytes of a file, or null. size: the file's, some formats say theirs */
export const identify = (head, size = head.length) => {
  // safetensors has no signature: the length of its JSON header, then the header
  if (head.length > 9 && head[8] === 0x7b && head[9] === 0x22 && word(head, 4) === 0) {
    const length = word(head, 0) >>> 0;
    if (length > 1 && length + 8 <= size) return { name: 'safetensors model', kind: 'model' };
  }
  for (const { offset, bytes, name, kind } of compiled) if (matches(head, offset, bytes) && !(name === 'Windows program (PE)' && !is_pe(head))) return { name, kind };
  return null;
};

const looked_for = compiled.filter(({ inside, bytes }) => inside && bytes.filter(byte => byte !== null).length >= 3);
const by_first = new Map();
for (const signature of looked_for) by_first.set(signature.bytes[0], [...by_first.get(signature.bytes[0]) ?? [], signature]);
const FIRST = Uint8Array.from({ length: 256 }, (_, byte) => (by_first.has(byte) ? 1 : 0));

// Three bytes show up by chance in megabytes: what follows must make sense too
const plausible = {
  gzip: (bytes, at) => (bytes[at + 3] & 0xe0) === 0 && (bytes[at + 8] === 0 || bytes[at + 8] === 2 || bytes[at + 8] === 4) && (bytes[at + 9] <= 13 || bytes[at + 9] === 255),
  JPEG: (bytes, at) => [0xe0, 0xe1, 0xdb, 0xe2, 0xee, 0xfe].includes(bytes[at + 3]),
  TIFF: (bytes, at) => at % 2 === 0 && (bytes[at] === 0x49 ? word(bytes, at + 4) >>> 0 : (word(bytes, at + 4) >>> 0) ? new DataView(bytes.buffer, bytes.byteOffset + at + 4, 4).getUint32(0) : 0) < 2 ** 24,
  ZIP: (bytes, at) => bytes[at + 5] === 0 && bytes[at + 4] < 64,
  'Device tree': (bytes, at) => bytes[at + 4] === 0,
};

/** Files inside a file, by their first bytes: [{ at, name, kind }] */
export const find_inside = (parts, { most = 200, skip_start = true } = {}) => {
  const found = [];
  for (const { from, bytes } of parts)
    for (let i = 0; i < bytes.length - 12; i++) {
      if (!FIRST[bytes[i]]) continue;
      if (skip_start && from + i === 0) continue;
      const signature = by_first.get(bytes[i]).find(({ bytes: pattern }) => matches(bytes, i, pattern));
      if (!signature || plausible[signature.name]?.(bytes, i) === false) continue;
      found.push({ at: from + i, name: signature.name, kind: signature.kind });
      if (found.length >= most) return found;
    }
  return found;
};

// Text? Bytes that text files don't have say no. UTF-8's are fine
export const is_text = head => {
  if (!head.length) return false;
  if ((head[0] === 0xff && head[1] === 0xfe) || (head[0] === 0xfe && head[1] === 0xff)) return true;
  let odd = 0;
  const n = Math.min(head.length, 64 * 1024);
  for (let i = 0; i < n; i++) {
    const byte = head[i];
    if (byte === 0) return false;
    if (byte < 32 && byte !== 9 && byte !== 10 && byte !== 13 && byte !== 12 && byte !== 27) odd++;
  }
  if (odd / n > 0.01) return false;
  // UTF-8, or a few bytes of an older encoding. A character may be cut at the end
  const text = new TextDecoder().decode(head.subarray(0, n));
  let wrong = 0;
  for (let i = 0; i < text.length - 1; i++) if (text.charCodeAt(i) === 0xfffd) wrong++;
  return wrong / n < 0.02;
};
