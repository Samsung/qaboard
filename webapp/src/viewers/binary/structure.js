// What's in files of formats we know: their sections, entries, tensors... Only the parts that say so are read, never the content.
// A tree of { name, at, size, value?, children?, layout?, packed? }: at, size: the bytes it's about. layout: how to read its numbers.
// packed: 'gzip' | 'deflate' | 'stored': the browser can unpack it, to look inside.
import { format_layout } from './layout';

const ascii = new TextDecoder('latin1');
const utf8 = new TextDecoder();
const MOST = 5000;

// Reads numbers one after the other
const reader = (bytes, { big = false, from = 0 } = {}) => {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
  const r = {
    at: from,
    left: () => bytes.length - r.at,
    skip: n => { r.at += n; return r; },
    u8: () => view.getUint8(r.at++),
    u16: () => view.getUint16((r.at += 2) - 2, !big),
    u32: () => view.getUint32((r.at += 4) - 4, !big),
    u64: () => Number(view.getBigUint64((r.at += 8) - 8, !big)),
    text: n => ascii.decode(bytes.subarray(r.at, (r.at += n))).replace(/\0[^]*$/, ''),
  };
  return r;
};
const text_from = (bytes, at) => {
  let end = at;
  while (end < bytes.length && bytes[end]) end++;
  return ascii.decode(bytes.subarray(at, end));
};

const MACHINES = { 3: 'x86', 8: 'MIPS', 40: 'ARM', 62: 'x86-64', 94: 'Xtensa', 183: 'AArch64', 190: 'CUDA', 243: 'RISC-V', 247: 'eBPF' };
const ELF_KINDS = { 1: 'object file', 2: 'program', 3: 'shared library or program', 4: 'core dump' };
const read_elf = async ({ size, read }) => {
  const head = await read(0, 64);
  const wide = head[4] === 2, big = head[5] === 2;
  const r = reader(head, { big, from: 16 });
  const word = r2 => (wide ? r2.u64() : r2.u32());
  const kind = r.u16(), machine = r.u16();
  r.skip(4);
  const entry = word(r), segments_at = word(r), sections_at = word(r);
  r.skip(6);
  const [segment_size, segments, section_size, sections, names_index] = [r.u16(), r.u16(), r.u16(), r.u16(), r.u16()];
  const facts = [{ name: 'Kind', value: `${ELF_KINDS[kind] ?? kind}, ${MACHINES[machine] ?? `machine ${machine}`}, ${wide ? 64 : 32}-bit ${big ? 'big' : 'little'} endian` }];
  if (entry) facts.push({ name: 'Entry', value: `0x${entry.toString(16)}` });
  const nodes = [{ name: 'Header', at: 0, size: wide ? 64 : 52, children: facts }];
  if (segments) nodes.push({ name: 'Program headers', at: segments_at, size: segments * segment_size, value: `${segments} segments` });
  if (!sections || sections_at + sections * section_size > size) return nodes;
  const table = await read(sections_at, sections_at + sections * section_size);
  const headers = Array.from({ length: sections }, (_, i) => {
    const s = reader(table, { big, from: i * section_size });
    const name = s.u32(), type = s.u32();
    word(s); word(s);
    return { name, type, at: word(s), size: word(s) };
  });
  const names = headers[names_index] ? await read(headers[names_index].at, headers[names_index].at + headers[names_index].size) : new Uint8Array(0);
  const listed = headers.map(section => ({ ...section, name: text_from(names, section.name) })).filter(({ type }) => type !== 0);
  for (const { name, type, at, size: length } of listed) {
    // 8: takes no room in the file (.bss)
    const node = { name: name || '(no name)', at, size: type === 8 ? 0 : length, value: type === 8 ? `${length} bytes of zeros, not in the file` : undefined };
    if (name === '.note.gnu.build-id' && length <= 256) node.value = Array.from((await read(at, at + length)).subarray(16), v => v.toString(16).padStart(2, '0')).join('');
    if (name === '.comment' && length <= 4096) node.value = text_from(await read(at, at + length), 0);
    if (name === '.symtab' || name === '.dynsym') node.value = `${Math.floor(length / (wide ? 24 : 16))} symbols`;
    nodes.push(node);
  }
  nodes.push({ name: 'Section headers', at: sections_at, size: sections * section_size, value: `${sections} sections` });
  return nodes;
};

