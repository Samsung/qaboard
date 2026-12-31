// What changed between two files, in a sentence: most differences have a simple cause. A header with a timestamp, bytes in the
// other order, an image flipped, numbers rounded another way, a constant added... Same as explain() in qaboard/binary.py.
import { COLORS, DTYPES, count_frames, frame_bytes, read_frame, read_numbers } from './layout';
import { in_place } from './diff';
import { field_size } from './struct';

const plural = (n, word) => `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;
export const hex = (address, digits = 0) => address.toString(16).toUpperCase().padStart(digits, '0');
export const short_number = value => {
  if (value === null || value === undefined) return '';
  if (typeof value === 'bigint' || !Number.isFinite(value)) return String(value);
  if (Number.isInteger(value) && Math.abs(value) < 1e9) return value.toLocaleString('en-US');
  return String(Number(value.toPrecision(5)));
};
// two values that differ, with the digits it takes to see it
const short_pair = (a, b) => {
  const short = [short_number(a), short_number(b)];
  return short[0] === short[1] && a !== b ? [String(a), String(b)] : short;
};
const address = at => `0x${hex(at)}`;
export const short_size = bytes => {
  if (bytes < 10_000) return plural(bytes, 'byte');
  const [value, unit] = bytes < 1e6 ? [bytes / 1e3, 'KB'] : bytes < 1e9 ? [bytes / 1e6, 'MB'] : [bytes / 1e9, 'GB'];
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${unit}`;
};
const percent = share => share >= 0.995 && share < 1 ? '>99%' : share > 0 && share < 0.01 ? '<1%' : `${Math.round(100 * share)}%`;

// ---- numbers
const ORDERED = { float32: [Int32Array, 0x7fffffff], float16: [Int16Array, 0x7fff] };
/**
 * Two arrays of numbers: { count, differing, largest, at, mean (of those that differ), rmse, psnr, bias, gain, steps, missing }.
 * steps: the most representable floats between two values, null when the type has none. missing: NaN on one side only.
 * bytes: of each file, native order, to count the steps
 */
export const compare_numbers = (a, b, { dtype, bytes } = {}) => {
  const n = Math.min(a.length, b.length);
  let differing = 0, largest = 0, at = -1, sum = 0, absolute = 0, squares = 0, missing = 0, count = 0;
  let low = Infinity, high = -Infinity, sa = 0, sb = 0, saa = 0, sab = 0, sbb = 0;
  let same_step = null, constant = true;
  for (let i = 0; i < n; i++) {
    const x = a[i], y = b[i];
    if (x - x !== 0 || y - y !== 0) {
      if (!(x === y || (x !== x && y !== y))) { missing++; differing++; }
      continue;
    }
    count++;
    const d = x - y;
    if (y < low) low = y;
    if (y > high) high = y;
    sa += x; sb += y; saa += x * x; sab += x * y; sbb += y * y;
    if (same_step === null) same_step = d;
    else if (constant && Math.abs(d - same_step) > 1e-6 * (Math.abs(same_step) + Math.abs(x) * 1e-1)) constant = false;
    if (d === 0) continue;
    differing++;
    const size = Math.abs(d);
    if (size > largest) { largest = size; at = i; }
    sum += d;
    absolute += size;
    squares += d * d;
  }
  let steps = null;
  if (ORDERED[dtype] && bytes) {
    const [Type, top] = ORDERED[dtype];
    const [ia, ib] = bytes.map(part => { const copy = part.slice(); return new Type(copy.buffer, 0, Math.floor(copy.length / Type.BYTES_PER_ELEMENT)); });
    steps = 0;
    for (let i = 0; i < n; i++) {
      if (ia[i] === ib[i] || a[i] - a[i] !== 0 || b[i] - b[i] !== 0) continue;
      const x = ia[i] < 0 ? -(ia[i] & top) : ia[i], y = ib[i] < 0 ? -(ib[i] & top) : ib[i];
      if (Math.abs(x - y) > steps) steps = Math.abs(x - y);
    }
  }
  const rmse = count ? Math.sqrt(squares / count) : 0;
  const { max, min } = DTYPES[dtype] ?? {};
  const range = max !== undefined && DTYPES[dtype].size <= 2 ? (max === 65535 && high < 4096 ? (high < 1024 ? 1023 : 4095) : max - min) : high - low;
  const variance = count ? sbb / count - (sb / count) ** 2 : 0;
  const covariance = count ? sab / count - sa * sb / count ** 2 : 0;
  const deviation = Math.sqrt(Math.max(0, variance * (saa / count - (sa / count) ** 2)));
  return {
    count, differing, missing, largest, at, steps, rmse,
    mean: absolute / Math.max(1, differing - missing), bias: count ? sum / count : 0,
    psnr: rmse > 0 && range > 0 ? 20 * Math.log10(range / rmse) : null,
    constant: constant && same_step ? same_step : null,
    gain: sbb > 0 ? sab / sbb : null,
    // what's left once the gain is taken out, as a share of the values
    left_after_gain: sbb > 0 && saa > 0 ? Math.sqrt(Math.max(0, saa - sab * sab / sbb) / saa) : null,
    correlation: deviation > 0 ? covariance / deviation : null,
  };
};

