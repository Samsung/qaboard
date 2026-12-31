// Where the viewer reads bytes from: a file people chose, a URL that answers ranges, an MCP tool. Files can have gigabytes:
// nothing here reads one whole unless it's asked to, and what was read is remembered.
//   { size, read(from, to) => Promise<Uint8Array>, peek(from, to) => Uint8Array | null, whole, received }
// whole: all the bytes, once they are here. received: how many bytes came, for people to know.

const BLOCK = 32 * 1024;
const KEPT = 128 * 1024 * 1024;
// a few requests at once, no larger than this
const LARGEST_REQUEST = 8 * 1024 * 1024;

/** All the bytes, already here */
export const bytes_source = bytes => ({
  size: bytes.length,
  whole: bytes,
  received: 0,
  read: async (from, to) => bytes.subarray(Math.max(0, from), Math.min(bytes.length, to)),
  peek: (from, to) => bytes.subarray(Math.max(0, from), Math.min(bytes.length, to)),
  read_whole: async () => bytes,
});

/**
 * A file read in parts. fetch_range(from, to, signal): the bytes from `from` to `to` (excluded).
 * fetch_whole(on_progress, signal): all of it in one go, when there is a better way than in parts.
 * start: its first bytes, if we already have them. largest_request: the most bytes to ask for at once.
 * largest_whole: what people may read whole, less than LARGEST_WHOLE where requests are slow
 */