const read_pe = async ({ read }) => {
  const head = await read(0, 4096);
  const at = reader(head, { from: 60 }).u32();
  const r = reader(head, { from: at + 4 });
  const machine = r.u16(), count = r.u16(), date = r.u32();
  r.skip(8);
  const optional = r.u16(), flags = r.u16();
  r.at += optional;
  const nodes = [{ name: 'Header', at, size: 24 + optional, children: [
    { name: 'Kind', value: `${flags & 0x2000 ? 'DLL' : 'program'}, ${{ 0x14c: 'x86', 0x8664: 'x86-64', 0xaa64: 'AArch64' }[machine] ?? machine}` },
    { name: 'Built', at: at + 8, size: 4, value: new Date(date * 1000).toISOString().slice(0, 10) },
  ] }];
  for (let i = 0; i < count && r.left() >= 40; i++) {
    const name = r.text(8);
    r.skip(8);
    const size = r.u32(), from = r.u32();
    r.skip(16);
    nodes.push({ name, at: from, size });
  }
  return nodes;
};

const read_zip = async ({ size, read }) => {
  const from = Math.max(0, size - 66_000);
  const tail = await read(from, size);
  let end = tail.length - 22;
  while (end >= 0 && !(tail[end] === 0x50 && tail[end + 1] === 0x4b && tail[end + 2] === 5 && tail[end + 3] === 6)) end--;
  if (end < 0) throw new Error('Its index, at its end, is missing: the file is cut');
  const r = reader(tail, { from: end + 10 });
  const count = r.u16(), length = r.u32(), at = r.u32();
  if (at === 0xffffffff) throw new Error('ZIP64 archives aren’t read');
  const index = await read(at, at + length);
  const e = reader(index);
  const nodes = [];
  while (nodes.length < Math.min(count, MOST) && e.left() >= 46) {
    e.skip(10);
    const method = e.u16();
    e.skip(4);
    const crc = e.u32(), packed = e.u32(), plain = e.u32(), name = e.u16(), extra = e.u16(), comment = e.u16();
    e.skip(8);
    const local = e.u32();
    const path = utf8.decode(index.subarray(e.at, e.at + name));
    e.skip(name + extra + comment);
    if (path.endsWith('/')) continue;
    nodes.push({ name: path, at: local, size: packed, content: crc, value: method === 0 ? undefined : `${plain} bytes unpacked`, packed: method === 8 ? 'deflate' : method === 0 ? 'stored' : null, local: true });
  }
  return [...nodes, { name: 'Index', at, size: length }];
};

const read_tar = async ({ size, read }) => {
  const nodes = [];
  for (let at = 0; at + 512 <= size && nodes.length < 500;) {
    const header = reader(await read(at, at + 512));
    const name = header.text(100);
    if (!name) break;
    const length = parseInt(header.skip(24).text(12).trim(), 8) || 0;
    nodes.push({ name, at: at + 512, size: length, packed: 'stored' });
    at += 512 + Math.ceil(length / 512) * 512;
  }
  return nodes;
};

const read_ar = async ({ size, read }) => {
  const nodes = [];
  let long_names = '';
  for (let at = 8; at + 60 <= size && nodes.length < 2000;) {
    const header = ascii.decode(await read(at, at + 60));
    let name = header.slice(0, 16).trim();
    const length = parseInt(header.slice(48, 58), 10) || 0;
    if (name === '//') long_names = ascii.decode(await read(at + 60, at + 60 + length));
    else {
      if (/^\/\d+$/.test(name)) name = long_names.slice(Number(name.slice(1))).split('/\n')[0];
      nodes.push({ name: name === '/' ? 'Symbols' : name.replace(/\/$/, ''), at: at + 60, size: length, packed: 'stored' });
    }
    at += 60 + length + length % 2;
  }
  return nodes;
};