// ---- the same numbers in another order
const same_values = (a, b) => {
  if (a.length !== b.length) return false;
  // sums first: quick to say no
  const counts = new Int32Array(256);
  for (let i = 0; i < a.length; i++) { counts[a[i]]++; counts[b[i]]--; }
  return counts.every(n => n === 0);
};
const is_swapped = (a, b, size) => {
  if (a.length !== b.length || a.length < size) return false;
  const n = Math.floor(a.length / size) * size;
  for (let i = 0; i < n; i++) if (a[i] !== b[i - i % size + size - 1 - i % size]) return false;
  return true;
};
const ORDERS = [
  ['flipped top to bottom', ({ width: w, height: h }) => (x, y) => (h - 1 - y) * w + x],
  ['flipped left to right', ({ width: w }) => (x, y) => y * w + w - 1 - x],
  ['turned by 180°', ({ width: w, height: h }) => (x, y) => (h - 1 - y) * w + w - 1 - x],
];
const TURNED = [
  // the image is w x h, and it was h x w
  ['transposed: rows are columns', ({ height: h }) => (x, y) => x * h + y],
  ['turned by 90°', ({ height: h }) => (x, y) => x * h + h - 1 - y],
  ['turned by 90°', ({ height: h, width: w }) => (x, y) => (w - 1 - x) * h + y],
  ['transposed, on the other diagonal', ({ height: h, width: w }) => (x, y) => (w - 1 - x) * h + h - 1 - y],
];
const order_of = (a, b, { width, height, channels }) => {
  const same = place => {
    for (let y = 0; y < height; y++)
      for (let x = 0; x < width; x++) {
        const from = place(x, y) * channels, to = (y * width + x) * channels;
        for (let c = 0; c < channels; c++) if (!Object.is(a[to + c], b[from + c])) return false;
      }
    return true;
  };
  for (const [name, order] of [...ORDERS, ...TURNED]) if (same(order({ width, height }))) return name;
  if (channels >= 3) {
    let swapped = true;
    for (let i = 0; swapped && i + 2 < a.length; i += channels) swapped = Object.is(a[i], b[i + 2]) && Object.is(a[i + 2], b[i]) && Object.is(a[i + 1], b[i + 1]);
    if (swapped) return 'with red and blue swapped';
  }
  return null;
};
const shift_of = (a, b, { width, height, channels }) => {
  // the whole image moved by a few pixels: where both have pixels, they are the same
  if (width < 16 || height < 16) return null;
  for (let dy = -4; dy <= 4; dy++)
    for (let dx = -4; dx <= 4; dx++) {
      if (!dx && !dy) continue;
      let same = true, varied = false;
      for (let y = 4; same && y < height - 4; y += 1)
        for (let x = 4; x < width - 4; x++) {
          const value = a[(y * width + x) * channels];
          if (value !== a[(4 * width + 4) * channels]) varied = true;
          if (value !== b[((y - dy) * width + x - dx) * channels]) { same = false; break; }
        }
      if (same && varied) return [dx, dy];
    }
  return null;
};

