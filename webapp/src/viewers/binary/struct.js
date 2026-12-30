// Arrays of C structs, as a table. People paste the struct from their code; without it, we propose one from the bytes.
import { DTYPES, LayoutError, as_layout, read_numbers, read_one } from './layout';
import { sensible_share } from './guess';

const C_TYPES = {
  uint8_t: 'uint8', int8_t: 'int8', uint16_t: 'uint16', int16_t: 'int16', uint32_t: 'uint32', int32_t: 'int32', uint64_t: 'uint64', int64_t: 'int64',
  bool: 'uint8', _bool: 'uint8', char: 'char', 'unsigned char': 'uint8', 'signed char': 'int8', 'unsigned short': 'uint16', 'unsigned int': 'uint32', unsigned: 'uint32',
  'long long': 'int64', 'unsigned long long': 'uint64', long: 'int64', 'unsigned long': 'uint64', size_t: 'uint64', 'long double': null, _float16: 'float16',
};
const type_of = words => {
  const name = words.join(' ').toLowerCase();
  if (name in C_TYPES) return C_TYPES[name];
  if (words.length > 1) return undefined;
  const layout = as_layout(name);
  return layout && !layout.width && !DTYPES[layout.dtype].packed ? layout.dtype : undefined;
};
const size_of = type => (type === 'char' ? 1 : DTYPES[type].size);
export const field_size = ({ type, count }) => size_of(type) * count;

/**
 * `struct Point { float x, y; uint8_t id[4]; };`, or only its fields. Fields are aligned like compilers do, unless it says packed.
 * => { fields: [{ name, type, offset, count }], size, packed }. Throws a LayoutError that says what isn't understood
 */
export const parse_struct = text => {
  const code = String(text).replace(/\/\*[^]*?\*\//g, ' ').replace(/\/\/.*$/gm, ' ').replace(/#pragma\s+pack.*$/gm, ' packed ');
  const packed = /\bpacked\b|__packed/.test(code);
  const body = /\{([^]*)\}/.exec(code)?.[1] ?? code.replace(/\bpacked\b/g, ' ');
  if (/[{}]/.test(body)) throw new LayoutError('Structs inside structs aren’t read: write their fields in the outer one');
  const fields = [];
  let offset = 0, alignment = 1;
  for (const statement of body.split(';').map(s => s.trim()).filter(Boolean)) {
    if (statement.includes(':')) throw new LayoutError(`“${statement}”: bit fields aren't read. Use the whole number they are in`);
    if (statement.includes('*')) throw new LayoutError(`“${statement}”: a pointer saved to a file means nothing. Use uint64_t to skip it`);
    const [, before, names] = /^((?:[A-Za-z_]\w*\s+)*?[A-Za-z_]\w*)\s+([A-Za-z_]\w*\s*(?:\[[^\]]*\]\s*)*(?:,.*)?)$/.exec(statement.replace(/\b(?:const|volatile|struct|std::)\s*/g, '')) ?? [];
    if (!before) throw new LayoutError(`“${statement}” isn't a type and a name, like float x`);
    const type = type_of(before.split(/\s+/));
    if (!type) throw new LayoutError(`“${before}” isn't a type we know. For enums use int32_t`);
    for (const declared of names.split(',')) {
      const [, name, sizes] = /^\s*([A-Za-z_]\w*)\s*((?:\[[^\]]*\]\s*)*)$/.exec(declared) ?? [];
      if (!name) throw new LayoutError(`“${declared.trim()}” isn't a name`);
      const count = [...sizes.matchAll(/\[([^\]]*)\]/g)].reduce((product, [, n]) => product * Number(n), 1);
      if (!Number.isInteger(count) || count < 1) throw new LayoutError(`“${declared.trim()}”: its size must be a number`);
      const size = size_of(type);
      if (!packed) {
        offset = Math.ceil(offset / size) * size;
        alignment = Math.max(alignment, size);
      }
      fields.push({ name, type, offset, count });
      offset += size * count;
    }
  }
  if (!fields.length) throw new LayoutError('Write the struct’s fields, like float x, y; uint32_t id;');
  const size = Math.ceil(offset / alignment) * alignment;
  if (size > 65536) throw new LayoutError('Structs of at most 64 KB');
  return { fields, size, packed };
};

export const format_struct = ({ fields, packed }) => `${packed ? 'packed ' : ''}struct {\n${fields.map(({ name, type, count }) => `  ${type === 'char' || type.startsWith('float') ? { float32: 'float', float64: 'double' }[type] ?? type : `${type}_t`} ${name}${count > 1 ? `[${count}]` : ''};`).join('\n')}\n}`;

/** The struct we propose for records of `stride` bytes, as text people can edit. bytes: from the start of a record */
export const proposed_struct = (bytes, stride) => {
  const inferred = infer_struct(bytes, stride);
  const text = format_struct(inferred);
  try {
    if (parse_struct(text).size === stride) return text;
  } catch { /* packed says it all */ }
  return format_struct({ ...inferred, packed: true });
};