const PNG_COLORS = { 0: 'gray', 2: 'RGB', 3: 'palette', 4: 'gray and alpha', 6: 'RGBA' };
const read_png = async ({ size, read }) => {
  const nodes = [];
  for (let at = 8; at + 12 <= size && nodes.length < 2000;) {
    const head = await read(at, at + 64);
    const r = reader(head, { big: true });
    const length = r.u32(), name = r.text(4);
    const node = { name, at, size: length + 12 };
    if (name === 'IHDR') node.value = `${r.u32()}x${r.u32()}, ${r.u8()} bits, ${PNG_COLORS[r.u8()] ?? 'unknown colors'}`;
    if (name === 'tEXt') node.value = ascii.decode(head.subarray(8, Math.min(head.length, 8 + length))).replace('\0', ': ');
    const last = nodes.at(-1);
    // pixels are cut in many chunks
    if (name === 'IDAT' && last?.name === 'IDAT') {
      last.size += node.size;
      last.count = (last.count ?? 1) + 1;
      last.value = `${last.count} chunks of pixels`;
    } else nodes.push(node);
    at += length + 12;
    if (name === 'IEND') {
      if (at < size) nodes.push({ name: 'After the image', at, size: size - at, value: 'Not part of the PNG' });
      break;
    }
  }
  return nodes;
};

const JPEG_NAMES = { 0xc0: 'SOF0 (baseline)', 0xc2: 'SOF2 (progressive)', 0xc4: 'DHT (Huffman tables)', 0xdb: 'DQT (quantization)', 0xda: 'SOS (pixels)', 0xdd: 'DRI', 0xfe: 'Comment' };
const read_jpeg = async ({ size, read }) => {
  const nodes = [];
  for (let at = 2; at + 4 <= size && nodes.length < 500;) {
    const head = await read(at, at + 32);
    if (head[0] !== 0xff) break;
    const marker = head[1], length = (head[2] << 8) | head[3];
    const node = { name: JPEG_NAMES[marker] ?? (marker >= 0xe0 && marker <= 0xef ? `APP${marker - 0xe0}` : `FF${marker.toString(16).toUpperCase()}`), at, size: length + 2 };
    if (marker >= 0xe0 && marker <= 0xef) node.value = text_from(head, 4).replace(/[^\x20-\x7e]/g, '');
    if (marker === 0xc0 || marker === 0xc2) node.value = `${(head[7] << 8) | head[8]}x${(head[5] << 8) | head[6]}, ${head[9]} channels`;
    if (marker === 0xda) { nodes.push({ ...node, size: size - at }); break; }
    nodes.push(node);
    at += length + 2;
  }
  return nodes;
};

const read_riff = async ({ size, read }) => {
  const nodes = [];
  for (let at = 12; at + 8 <= size && nodes.length < 2000;) {
    const r = reader(await read(at, at + 32));
    const name = r.text(4), length = r.u32();
    const node = { name, at, size: length + 8 };
    if (name === 'fmt ') {
      const code = r.u16(), channels = r.u16(), rate = r.u32(), bits = r.skip(6).u16();
      node.value = `${channels} channels, ${rate} Hz, ${bits} bits`;
      const dtype = { '1.8': 'uint8', '1.16': 'int16', '1.32': 'int32', '3.32': 'float32', '3.64': 'float64' }[`${code}.${bits}`];
      if (dtype) nodes.sound = dtype;
    }
    if (name === 'data' && nodes.sound) node.layout = `${nodes.sound} +${at + 8}`;
    nodes.push(node);
    at += 8 + length + length % 2;
  }
  return nodes.slice();
};

const BOXES = new Set(['moov', 'trak', 'mdia', 'minf', 'stbl', 'edts', 'udta', 'moof', 'traf', 'mvex', 'dinf']);
const read_mp4 = async ({ read }, from, to, depth = 0) => {
  const nodes = [];
  for (let at = from; at + 8 <= to && nodes.length < 500;) {
    const r = reader(await read(at, at + 32), { big: true });
    let length = r.u32();
    const name = r.text(4);
    let header = 8;
    if (length === 1) { length = r.u64(); header = 16; }
    if (length === 0) length = to - at;
    if (length < header) break;
    const node = { name, at, size: length };
    if (name === 'ftyp') node.value = r.text(4);
    if (BOXES.has(name) && depth < 8) node.children = await read_mp4({ read }, at + header, Math.min(to, at + length), depth + 1);
    nodes.push(node);
    at += length;
  }
  return nodes;
};