// ---- small changes
const DATES = [Date.UTC(2001, 0) / 1000, Date.UTC(2050, 0) / 1000];
const date_at = (bytes, at) => {
  // the change may be in the low bytes of the number only
  for (let start = at; start > at - 8 && start >= 0; start--) {
    if (start % 4) continue;
    const view = new DataView(bytes.buffer, bytes.byteOffset + start, Math.min(8, bytes.length - start));
    if (view.byteLength < 4) continue;
    const seconds = view.getUint32(0, true);
    if (view.byteLength === 8 && start % 8 === 0) {
      const long = Number(view.getBigUint64(0, true));
      for (const per_second of [1e3, 1e6, 1e9]) if (long / per_second >= DATES[0] && long / per_second <= DATES[1]) return new Date(long / per_second * 1000);
    }
    if (seconds >= DATES[0] && seconds <= DATES[1]) return new Date(seconds * 1000);
  }
  return null;
};
const printable = byte => byte >= 32 && byte < 127;
const text_at = (bytes, at) => {
  let from = at, to = at;
  while (from > 0 && at - from < 64 && printable(bytes[from - 1])) from--;
  while (to < bytes.length && to - at < 64 && printable(bytes[to])) to++;
  return to - from >= 6 ? String.fromCharCode(...bytes.subarray(from, to)) : null;
};
/** What a small change is about, or null: { kind: 'date' | 'text', from, to } */
export const small_change = (a, b, { kind, first, second }) => {
  if (kind !== 'changed') return null;
  const text = [text_at(a, first), text_at(b, second)];
  if (text[0] && text[1]) return { kind: 'text', from: text[1], to: text[0] };
  const dates = [date_at(a, first), date_at(b, second)];
  // the same date for both is a number that didn't change, next to one that did
  if (dates[0] && dates[1] && +dates[0] !== +dates[1]) return { kind: 'date', from: dates[1].toISOString().slice(0, 19).replace('T', ' '), to: dates[0].toISOString().slice(0, 19).replace('T', ' ') };
  return null;
};

/** Which fields of the structs changed, in how many records, from which one. records: { struct, skip } */
const changed_fields = (a, b, { struct: { fields, size }, skip }) => {
  const count = Math.floor((a.length - skip) / size);
  // the field of each byte, -1 for padding
  const field_of = new Int16Array(size).fill(-1);
  fields.forEach((field, i) => field_of.fill(i, field.offset, field.offset + field_size(field)));
  const changes = fields.map(field => ({ name: field.name, count: 0, first: null, last: -1 }));
  for (let at = skip; at < skip + count * size; at++) {
    if (a[at] === b[at]) continue;
    const change = changes[field_of[(at - skip) % size]];
    const record = Math.floor((at - skip) / size);
    if (!change || change.last === record) continue;
    change.last = record;
    change.first ??= record;
    change.count++;
  }
  return { count, changes: changes.filter(change => change.count).sort((x, y) => y.count - x.count) };
};

// Enough to tell, without waiting: larger arrays are compared in full only where the numbers are shown
const MOST_NUMBERS = 32 * 1024 * 1024;

/**
 * What changed, from whole files: { kind, text, details }. alignment: from align(); found: from regions_of();
 * layout: how the new file is read, when we know or guess. records: or the structs it has. kind: 'identical', 'header', 'metadata', 'cut', 'longer', 'inserted',
 * 'byteswapped', 'reordered', 'moved', 'offset', 'gain', 'rounding', 'numbers', 'fields', 'different'
 */