const ascii = new TextDecoder('latin1');
/** A field of the struct at `at`: a number, an array of them, or a text. null past the end */
export const read_field = (bytes, at, { type, offset, count }, big = false) => {
  const from = at + offset;
  if (from + size_of(type) * count > bytes.length) return null;
  if (type === 'char') return ascii.decode(bytes.subarray(from, from + count)).replace(/\0[^]*$/, '');
  if (count === 1) return read_one(bytes, from, type, big);
  return Array.from({ length: count }, (_, i) => read_one(bytes, from + i * size_of(type), type, big));
};

const column_of = (bytes, stride, at, dtype) => {
  const { size } = DTYPES[dtype];
  const rows = Math.min(2000, Math.floor((bytes.length - at - size) / stride) + 1);
  const picked = new Uint8Array(rows * size);
  for (let i = 0; i < rows; i++) picked.set(bytes.subarray(at + i * stride, at + i * stride + size), i * size);
  return read_numbers(picked, dtype);
};
const varies = values => values.some(value => value !== values[0]);
const all = (values, test) => values.every(test);

/** A struct of `stride` bytes that makes sense of an array of them. bytes: from the start of a struct */
export const infer_struct = (bytes, stride) => {
  const fields = [];
  const counts = {};
  const add = (type, name, offset, count = 1) => {
    counts[name] = (counts[name] ?? 0) + 1;
    fields.push({ type, name: `${name}${counts[name]}`, offset, count });
  };
  for (let at = 0; at < stride;) {
    const left = stride - at;
    if (at % 8 === 0 && left >= 8) {
      const doubles = column_of(bytes, stride, at, 'float64');
      // two floats also make a double that isn't absurd. The low half of a double isn't a float that makes sense
      const halves = [0, 4].map(k => column_of(bytes, stride, at + k, 'float32'));
      const are_floats = varies(halves[0]) && halves.every(half => sensible_share(half, 'float32') > 0.98);
      // nor does it count: its last digits are noise, or zeros
      const [low, high] = [0, 3].map(k => column_of(bytes, stride, at + k, 'uint8'));
      const are_ints = varies(low) && !varies(high);
      if (varies(doubles) && !are_floats && !are_ints && sensible_share(doubles, 'float64') > 0.98) { add('float64', 'd', at); at += 8; continue; }
      const longs = column_of(bytes, stride, at, 'uint64');
      // times: large, growing
      if (all(longs, (v, i) => v > 2 ** 33 && v < 2 ** 62 && (i === 0 || v >= longs[i - 1]))) { add('uint64', 'time', at); at += 8; continue; }
    }
    if (at % 4 === 0 && left >= 4) {
      const floats = column_of(bytes, stride, at, 'float32');
      if (varies(floats) && sensible_share(floats, 'float32') > 0.98) { add('float32', 'f', at); at += 4; continue; }
      const ints = column_of(bytes, stride, at, 'int32');
      const small = [0, 1, 2, 3].map(k => column_of(bytes, stride, at + k, 'uint8'));
      // two 16-bit numbers also make a 32-bit one: but its low half would take all the values
      const halves_apart = varies(small[2]) && column_of(bytes, stride, at, 'uint16').every(v => v < 32768);
      if (!varies(small[3]) && [0, 255].includes(small[3][0]) && !halves_apart && (!varies(small[2]) || Math.abs(ints[0]) > 65535)) { add('int32', 'i', at); at += 4; continue; }
    }
    if (at % 2 === 0 && left >= 2) {
      const [low, high] = [0, 1].map(k => column_of(bytes, stride, at + k, 'uint8'));
      const spread = values => new Set(values).size;
      if (spread(low) > 2 * spread(high)) { add('uint16', 'n', at); at += 2; continue; }
    }
    add('uint8', 'b', at);
    at++;
  }
  // bytes in a row: an array of them, or a text
  const merged = [];
  for (const field of fields) {
    const last = merged.at(-1);
    if (field.type === 'uint8' && last?.type === 'uint8') last.count++;
    else merged.push({ ...field });
  }
  const seen = {};
  return {
    size: stride,
    packed: false,
    fields: merged.map(field => {
      const texts = field.type === 'uint8' && field.count >= 4 && Array.from({ length: Math.min(200, Math.floor(bytes.length / stride)) }, (_, i) => bytes.subarray(i * stride + field.offset, i * stride + field.offset + field.count));
      const is_text = texts && texts.every(text => text.every(v => v === 0 || (v >= 32 && v < 127))) && texts.some(text => text[0] !== 0);
      const [type, name] = is_text ? ['char', 'text'] : [field.type, field.name.replace(/\d+$/, '')];
      seen[name] = (seen[name] ?? 0) + 1;
      return { ...field, type, name: `${name}${seen[name]}` };
    }),
  };
};