const TENSOR_TYPES = { F64: 'float64', F32: 'float32', F16: 'float16', BF16: 'bfloat16', I64: 'int64', I32: 'int32', I16: 'int16', I8: 'int8', U8: 'uint8', BOOL: 'uint8', U16: 'uint16', U32: 'uint32', U64: 'uint64' };
// two dimensions make an image: weights' rows and columns
const tensor_layout = (dtype, shape, offset) => {
  const [height, width] = shape.length > 1 ? [shape[0], shape.slice(1).reduce((a, b) => a * b, 1)] : [null, null];
  const image = height > 1 && width > 1 && width <= 16384;
  return format_layout({ dtype, big: false, offset, width: image ? width : null, height: image ? height : null, channels: 1 });
};
const read_safetensors = async ({ size, read }) => {
  const length = reader(await read(0, 8)).u64();
  const header = JSON.parse(utf8.decode(await read(8, Math.min(size, 8 + length))));
  const nodes = [{ name: 'Header', at: 0, size: 8 + length, children: Object.entries(header.__metadata__ ?? {}).map(([name, value]) => ({ name, value: String(value) })) }];
  for (const [name, { dtype, shape, data_offsets: [from, to] }] of Object.entries(header).filter(([name]) => name !== '__metadata__').sort((a, b) => a[1].data_offsets[0] - b[1].data_offsets[0]).slice(0, MOST))
    nodes.push({ name, at: 8 + length + from, size: to - from, value: `${dtype} ${shape.join('x') || 'scalar'}`, layout: TENSOR_TYPES[dtype] ? tensor_layout(TENSOR_TYPES[dtype], shape, 8 + length + from) : undefined });
  return nodes;
};

const GGUF_TENSORS = { 0: 'F32', 1: 'F16', 2: 'Q4_0', 3: 'Q4_1', 6: 'Q5_0', 7: 'Q5_1', 8: 'Q8_0', 10: 'Q2_K', 11: 'Q3_K_S', 12: 'Q3_K', 13: 'Q3_K_L', 14: 'Q4_K', 15: 'Q5_K', 16: 'Q5_K_M', 17: 'Q6_K', 24: 'I8', 25: 'I16', 26: 'I32', 27: 'I64', 28: 'F64', 30: 'BF16' };
const read_gguf = async source => {
  // the header has the tokenizer's words: a few MB
  let bytes = await source.read(0, Math.min(source.size, 1 << 20));
  for (;;) {
    try {
      return parse_gguf(bytes, source.size);
    } catch (error) {
      if (!(error instanceof RangeError) || bytes.length >= Math.min(source.size, 64 << 20)) throw error;
      bytes = await source.read(0, Math.min(source.size, bytes.length * 4));
    }
  }
};
const parse_gguf = (bytes, size) => {
  const r = reader(bytes, { from: 4 });
  const version = r.u32(), tensors = r.u64(), pairs = r.u64();
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
  const string = () => {
    const length = r.u64();
    if (length > r.left()) throw new RangeError('More to read');
    return utf8.decode(bytes.subarray(r.at, (r.at += length)));
  };
  const value_of = type => {
    switch (type) {
      case 0: return r.u8();
      case 1: return view.getInt8(r.at++);
      case 2: return r.u16();
      case 3: return view.getInt16((r.at += 2) - 2, true);
      case 4: return r.u32();
      case 5: return view.getInt32((r.at += 4) - 4, true);
      case 6: return view.getFloat32((r.at += 4) - 4, true);
      case 7: return !!r.u8();
      case 8: return string();
      case 10: return r.u64();
      case 11: return Number(view.getBigInt64((r.at += 8) - 8, true));
      case 12: return view.getFloat64((r.at += 8) - 8, true);
      case 9: {
        const inner = r.u32(), length = r.u64();
        for (let i = 0; i < length; i++) value_of(inner);
        return `${length} values`;
      }
      default: throw new Error(`Unknown type ${type}`);
    }
  };
  const settings = [];
  let alignment = 32;
  for (let i = 0; i < pairs; i++) {
    const name = string();
    const value = value_of(r.u32());
    if (name === 'general.alignment') alignment = value;
    settings.push({ name, value: String(value).slice(0, 300) });
  }
  const listed = Array.from({ length: tensors }, () => {
    const name = string();
    const shape = Array.from({ length: r.u32() }, () => r.u64()).reverse();
    return { name, shape, type: r.u32(), offset: r.u64() };
  }).sort((a, b) => a.offset - b.offset);
  const start = Math.ceil(r.at / alignment) * alignment;
  return [
    { name: 'Header', at: 0, size: r.at, value: `version ${version}`, children: settings },
    ...listed.map(({ name, shape, type, offset }, i) => {
      const dtype = GGUF_TENSORS[type] ?? `type ${type}`;
      return { name, at: start + offset, size: (listed[i + 1] ? start + listed[i + 1].offset : size) - start - offset, value: `${dtype} ${shape.join('x')}`, layout: TENSOR_TYPES[dtype] ? tensor_layout(TENSOR_TYPES[dtype], shape, start + offset) : undefined };
    }),
  ];
};