export const explain = (a, b, { alignment, found, layout = null, records = null }) => {
  const { parts, same, moved } = alignment;
  const details = [];
  if (a.length === b.length && !found.bytes) return { kind: 'identical', text: 'The files are identical', details };
  if (!a.length || !b.length) return { kind: 'different', text: `The ${a.length ? 'reference' : 'new file'} is empty`, details };
  const longer = a.length - b.length;
  if (longer) details.push(`${short_size(Math.abs(longer))} ${longer > 0 ? 'more' : 'fewer'} than the reference (${short_size(b.length)})`);
  const answer = (kind, text, ...more) => ({ kind, text, details: [...more.filter(Boolean), ...details] });

  // one is the start, or the end, of the other
  const longest = Math.max(a.length, b.length), shortest = Math.min(a.length, b.length);
  if (longer && same === shortest && parts.length <= 3) {
    const extra = parts.find(({ kind }) => kind !== 'both');
    const at = extra?.first ?? extra?.second ?? 0;
    const where = at === 0 ? 'at the start' : at + extra.length === longest ? 'at the end' : `at ${address(at)}`;
    if (longer > 0) return answer(where === 'at the end' ? 'longer' : 'inserted', `${short_size(longer)} were added ${where}, the rest is the same`);
    return answer('cut', `${short_size(-longer)} are missing ${where}, the rest is the same`);
  }

  // few bytes: what are they?
  const { regions, count } = found;
  if (count <= 12 && found.bytes <= Math.max(64, 0.002 * longest)) {
    const changes = regions.map(region => ({ region, change: small_change(a, b, region) }));
    const known = changes.filter(({ change }) => change);
    const said = known.slice(0, 4).map(({ region, change }) => `At ${address(region.first)}: “${change.from}” is now “${change.to}”`);
    if (known.length === changes.length && known.length) {
      const dates = known.filter(({ change }) => change.kind === 'date').length;
      return answer('metadata', `Only ${dates === known.length ? plural(dates, 'date') : dates ? `${plural(dates, 'date')} and ${plural(known.length - dates, 'text')}` : plural(known.length, 'text')} changed`, ...said);
    }
    details.push(...said);
  }
  const last = regions.at(-1);
  const header = layout?.offset || Math.min(4096, 0.02 * longest);
  if (count <= regions.length && !longer && last && last.first + last.length <= header) return answer('header', `Only the header changed: ${plural(found.bytes, 'byte')}, before ${address(Math.ceil((last.first + last.length) / 16) * 16)}`);

  if (!longer) {
    for (const size of [2, 4, 8]) if (is_swapped(a, b, size)) return answer('byteswapped', `The same ${8 * size}-bit numbers in the other byte order`, 'One was written big endian, the other little endian');
  }

  if (records && !longer) {
    const { count: total, changes } = changed_fields(a, b, records);
    if (changes.length && changes.length < records.struct.fields.length) {
      const names = changes.map(({ name }) => name);
      return answer('fields', `Only ${changes.length === 1 ? `the field ${names[0]}` : `the fields ${names.slice(0, 5).join(', ')}${names.length > 5 ? '…' : ''}`} changed, of ${records.struct.fields.length}`,
        ...changes.slice(0, 5).map(change => `${change.name}: in ${change.count.toLocaleString('en-US')} of ${total.toLocaleString('en-US')} records, from number ${change.first}`));
    }
  }

  // as numbers
  if (layout && !DTYPES[layout.dtype].packed && !longer) {
    const { size, float } = DTYPES[layout.dtype];
    const end = Math.min(a.length, layout.offset + MOST_NUMBERS * size);
    const [bytes_a, bytes_b] = [a, b].map(bytes => bytes.subarray(layout.offset, end));
    const is_image = layout.width && layout.height && count_frames(layout, a.length) >= 1;
    if (is_image && !COLORS[layout.colors]?.yuv && same_values(bytes_a, bytes_b)) {
      const plain = { ...layout, transpose: false, flip: false };
      const [frame_a, frame_b] = [a, b].map(bytes => read_frame(bytes.subarray(layout.offset, layout.offset + frame_bytes(layout)), plain));
      const order = order_of(frame_a.data, frame_b.data, frame_a);
      if (order) return answer('reordered', `The same image, ${order}`);
    }
    const [x, y] = [bytes_a, bytes_b].map(bytes => read_numbers(bytes, layout.dtype, layout.big));
    if (is_image && !COLORS[layout.colors]?.yuv) {
      const shift = shift_of(x, y, layout);
      if (shift) return answer('reordered', `The same image, moved by ${shift[0]}, ${shift[1]} pixels`);
    }
    const stats = compare_numbers(x, y, { dtype: layout.dtype, bytes: layout.big ? null : [bytes_a, bytes_b] });
    const share = `${plural(stats.differing, 'value')} changed (${percent(stats.differing / Math.max(1, x.length))})`;
    const where = stats.at >= 0 ? `The largest difference is ${short_number(stats.largest)}: ${short_pair(y[stats.at], x[stats.at]).join(' is now ')}, at ${address(layout.offset + stats.at * size)}` : null;
    const missing = stats.missing > 0 && `${plural(stats.missing, 'value')} ${stats.missing === 1 ? 'is' : 'are'} missing (NaN) or infinite on one side only`;
    const nothing_missing = !stats.missing;
    if (nothing_missing && stats.constant !== null && stats.differing > 0.9 * stats.count) return answer('offset', `Every value has ${short_number(Math.abs(stats.constant))} ${stats.constant > 0 ? 'more' : 'less'}`, where);
    if (nothing_missing && float && stats.steps !== null && stats.steps <= 64) return answer('rounding', `Rounding only: values are at most ${plural(stats.steps, 'float')} apart (ULP)`, share, where);
    if (nothing_missing && !float && stats.largest === 1) return answer('rounding', `Off by one: ${share}`, where);
    if (nothing_missing && stats.differing > 0.5 * stats.count && stats.left_after_gain !== null && stats.left_after_gain < (float ? 1e-5 : 0.004) && Math.abs(stats.gain - 1) > 0.002) return answer('gain', `Every value is multiplied by ${short_number(stats.gain)}`, share, where);
    if (float || stats.correlation > 0.5) {
      const size_of = stats.psnr !== null ? `, ${stats.psnr.toFixed(1)} dB PSNR` : '';
      return answer('numbers', `${share}, by ${short_number(stats.mean)} on average${size_of}`, where, missing);
    }
  }
  if (moved > 0.02 * longest && same + moved > 0.95 * longest) return answer('moved', 'The same parts, in another order');
  const share = same / longest;
  if (longer && share > 0.5) {
    const inserted = parts.filter(({ kind }) => kind === 'added'), removed = parts.filter(({ kind }) => kind === 'removed');
    const total = list => short_size(list.reduce((sum, { length }) => sum + length, 0));
    return answer('inserted', `${percent(share)} of the bytes are the same, ${[inserted.length && `${total(inserted)} were added in ${plural(inserted.length, 'place')}`, removed.length && `${total(removed)} were removed in ${plural(removed.length, 'place')}`].filter(Boolean).join(' and ')}`);
  }
  return answer('different', share < 0.02 ? 'Nothing in common' : `${plural(count, 'place')} changed: ${percent(share)} of the bytes are the same`);
};