export const ranged_source = ({ size, fetch_range, fetch_whole, start, largest_request = LARGEST_REQUEST, largest_whole }) => {
  // by block number: its bytes, the last used at the end
  const blocks = new Map();
  const coming = new Map();
  let kept = 0;
  const listeners = new Set();
  const source = {
    size,
    largest_whole,
    whole: null,
    received: start?.length ?? 0,
    subscribe: listener => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
  const changed = () => listeners.forEach(listener => listener());
  const keep = (index, bytes) => {
    if (blocks.has(index)) return;
    blocks.set(index, bytes);
    kept += bytes.length;
    for (const [oldest, { length }] of blocks) {
      if (kept <= KEPT) break;
      blocks.delete(oldest);
      kept -= length;
    }
  };
  // whole blocks only, but the last of the file
  const store = (from, bytes) => {
    for (let index = Math.ceil(from / BLOCK); index * BLOCK < size; index++) {
      const [a, b] = [index * BLOCK, Math.min(size, (index + 1) * BLOCK)];
      if (b > from + bytes.length) break;
      keep(index, bytes.slice(a - from, b - from));
    }
  };
  if (start) store(0, start);

  const load = async (first, last) => {
    const [from, to] = [first * BLOCK, Math.min(size, (last + 1) * BLOCK)];
    const bytes = await fetch_range(from, to);
    source.received += bytes.length;
    if (bytes.length < to - from) throw new Error(`The file is shorter than expected: ${bytes.length} bytes at ${from} instead of ${to - from}. Did it change?`);
    store(from, bytes);
    changed();
  };
  const gather = (from, to) => {
    const found = new Uint8Array(to - from);
    for (let index = Math.floor(from / BLOCK); index * BLOCK < to; index++) {
      const block = blocks.get(index);
      if (!block) return null;
      // used: the last to go
      blocks.delete(index);
      blocks.set(index, block);
      const at = index * BLOCK;
      found.set(block.subarray(Math.max(0, from - at), Math.min(block.length, to - at)), Math.max(0, at - from));
    }
    return found;
  };
  const clamp = (from, to) => [Math.max(0, Math.min(size, from)), Math.max(0, Math.min(size, to))];

  source.peek = (from_, to_) => {
    const [from, to] = clamp(from_, to_);
    if (source.whole) return source.whole.subarray(from, to);
    return to <= from ? new Uint8Array(0) : gather(from, to);
  };
  source.read = async (from_, to_) => {
    const [from, to] = clamp(from_, to_);
    if (source.whole) return source.whole.subarray(from, to);
    if (to <= from) return new Uint8Array(0);
    // more than we keep: straight to the caller
    if (to - from > KEPT / 2) {
      const all = new Uint8Array(to - from);
      for (let at = from; at < to; at += largest_request) {
        const part = await fetch_range(at, Math.min(to, at + largest_request));
        source.received += part.length;
        all.set(part, at - from);
        changed();
      }
      return all;
    }
    const waiting = [];
    let run = null;
    const flush = () => {
      if (!run) return;
      const [first, last] = run;
      run = null;
      const request = load(first, last).finally(() => { for (let i = first; i <= last; i++) coming.delete(i); });
      for (let i = first; i <= last; i++) coming.set(i, request);
      waiting.push(request);
    };
    for (let index = Math.floor(from / BLOCK); index * BLOCK < to; index++) {
      if (blocks.has(index) || coming.has(index)) {
        flush();
        if (coming.has(index)) waiting.push(coming.get(index));
        continue;
      }
      run = run ? [run[0], index] : [index, index];
      if ((run[1] - run[0] + 1) * BLOCK >= largest_request) flush();
    }
    flush();
    await Promise.all(waiting);
    return gather(from, to) ?? fetch_range(from, to);
  };
  source.read_whole = async (on_progress = () => {}, signal) => {
    if (source.whole) return source.whole;
    let bytes;
    if (fetch_whole) bytes = await fetch_whole(on_progress, signal);
    else {
      bytes = new Uint8Array(size);
      for (let at = 0; at < size; at += largest_request) {
        signal?.throwIfAborted();
        bytes.set(await fetch_range(at, Math.min(size, at + largest_request), signal), at);
        on_progress(Math.min(size, at + largest_request));
      }
    }
    source.received += bytes.length;
    source.whole = bytes;
    blocks.clear();
    kept = 0;
    changed();
    return bytes;
  };
  return source;
};

/** A file people chose on their computer: read where they look */
export const file_source = file => ranged_source({
  size: file.size,
  fetch_range: async (from, to) => new Uint8Array(await file.slice(from, to).arrayBuffer()),
});

// ---- what we read of a file we don't read whole
// Its start and its end, where headers and indexes are; a part from the middle, long enough to find the rows of an image;
// and samples all along.
export const HEAD = 256 * 1024;
export const TAIL = 64 * 1024;
export const WINDOW = 512 * 1024;
const SAMPLES = 24;
const SAMPLE = BLOCK;
/** Files up to this size are read whole without asking: with a reference, both */
export const AUTOMATIC = 8 * 1024 * 1024;
/** What a page can hold: two of them, and what's computed from them */
export const LARGEST_WHOLE = 512 * 1024 * 1024;

export const window_of = size => {
  if (size <= WINDOW) return [0, size];
  const from = Math.max(0, Math.floor((size / 2 - WINDOW / 2) / 4096) * 4096);
  return [from, from + WINDOW];
};

/** The parts to read, in order, without overlap: [[from, to]] */
export const sampled_parts = size => {
  const asked = [[0, HEAD], window_of(size), [size - TAIL, size]];
  for (let i = 1; i < SAMPLES; i++) {
    // whole blocks: what's asked is what's downloaded
    const at = Math.floor(i * size / SAMPLES / BLOCK) * BLOCK;
    asked.push([at, at + SAMPLE]);
  }
  const parts = [];
  for (const [from, to] of asked.map(([a, b]) => [Math.max(0, a), Math.min(size, b)]).sort((a, b) => a[0] - b[0])) {
    const last = parts.at(-1);
    if (last && from <= last[1]) last[1] = Math.max(last[1], to);
    else if (to > from) parts.push([from, to]);
  }
  return parts;
};
export const sampled_bytes = size => sampled_parts(size).reduce((sum, [from, to]) => sum + to - from, 0);

/** The parts, read a few at a time: [{ from, bytes }]. The whole file is one part */
export const read_parts = async (source, parts = source.whole ? [[0, source.size]] : sampled_parts(source.size)) => {
  if (source.whole) return parts.map(([from, to]) => ({ from, bytes: source.whole.subarray(from, to) }));
  const read = Array.from(parts, () => null);
  let next = 0;
  const work = async () => {
    while (next < parts.length) {
      const i = next++;
      read[i] = { from: parts[i][0], bytes: await source.read(...parts[i]) };
    }
  };
  await Promise.all([work(), work(), work(), work()]);
  return read;
};