const read_npy = async ({ size, read }) => {
  const head = await read(0, 65536);
  const long = head[6] >= 2;
  const length = reader(head, { from: 8 })[long ? 'u32' : 'u16']() + (long ? 12 : 10);
  const text = ascii.decode(head.subarray(long ? 12 : 10, length));
  const [, order, kind, bytes] = /'descr':\s*'([<>|=]?)([a-z])(\d+)'/.exec(text) ?? [];
  const shape = (/'shape':\s*\(([^)]*)\)/.exec(text)?.[1] ?? '').split(',').map(Number).filter(Boolean);
  const dtype = { u: { 1: 'uint8', 2: 'uint16', 4: 'uint32', 8: 'uint64' }, i: { 1: 'int8', 2: 'int16', 4: 'int32', 8: 'int64' }, f: { 2: 'float16', 4: 'float32', 8: 'float64' }, b: { 1: 'uint8' } }[kind]?.[bytes];
  let layout;
  if (dtype) {
    const [height, width, channels = 1] = shape;
    const fortran = /'fortran_order':\s*True/.test(text);
    const image = shape.length >= 2 && shape.length <= 3 && channels <= 4 && height > 1 && width > 1;
    layout = image && !(fortran && channels > 1)
      ? format_layout({ dtype, big: order === '>', offset: length, width: fortran ? height : width, height: fortran ? width : height, channels, transpose: fortran })
      : format_layout({ dtype, big: order === '>', offset: length });
  }
  return [{ name: 'Header', at: 0, size: length, value: text.trim() }, { name: 'Values', at: length, size: size - length, value: dtype ? `${dtype} ${shape.join('x')}` : undefined, layout }];
};

const WASM = ['Custom', 'Types', 'Imports', 'Functions', 'Tables', 'Memories', 'Globals', 'Exports', 'Start', 'Elements', 'Code', 'Data', 'Data count'];
const read_wasm = async ({ size, read }) => {
  const nodes = [];
  for (let at = 8; at < size && nodes.length < 1000;) {
    const head = await read(at, at + 64);
    let length = 0, shift = 0, i = 1;
    do { length += (head[i] & 127) * 2 ** shift; shift += 7; } while (head[i++] & 128);
    const id = head[0];
    nodes.push({ name: id === 0 ? `Custom: ${ascii.decode(head.subarray(i + 1, i + 1 + head[i]))}` : WASM[id] ?? `Section ${id}`, at, size: length + i });
    at += length + i;
  }
  return nodes;
};

const read_gzip = async ({ size, read }) => {
  const head = await read(0, 512), tail = await read(size - 4, size);
  const r = reader(head, { from: 3 });
  const flags = r.u8(), date = r.u32();
  r.skip(2);
  if (flags & 4) r.skip(r.u16());
  return [{ name: flags & 8 ? text_from(head, r.at) : 'Content', at: 0, size, value: `${reader(tail).u32()} bytes unpacked${date ? `, from ${new Date(date * 1000).toISOString().slice(0, 16).replace('T', ' ')}` : ''}`, packed: 'gzip' }];
};

const read_bmp = async ({ size, read }) => {
  const r = reader(await read(0, 64), { from: 10 });
  const at = r.u32(), header = r.u32(), width = r.u32(), height = r.u32() | 0;
  const bits = r.skip(2).u16(), compression = r.u32();
  const channels = bits / 8;
  const plain = (compression === 0 || compression === 3) && [1, 3, 4].includes(channels);
  return [{ name: 'Header', at: 0, size: 14 + header, value: `${width}x${Math.abs(height)}, ${bits} bits` }, {
    name: 'Pixels', at, size: size - at,
    layout: plain ? format_layout({ dtype: 'uint8', offset: at, width, height: Math.abs(height), channels, colors: { 3: 'bgr', 4: 'bgra' }[channels] ?? null, stride: Math.ceil(width * channels / 4) * 4 === width * channels ? null : Math.ceil(width * channels / 4) * 4, flip: height > 0 }) : undefined,
  }];
};

