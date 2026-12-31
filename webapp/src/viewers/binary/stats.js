// What bytes look like, whatever they mean: how many of each value, how disordered, and that along the file.

export const histogram_of = (parts, counts = new Float64Array(256)) => {
  for (const { bytes } of parts) for (let i = 0; i < bytes.length; i++) counts[bytes[i]]++;
  return counts;
};

/** Shannon's entropy, in bits per byte: 0 when all are the same, 8 for noise, compressed and encrypted data */
export const entropy_of = counts => {
  let total = 0;
  for (const n of counts) total += n;
  if (!total) return 0;
  let bits = 0;
  for (const n of counts) if (n) bits -= n / total * Math.log2(n / total);
  return Math.max(0, bits);
};

// Kinds of bytes: what the map colors
export const CLASSES = ['zero', 'low', 'text', 'high', 'ff'];
export const CLASS_NAMES = { zero: '00', low: 'control', text: 'text', high: '80 to FE', ff: 'FF' };
export const class_of = byte => byte === 0 ? 0 : byte === 255 ? 4 : byte >= 128 ? 3 : (byte >= 32 && byte < 127) || byte === 9 || byte === 10 || byte === 13 ? 2 : 1;
export const CLASS_OF = Uint8Array.from({ length: 256 }, (_, byte) => class_of(byte));

export const class_shares = counts => {
  const shares = [0, 0, 0, 0, 0];
  let total = 0;
  counts.forEach((n, byte) => {
    shares[CLASS_OF[byte]] += n;
    total += n;
  });
  return shares.map(n => (total ? n / total : 0));
};

/**
 * The file cut in at most `most` blocks of the same size: { step, blocks: [{ entropy, mean, kind, differs } | null] }, null for
 * what wasn't read. entropy: as a share of the largest possible with as many bytes (small blocks can't reach 8 bits).
 * compared: the reference's parts, at the same places
 */
export const profile_of = (parts, size, { most = 1024, smallest = 16, compared } = {}) => {
  const step = Math.max(smallest, Math.ceil(size / most));
  const count = Math.ceil(size / step);
  const blocks = Array.from({ length: count }, () => null);
  const counts = new Uint32Array(256);
  parts.forEach(({ from, bytes }, p) => {
    const other = compared?.[p]?.bytes;
    for (let index = Math.floor(from / step); index * step < from + bytes.length; index++) {
      const [a, b] = [Math.max(0, index * step - from), Math.min(bytes.length, (index + 1) * step - from)];
      if (b <= a) continue;
      counts.fill(0);
      let sum = 0, differs = 0;
      for (let i = a; i < b; i++) {
        counts[bytes[i]]++;
        sum += bytes[i];
        if (compared && (!other || i >= other.length || other[i] !== bytes[i])) differs++;
      }
      const kinds = [0, 0, 0, 0, 0];
      for (let byte = 0; byte < 256; byte++) kinds[CLASS_OF[byte]] += counts[byte];
      const n = b - a;
      const block = { entropy: n > 1 ? Math.min(1, entropy_of(counts) / Math.min(8, Math.log2(n))) : 0, mean: sum / n, kind: kinds.indexOf(Math.max(...kinds)), kinds: kinds.map(k => k / n), differs: differs / n };
      // two parts in the same block: the one with more bytes there
      if (!blocks[index] || blocks[index].n < n) blocks[index] = { ...block, n };
    }
  });
  return { step, blocks };
};

/** How often each byte follows each other: 256x256, the texture that tells formats apart */
export const pairs_of = parts => {
  const pairs = new Uint32Array(65536);
  for (const { bytes } of parts) for (let i = 1; i < bytes.length; i++) pairs[(bytes[i - 1] << 8) | bytes[i]]++;
  return pairs;
};

/** The numbers' own statistics. bins: of the histogram, between the smallest and the largest finite values */
export const describe_numbers = (values, { bins = 128 } = {}) => {
  let count = 0, missing = 0, infinite = 0, zeros = 0, min = Infinity, max = -Infinity, sum = 0;
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (v !== v) { missing++; continue; }
    if (v === Infinity || v === -Infinity) { infinite++; continue; }
    count++;
    if (v === 0) zeros++;
    if (v < min) min = v;
    if (v > max) max = v;
    sum += v;
  }
  if (!count) return { count, missing, infinite, zeros, min: null, max: null, mean: null, std: null, histogram: [] };
  const mean = sum / count;
  const histogram = Array.from({ length: max > min ? bins : 1 }, () => 0);
  const scale = max > min ? bins / (max - min) : 0;
  let squares = 0;
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (v - v !== 0) continue;
    squares += (v - mean) ** 2;
    histogram[Math.min(histogram.length - 1, Math.floor((v - min) * scale))]++;
  }
  return { count, missing, infinite, zeros, min, max, mean, std: Math.sqrt(squares / count), histogram };
};

/** The range most values are in: a few hot pixels don't make the rest black */
export const usual_range = (values, [low, high] = [0.001, 0.999]) => {
  const step = Math.max(1, Math.floor(values.length / 50000));
  const sample = [];
  for (let i = 0; i < values.length; i += step) if (Number.isFinite(values[i])) sample.push(values[i]);
  if (!sample.length) return [0, 1];
  sample.sort((a, b) => a - b);
  const at = share => sample[Math.min(sample.length - 1, Math.round(share * (sample.length - 1)))];
  return [at(low), at(high)];
};
