// Two files next to each other, byte by byte. When bytes were inserted or removed, comparing at the same address says that
// everything after is different: we line up what's the same first, like diff does with lines. Same as in qaboard/binary.py.
//
// `first` is the new file and `second` its reference. An alignment is a list of parts, in the files' order:
//   { kind: 'both', first, second, length }: compared byte by byte, some may differ
//   { kind: 'added', first, length } only in the new file, { kind: 'removed', second, length } only in the reference

const both = (first, second, length) => ({ kind: 'both', first, second, length });

/** How many bytes are the same at the same place, up to the end of the shortest */
const same_in_place = (a, b) => {
  const n = Math.min(a.length, b.length);
  let same = 0;
  for (let i = 0; i < n; i++) if (a[i] === b[i]) same++;
  return same;
};

/** Compared at the same addresses, the end of the longest is added or removed */
export const in_place = (size_a, size_b) => {
  const common = Math.min(size_a, size_b);
  return [
    common > 0 && both(0, 0, common),
    size_a > common && { kind: 'added', first: common, length: size_a - common },
    size_b > common && { kind: 'removed', second: common, length: size_b - common },
  ].filter(Boolean);
};

const BITS = 20;
const MASK = (1 << BITS) - 1;
const FACTOR = 0x01000193;
// Runs of the same bytes in both, by rolling a hash over the first file and looking it up among the second's blocks.
// Blocks that come back (zeros, padding) say nothing about what goes with what: left out
const matching_runs = (a, b) => {
  const size = Math.max(32, 2 ** Math.ceil(Math.log2(Math.max(a.length, b.length) / 2 ** 18)));
  if (a.length < size || b.length < size) return [];
  const blocks = Math.floor(b.length / size);
  // by hash: the block + 1, or -1 when two blocks have it
  const table = new Int32Array(MASK + 1);
  const slot = hash => (Math.imul(hash, 0x9e3779b1) >>> (32 - BITS)) & MASK;
  const hashes = new Int32Array(blocks);
  for (let block = 0; block < blocks; block++) {
    let hash = 0;
    let flat = true;
    for (let i = block * size; i < (block + 1) * size; i++) {
      hash = (Math.imul(hash, FACTOR) + b[i] + 1) | 0;
      if (b[i] !== b[block * size]) flat = false;
    }
    hashes[block] = hash;
    if (flat) continue;
    const at = slot(hash);
    table[at] = table[at] ? -1 : block + 1;
  }
  let power = 1;
  for (let i = 1; i < size; i++) power = Math.imul(power, FACTOR);
  const runs = [];
  let hash = 0;
  for (let i = 0; i < size; i++) hash = (Math.imul(hash, FACTOR) + a[i] + 1) | 0;
  // where the last run ends
  let done = 0;
  for (let at = 0; at + size <= a.length;) {
    const block = table[slot(hash)] - 1;
    if (block >= 0 && hashes[block] === hash) {
      let from_b = block * size;
      let same = 0;
      while (same < size && a[at + same] === b[from_b + same]) same++;
      if (same === size) {
        let from = at, end = at + size, end_b = from_b + size;
        while (from > done && from_b > 0 && a[from - 1] === b[from_b - 1]) { from--; from_b--; }
        while (end < a.length && end_b < b.length && a[end] === b[end_b]) { end++; end_b++; }
        runs.push(both(from, from_b, end - from));
        done = end;
        if (end + size > a.length) break;
        at = end;
        hash = 0;
        for (let i = at; i < at + size; i++) hash = (Math.imul(hash, FACTOR) + a[i] + 1) | 0;
        continue;
      }
    }
    if (at + size >= a.length) break;
    hash = (Math.imul((hash - Math.imul(a[at] + 1, power)) | 0, FACTOR) + a[at + size] + 1) | 0;
    at++;
  }
  return runs;
};

// The runs in the same order in both files that have the most bytes
const longest_chain = runs => {
  if (runs.length < 2) return runs;
  const recent = 200;
  const best = runs.map(({ length }) => length), before = runs.map(() => -1);
  let last = 0;
  for (let i = 0; i < runs.length; i++) {
    for (let j = i - 1; j >= Math.max(0, i - recent); j--)
      if (runs[j].second + runs[j].length <= runs[i].second && best[j] + runs[i].length > best[i]) {
        best[i] = best[j] + runs[i].length;
        before[i] = j;
      }
    if (best[i] > best[last]) last = i;
  }
  const chain = [];
  for (let i = last; i >= 0; i = before[i]) chain.push(runs[i]);
  return chain.reverse();
};