/** What the parts we read of two large files say. We can't say they are identical */
export const explain_sampled = (parts_a, parts_b, size_a, size_b, { can_read = true } = {}) => {
  let compared = 0, differing = 0, places = 0;
  parts_a.forEach(({ from, bytes }) => {
    const other = parts_b.find(part => part.from === from);
    if (!other) return;
    const n = Math.min(bytes.length, other.bytes.length);
    let changed = 0;
    for (let i = 0; i < n; i++) if (bytes[i] !== other.bytes[i]) changed++;
    compared += n;
    differing += changed;
    if (changed) places++;
  });
  const details = size_a === size_b ? [] : [`${short_size(Math.abs(size_a - size_b))} ${size_a > size_b ? 'more' : 'fewer'} than the reference (${short_size(size_b)})`];
  if (!compared) return { kind: 'unknown', text: 'Read the whole files to compare them', details };
  if (!differing) return { kind: 'unknown', text: `No difference in the ${short_size(compared)} we read`, details: [...details, `The rest may differ${can_read ? ': read the whole files to know' : ''}`] };
  return { kind: 'different', text: `${percent(differing / compared)} of the bytes we read changed`, details: [...details, `In ${places} of the ${plural(parts_a.length, 'part')} we read`, ...(can_read ? ['Read the whole files to know what changed'] : [])] };
};
export { in_place };
