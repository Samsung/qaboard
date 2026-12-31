// Python answers the same on the same files (qaboard/binary.py, qaboard/binary_diff.py): tests/test_binary.py.
// To change what's expected: tests/fixtures/binary/make.py
import fs from 'node:fs';
import path from 'node:path';

import { align, regions_of } from '../diff';
import { explain } from '../explain';
import { guess_contents } from '../guess';
import { format_layout, frame_bytes, parse_layout, read_frame } from '../layout';
import { SIGNATURES } from '../signatures';
import { HEAD, TAIL, window_of } from '../source';
import { format_struct, parse_struct, proposed_struct } from '../struct';

const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures/binary');
const json = name => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8'));
const read = name => new Uint8Array(fs.readFileSync(path.join(folder, name)));

it('has the same signatures', () => {
  expect(SIGNATURES.map(row => row.slice(0, 4))).toEqual(json('signatures.json'));
});

const layouts = json('layouts.json');
it.each(layouts.read)('reads the layout %s', (text, written) => {
  const layout = parse_layout(text);
  expect(format_layout(layout)).toBe(written);
  expect(parse_layout(written)).toEqual(layout);
});
it.each(layouts.read.filter(([, , size]) => size))('reads images of %s', (text, _written, size) => {
  const layout = parse_layout(text);
  expect(frame_bytes(layout)).toBe(size);
  const { width, height } = read_frame(new Uint8Array(size), layout);
  expect([width, height]).toEqual(layout.transpose ? [layout.height, layout.width] : [layout.width, layout.height]);
});
it.each(layouts.refused)('refuses the layout “%s”', (text, why) => {
  expect(() => parse_layout(text)).toThrow(why);
});

const structs = json('structs.json');
it.each(structs.read)('reads the struct %s', (text, size, fields) => {
  const struct = parse_struct(text);
  expect(struct.size).toBe(size);
  expect(struct.fields.map(({ name, type, offset, count }) => [name, type, offset, count])).toEqual(fields);
  expect(parse_struct(format_struct(struct)).fields).toEqual(struct.fields);
});
it.each(structs.inferred)('proposes a struct for %s', (name, stride, text) => expect(proposed_struct(read(name), stride)).toBe(text));
it.each(structs.refused)('refuses the struct “%s”', (text, why) => {
  expect(() => parse_struct(text)).toThrow(why);
});

it.each(Object.entries(json('guess.json')))('guesses what %s is', (name, { kind, layout, stride }) => {
  const bytes = read(name);
  const [a, b] = window_of(bytes.length);
  const { guesses: [best] } = guess_contents({ head: bytes.subarray(0, HEAD), window: bytes.subarray(a, b), from: a, tail: bytes.subarray(-TAIL), size: bytes.length, path: name.includes('64x48') ? name : 'file.bin' });
  expect(best.kind).toBe(kind);
  expect(best.text).toBe(layout ?? (stride ? `every ${stride} bytes` : undefined));
  expect(best.stride).toBe(stride);
});

it.each(json('compare.json').map(entry => [entry.name, entry]))('says what changed: %s', (name, { layout, struct, kind, text, details }) => {
  const [a, b] = [read(`${name}.new.bin`), read(`${name}.reference.bin`)];
  const alignment = align(a, b);
  const explained = explain(a, b, { alignment, found: regions_of(a, b, alignment.parts), layout: layout ? parse_layout(layout) : null, records: struct ? { struct: parse_struct(struct), skip: 0 } : null });
  expect([explained.kind, explained.text]).toEqual([kind, text]);
  expect(explained.details).toEqual(expect.arrayContaining(details));
});
