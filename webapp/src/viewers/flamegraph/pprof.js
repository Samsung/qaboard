// pprof profiles (Go, and many other profilers): the parts of its protobuf we need, decoded like read_pprof in
// qaboard/flamegraphs.py, on the same fixtures. https://github.com/google/pprof/blob/main/proto/profile.proto
//   Profile: 1 sample_type (ValueType), 2 sample, 4 location, 5 function, 6 string_table, 3 mapping, 14 default_sample_type
//   ValueType: 1 type, 2 unit (indexes in string_table)    Sample: 1 location_id (packed), 2 value (packed)
//   Location: 1 id, 2 mapping_id, 3 address, 4 line        Line: 1 function_id
//   Function: 1 id, 2 name                                 Mapping: 1 id, 5 filename
import { childNamed, newNode, sumValues } from './profile';

// Walks a message's fields: read(field number, value). The value of length-delimited fields is a Reader of their bytes,
// the others' are numbers, or BigInts beyond 2^53 (addresses of the kernel, ids that are hashes)
class Reader {
  constructor(bytes, start = 0, end = bytes.length) {
    this.bytes = bytes;
    this.at = start;
    this.end = end;
  }

  varint() {
    let result = 0;
    let factor = 1;
    const start = this.at;
    for (let i = 0; i < 10; i++) {
      if (this.at >= this.end) throw new Error('the pprof profile is cut short');
      const byte = this.bytes[this.at++];
      result += (byte & 0x7f) * factor;
      if (byte < 0x80) return result <= Number.MAX_SAFE_INTEGER ? result : this.large(start);
      factor *= 128;
    }
    throw new Error('not a pprof profile');
  }

  large(start) {
    let result = 0n;
    for (let i = this.at - 1; i >= start; i--) result = (result << 7n) | BigInt(this.bytes[i] & 0x7f);
    return BigInt.asUintN(64, result);
  }

  fixed(size) {
    let result = 0n;
    if (this.at + size > this.end) throw new Error('the pprof profile is cut short');
    for (let i = size - 1; i >= 0; i--) result = (result << 8n) | BigInt(this.bytes[this.at + i]);
    this.at += size;
    return result <= Number.MAX_SAFE_INTEGER ? Number(result) : result;
  }

  fields(read) {
    while (this.at < this.end) {
      const key = Number(this.varint());
      const wire = key % 8;
      const number = Math.floor(key / 8);
      if (wire === 0) read(number, this.varint());
      else if (wire === 1) read(number, this.fixed(8));
      else if (wire === 5) read(number, this.fixed(4));
      else if (wire === 2) {
        const end = Number(this.varint()) + this.at;
        if (end > this.end) throw new Error('the pprof profile is cut short');
        read(number, new Reader(this.bytes, this.at, end));
        this.at = end;
      } else throw new Error(`not a pprof profile: wire type ${wire} at byte ${this.at}`);
    }
  }

  // {field number: its last value}
  message() {
    const values = {};
    this.fields((number, value) => { values[number] = value; });
    return values;
  }

  text() {
    return new TextDecoder().decode(this.bytes.subarray(this.at, this.end));
  }
}

// A repeated integer field: packed (length-delimited) or not
const addInts = (into, value) => {
  if (!(value instanceof Reader)) into.push(value);
  else while (value.at < value.end) into.push(value.varint());
};
// int64: negative ones are written as unsigned
const signed = value => (typeof value === 'bigint' ? Number(BigInt.asIntN(64, value)) : value);

// Frames are function names, inlined functions included; locations without symbols show their module (`[libc.so.6]`) or
// address. Profiles have several values per sample (Go's: samples and cpu; alloc_objects, alloc_space, inuse_objects and
// inuse_space): we show the profile's default_sample_type, else the last, like `go tool pprof`.
export const parsePprof = bytes => {
  const strings = [];
  const sample_types = [];
  const samples = [];
  const locations = new Map(); // id -> { mapping, address, functions (innermost first) }
  const functions = new Map(); // id -> name
  const mappings = new Map();  // id -> filename
  let default_type = 0;
  new Reader(bytes).fields((number, value) => {
    // the messages are fields 1 to 6
    if (number <= 6 && !(value instanceof Reader)) throw new Error('not a pprof profile');
    if (number === 6) strings.push(value.text());
    else if (number === 1) sample_types.push(value.message());
    else if (number === 2) {
      const sample = { locations: [], values: [] };
      value.fields((n, v) => {
        if (n === 1) addInts(sample.locations, v);
        else if (n === 2) addInts(sample.values, v);
      });
      samples.push(sample);
    } else if (number === 4) {
      const location = { mapping: 0, address: 0, functions: [] };
      let id = 0;
      value.fields((n, v) => {
        if (n === 1) id = v;
        else if (n === 2) location.mapping = v;
        else if (n === 3) location.address = v;
        else if (n === 4) location.functions.push(v.message()[1] ?? 0);
      });
      locations.set(id, location);
    } else if (number === 5) {
      const { 1: id = 0, 2: name = 0 } = value.message();
      functions.set(id, name);
    } else if (number === 3) {
      const { 1: id = 0, 5: filename = 0 } = value.message();
      mappings.set(id, filename);
    } else if (number === 14) default_type = value;
  });

  if (!sample_types.length) throw new Error('not a pprof profile: no sample types');
  const string = index => strings[index] ?? '';
  const names = sample_types.map(type => string(type[1] ?? 0));
  const by_default = default_type ? names.indexOf(string(default_type)) : -1;
  const index = by_default >= 0 ? by_default : names.length - 1;
  let unit = string(sample_types[index][2] ?? 0);
  if (unit === 'count') unit = names[index];

  const cache = new Map();
  const framesOf = id => {
    let frames = cache.get(id);
    if (!frames) {
      const { mapping, address, functions: ids } = locations.get(id) ?? { mapping: 0, address: 0, functions: [] };
      // outermost first: a location lists the inlined functions first, the function they're inlined in last
      frames = ids.map(f => string(functions.get(f) ?? 0).replaceAll(';', ':')).filter(Boolean).reverse();
      if (!frames.length) {
        const module = string(mappings.get(mapping) ?? 0).split('/').pop();
        frames = [module ? `[${module}]` : `0x${address.toString(16)}`];
      }
      cache.set(id, frames);
    }
    return frames;
  };

  const root = newNode('all');
  for (const { locations: ids, values } of samples) {
    const value = signed(values[index] ?? 0);
    if (!value) continue;
    let node = root;
    for (let i = ids.length - 1; i >= 0; i--)
      for (const frame of framesOf(ids[i])) node = childNamed(node, frame);
    node.self += value;
  }
  sumValues(root);
  return { format: 'pprof', unit: unit || 'samples', profiles: [{ name: names[index] || 'all', tree: root }] };
};
