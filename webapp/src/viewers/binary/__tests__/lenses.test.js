// What the lenses show, without drawing it: texts, a file's structure, searches, rows of bytes, the map
import { Blob as NodeBlob } from 'node:buffer';
import { zipSync, gzipSync, strToU8 } from 'fflate';

import { hex_rows } from '../hexrows';
import { hilbert, hilbert_at } from '../map';
import { find_next, pattern_of } from '../search';
import { identify } from '../signatures';
import { bytes_source, ranged_source } from '../source';
import { compare_strings, strings_of } from '../strings';
import { proposed_struct } from '../struct';
import { compare_structures, read_structure, unpack_node } from '../structure';

const bytes = (...parts) => Uint8Array.from(parts.flatMap(part => (typeof part === 'string' ? [...strToU8(part)] : part)));

// jsdom's has no stream()
beforeAll(() => vi.stubGlobal('Blob', NodeBlob));
afterAll(() => vi.unstubAllGlobals());

describe('texts', () => {
  const texts = (...parts) => strings_of([{ from: 0, bytes: bytes(...parts) }]).strings;
  it('are found, in ASCII and UTF-16, with their address', () => {
    expect(texts([0, 1], 'hello', [0, 2], 'abc', [0], 'world!')).toEqual([{ at: 2, text: 'hello', wide: false }, { at: 13, text: 'world!', wide: false }]);
    expect(texts([1], [...'version'].flatMap(c => [c.charCodeAt(0), 0]), [9, 9, 200])).toEqual([{ at: 1, text: 'version', wide: true }]);
    expect(strings_of([{ from: 0, bytes: bytes('aaaaa', [0], 'bbbbb', [0], 'ccccc') }], { most: 2 })).toMatchObject({ strings: [{ text: 'aaaaa' }, { text: 'bbbbb' }], more: true });
  });
  it('are compared, wherever they moved', () => {
    const changes = compare_strings(texts('v1.2.4', [0], 'same!', [0], 'twice', [0], 'twice'), texts('same!', [0], 'v1.2.3', [0], 'twice')).map(({ text, change }) => [text, change]);
    expect(changes).toEqual([['v1.2.4', 'added'], ['v1.2.3', 'removed'], ['same!', null], ['twice', null], ['twice', 'added']]);
  });
});

describe('looking for bytes', () => {
  it.each([
    ['de ad ?? ef', [0xde, 0xad, null, 0xef], 'bytes'], ['0x1F', [0x1f], 'bytes'], ['"de ad"', [...strToU8('de ad')], 'text'], ['beef', [...strToU8('beef')], 'text'],
    ['uint16be 640', [2, 128], 'uint16be'], ['float32 1.5', [0, 0, 0xc0, 0x3f], 'float32'], ['hello world', [...strToU8('hello world')], 'text'],
  ])('%s', (text, wanted, as) => expect(pattern_of(text)).toEqual({ bytes: wanted, as }));

  it('goes on after the end, back, and stops before it reads a large file whole', async () => {
    const source = bytes_source(bytes('..ab....ab..'));
    const pattern = pattern_of('"ab"').bytes;
    expect(await find_next(source, pattern, 0)).toEqual({ at: 2 });
    expect(await find_next(source, pattern, 2)).toEqual({ at: 8 });
    expect(await find_next(source, pattern, 8)).toEqual({ at: 2 });
    expect(await find_next(source, pattern, 8, { back: true })).toEqual({ at: 2 });
    expect(await find_next(source, pattern, 2, { back: true })).toEqual({ at: 8 });
    expect(await find_next(source, pattern_of('zz').bytes, 0)).toEqual({ at: null });
    const read = vi.fn(async (from, to) => new Uint8Array(to - from));
    expect(await find_next(ranged_source({ size: 1e10, fetch_range: read }), pattern, 0, { most: 5e6 })).toMatchObject({ at: null, stopped: true });
    expect(read.mock.calls.reduce((sum, [from, to]) => sum + to - from, 0)).toBeLessThan(6e6);
  });
});

it('rows of bytes keep both files aligned', () => {
  const rows = hex_rows([{ kind: 'same', first: 0, second: 0, length: 20 }, { kind: 'added', first: 20, length: 3 }, { kind: 'same', first: 23, second: 20, length: 40 }]);
  const all = Array.from({ length: rows.count }, (_, i) => rows.row(i));
  expect(all.reduce((sum, { length }) => sum + length, 0)).toBe(63);
  expect(all[2]).toEqual({ kind: 'added', first: 20, second: null, length: 3, skip: 4 });
  for (const address of [0, 19, 21, 23, 62]) {
    const { first, length } = rows.row(rows.index_of(address));
    expect(address >= first && address < first + length).toBe(true);
  }
  expect(rows.row(rows.count)).toBeNull();
});