const read_sqlite = async ({ read }) => {
  const r = reader(await read(0, 100), { big: true, from: 16 });
  const page = r.u16(), pages = r.skip(10).u32(), version = reader(await read(96, 100), { big: true }).u32();
  return [{ name: 'Header', at: 0, size: 100, value: `${pages} pages of ${page === 1 ? 65536 : page} bytes, written by SQLite ${Math.floor(version / 1e6)}.${Math.floor(version / 1000) % 1000}.${version % 1000}` }];
};

const READERS = {
  ELF: read_elf, 'Windows program (PE)': read_pe, ZIP: read_zip, tar: read_tar, 'Static library (ar)': read_ar, PNG: read_png, JPEG: read_jpeg,
  WAV: read_riff, AVI: read_riff, WebP: read_riff, MP4: source => read_mp4(source, 0, source.size), 'safetensors model': read_safetensors, 'GGUF model': read_gguf,
  'NumPy array': read_npy, WebAssembly: read_wasm, gzip: read_gzip, BMP: read_bmp, 'SQLite database': read_sqlite,
};
export const has_structure = format => !!READERS[format?.name];

/** The tree of what's in a file, null for formats we don't read. source: { size, read(from, to) } */
export const read_structure = async (source, format) => {
  const nodes = await READERS[format?.name]?.(source);
  if (!nodes) return null;
  // an address past the end is a file that was cut: say it, don't show other bytes
  const check = list => list.map(node => ({ ...node, ...(node.at + node.size > source.size ? { cut: true } : {}), ...(node.children ? { children: check(node.children) } : {}) }));
  return check(nodes);
};

/** The bytes of an entry, unpacked. most: a small file can unpack to gigabytes */
export const unpack_node = async (source, node, most = 256 * 1024 * 1024) => {
  let { at } = node;
  if (node.local) {
    // the entry's own header, before its bytes
    const r = reader(await source.read(at, at + 30), { from: 26 });
    at += 30 + r.u16() + r.u16();
  }
  const bytes = await source.read(at, at + node.size);
  if (node.packed === 'stored') return bytes.slice();
  const unpacked = new Blob([bytes]).stream().pipeThrough(new DecompressionStream(node.packed === 'gzip' ? 'gzip' : 'deflate-raw')).getReader();
  const chunks = [];
  let length = 0;
  for (;;) {
    const { done, value } = await unpacked.read();
    if (done) break;
    length += value.length;
    if (length > most) {
      await unpacked.cancel();
      throw new Error(`It unpacks to more than ${Math.round(most / 1e6)} MB`);
    }
    chunks.push(value);
  }
  const whole = new Uint8Array(length);
  let done = 0;
  for (const chunk of chunks) { whole.set(chunk, done); done += chunk.length; }
  return whole;
};

/**
 * What changed between two trees, by name: the first's nodes, then those only the second has, each with
 * change: 'added' | 'removed' | 'changed' | 'same' | null (we don't know: the bytes weren't compared), and `was`, its counterpart.
 * same_bytes(node, was) => true | false | null
 */
export const compare_structures = (first, second, same_bytes) => {
  const by_name = nodes => {
    const names = new Map(), seen = new Map();
    for (const node of nodes) {
      const n = (seen.get(node.name) ?? 0) + 1;
      seen.set(node.name, n);
      names.set(`${node.name}\0${n}`, node);
    }
    return names;
  };
  const [ours, theirs] = [by_name(first), by_name(second)];
  const compared = [...ours].map(([name, node]) => {
    const was = theirs.get(name);
    if (!was) return { ...node, change: 'added' };
    const children = node.children || was.children ? compare_structures(node.children ?? [], was.children ?? [], same_bytes) : undefined;
    const same = node.at === undefined ? node.value === was.value : node.size !== was.size || node.content !== was.content || node.value !== was.value ? false : node.content !== undefined ? true : same_bytes(node, was);
    return { ...node, was, children, change: children?.some(({ change }) => change && change !== 'same') ? 'changed' : same === null ? null : same ? 'same' : 'changed' };
  });
  for (const [name, node] of theirs) if (!ours.has(name)) compared.push({ ...node, change: 'removed', was: node });
  return compared;
};