/** What goes with what: { parts, same, moved }. same: bytes that are the same. moved: bytes found, but not in the same order */
export const align = (a, b) => {
  const at_same_place = same_in_place(a, b);
  const shortest = Math.min(a.length, b.length);
  const plain = { parts: in_place(a.length, b.length), same: at_same_place, moved: 0 };
  // mostly the same, or arrays of numbers that all changed a little: nothing moved
  if (!shortest || at_same_place === shortest || (a.length === b.length && at_same_place > 0.9 * shortest)) return plain;
  const runs = matching_runs(a, b);
  const chain = longest_chain(runs);
  const total = list => list.reduce((sum, { length }) => sum + length, 0);
  if (total(chain) < at_same_place + 0.02 * shortest) return { ...plain, moved: a.length === b.length ? total(runs) - total(chain) : 0 };
  const parts = [];
  let i = 0, j = 0;
  const between = (to_a, to_b) => {
    // what's between two runs changed; the longest has more
    const [in_a, in_b] = [to_a - i, to_b - j];
    const common = Math.min(in_a, in_b);
    if (common > 0) parts.push(both(i, j, common));
    if (in_a > common) parts.push({ kind: 'added', first: i + common, length: in_a - common });
    if (in_b > common) parts.push({ kind: 'removed', second: j + common, length: in_b - common });
  };
  for (const run of chain) {
    between(run.first, run.second);
    const last = parts.at(-1);
    if (last?.kind === 'both' && last.first + last.length === run.first && last.second + last.length === run.second) last.length += run.length;
    else parts.push({ ...run });
    [i, j] = [run.first + run.length, run.second + run.length];
  }
  between(a.length, b.length);
  let same = 0;
  for (const part of parts) if (part.kind === 'both') for (let k = 0; k < part.length; k++) if (a[part.first + k] === b[part.second + k]) same++;
  return { parts, same, moved: total(runs) - total(chain) };
};

/**
 * Where the files differ: { regions, count, bytes }. regions: at most `most`, each { kind: 'changed' | 'added' | 'removed',
 * first, second, length, differing }. Changes less than `gap` bytes apart are one: numbers whose low bytes changed
 */
export const regions_of = (a, b, parts, { gap = 16, most = 5000 } = {}) => {
  const regions = [];
  let count = 0, bytes = 0;
  const add = region => {
    count++;
    if (regions.length < most) regions.push(region);
  };
  for (const part of parts) {
    if (part.kind !== 'both') {
      bytes += part.length;
      // where it would be in the other file
      const last = regions.at(-1);
      add({ kind: part.kind, first: part.first ?? (last ? last.first + (last.kind === 'removed' ? 0 : last.length) : 0), second: part.second ?? null, length: part.length, differing: part.length });
      continue;
    }
    const { first, second, length } = part;
    let start = -1, end = -1, differing = 0;
    const flush = () => {
      if (start >= 0) add({ kind: 'changed', first: first + start, second: second + start, length: end - start, differing });
      start = -1;
      differing = 0;
    };
    for (let k = 0; k < length; k++) {
      if (a[first + k] === b[second + k]) continue;
      if (start >= 0 && k - end > gap) flush();
      if (start < 0) start = k;
      end = k + 1;
      differing++;
      bytes++;
    }
    flush();
  }
  // removed bytes are shown where the parts around them meet
  let at = 0, index = 0;
  for (const part of parts) {
    if (part.kind === 'removed') while (index < regions.length && !(regions[index].kind === 'removed' && regions[index].second === part.second)) index++;
    if (part.kind === 'removed' && regions[index]) regions[index].first = at;
    if (part.kind !== 'removed') at = part.first + part.length;
  }
  return { regions, count, bytes };
};

/** The address in the reference of an address of the new file, null when it's only in the new file. And the other way */
export const to_second = (parts, address) => {
  const part = parts.find(({ kind, first, length }) => kind !== 'removed' && address >= first && address < first + length);
  return part?.kind === 'both' ? part.second + address - part.first : null;
};
export const to_first = (parts, address) => {
  const part = parts.find(({ kind, second, length }) => kind !== 'added' && address >= second && address < second + length);
  return part?.kind === 'both' ? part.first + address - part.second : null;
};