it("the map's neighbours are neighbours in the file", () => {
  for (let d = 0; d < 255; d++) {
    const [[x, y], [u, v]] = [hilbert(16, d), hilbert(16, d + 1)];
    expect(Math.abs(x - u) + Math.abs(y - v)).toBe(1);
    expect(hilbert_at(16, x, y)).toBe(d);
  }
});

it('proposes a struct for records', () => {
  const view = new DataView(new ArrayBuffer(16 * 500));
  for (let i = 0; i < 500; i++) {
    view.setFloat32(i * 16, Math.sin(i / 9), true);
    view.setFloat32(i * 16 + 4, Math.cos(i / 9) * 30, true);
    view.setInt32(i * 16 + 8, i * 7, true);
    new Uint8Array(view.buffer).set(strToU8(['car ', 'bike', 'bus '][i % 3]), i * 16 + 12);
  }
  expect(proposed_struct(new Uint8Array(view.buffer), 16)).toBe('struct {\n  float f1;\n  float f2;\n  int32_t i1;\n  char text1[4];\n}');
});

describe("a file's structure", () => {
  const structure = async content => {
    const source = bytes_source(content);
    return { source, nodes: await read_structure(source, identify(content)) };
  };
  const zip = files => zipSync(Object.fromEntries(Object.entries(files).map(([name, text]) => [name, Uint8Array.from(strToU8(text))])), { mtime: new Date(2020, 1, 1) });

  it('of archives: their files, which changed, and what is in them', async () => {
    const [a, b] = await Promise.all([structure(zip({ 'same.txt': 'same', 'model.bin': 'new weights', 'added.txt': '1' })), structure(zip({ 'same.txt': 'same', 'model.bin': 'old weights', 'gone.txt': '2' }))]);
    const names = a.nodes.map(({ name }) => name);
    expect(names).toEqual(expect.arrayContaining(['same.txt', 'model.bin', 'added.txt']));
    const node = a.nodes.find(({ name }) => name === 'model.bin');
    expect(new TextDecoder().decode(await unpack_node(a.source, node))).toBe('new weights');
    const compared = compare_structures(a.nodes, b.nodes, () => false);
    const change_of = name => compared.find(row => (row.name ?? row.first?.name ?? row.second?.name) === name)?.change ?? null;
    expect(change_of('added.txt')).toBe('added');
    expect(change_of('gone.txt')).toBe('removed');
  });

  it('of gzip files', async () => {
    const { source, nodes } = await structure(gzipSync(strToU8('hello hello hello')));
    expect(new TextDecoder().decode(await unpack_node(source, nodes[0]))).toBe('hello hello hello');
  });

  it('of models: their tensors, that open as numbers', async () => {
    const header = strToU8(JSON.stringify({ 'layer.weight': { dtype: 'F32', shape: [4, 8], data_offsets: [0, 128] } }));
    const { nodes } = await structure(Uint8Array.from([...new Uint8Array(BigUint64Array.of(BigInt(header.length)).buffer), ...header, ...new Uint8Array(128)]));
    expect(nodes.find(({ name }) => name === 'layer.weight')).toMatchObject({ at: 8 + header.length, size: 128, layout: expect.stringContaining('float32 8x4') });
  });

  it.each(['ELF', 'ZIP', 'PNG', 'RIFF', 'tar', 'SQLite', 'WebAssembly', 'NumPy array'])('of files cut or corrupt, without a crash: %s', async name => {
    const starts = { ELF: [127, 69, 76, 70, 2, 1], ZIP: [80, 75, 3, 4], PNG: [137, 80, 78, 71, 13, 10, 26, 10], RIFF: [82, 73, 70, 70], SQLite: [...strToU8('SQLite format 3\0')], WebAssembly: [0, 97, 115, 109], 'NumPy array': [147, ...strToU8('NUMPY')] }[name] ?? [];
    for (const filler of [0, 255, 77]) {
      const content = new Uint8Array(600).fill(filler);
      content.set(starts);
      if (name === 'tar') content.set(strToU8('ustar'), 257);
      const result = await structure(content).catch(error => error);
      // an error in words, or rows
      expect(result instanceof TypeError || result instanceof ReferenceError).toBe(false);
    }
  });
});
