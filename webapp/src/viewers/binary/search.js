// Looking for bytes: `de ad ?? ef`, a text in quotes or not, or a number of a type: `float32 1.5`, `uint16be 640`
import { as_layout, DTYPES } from './layout';

const WRITERS = { uint8: 'setUint8', int8: 'setInt8', uint16: 'setUint16', int16: 'setInt16', uint32: 'setUint32', int32: 'setInt32', float32: 'setFloat32', float64: 'setFloat64', uint64: 'setBigUint64', int64: 'setBigInt64' };

/** { bytes: [number | null], as: what it was understood as }, or null when there's nothing to look for */
export const pattern_of = text => {
  const query = text.trim();
  if (!query) return null;
  const quoted = /^(["'])(.*)\1$/.exec(query);
  if (quoted) return { bytes: [...new TextEncoder().encode(quoted[2])], as: 'text' };
  const [first, second, ...more] = query.split(/\s+/);
  const type = second !== undefined && !more.length ? as_layout(first) : null;
  if (type && WRITERS[type.dtype] && second.trim() !== '' && Number.isFinite(Number(second))) {
    const view = new DataView(new ArrayBuffer(DTYPES[type.dtype].size));
    try {
      view[WRITERS[type.dtype]](0, type.dtype.endsWith('int64') ? BigInt(second) : Number(second), !type.big);
      return { bytes: [...new Uint8Array(view.buffer)], as: `${type.dtype}${type.big ? 'be' : ''}` };
    } catch {
      return null;
    }
  }
  const digits = query.replace(/0x|\s+/gi, '');
  if (digits.length % 2 === 0 && /^(?:[0-9a-f]{2}|\?\?)+$/i.test(digits) && (/\s|^0x|\?\?/i.test(query) || /\d/.test(digits)))
    return { bytes: digits.match(/../g).map(byte => (byte === '??' ? null : parseInt(byte, 16))), as: 'bytes' };
  return { bytes: [...new TextEncoder().encode(query)], as: 'text' };
};

const matches = (bytes, at, pattern) => {
  for (let i = 0; i < pattern.length; i++) if (pattern[i] !== null && bytes[at + i] !== pattern[i]) return false;
  return true;
};
const STEP = 4 * 1024 * 1024;
/**
 * The next address of the pattern after `from` (before it when `back`), null when there's none, wrapping around the end.
 * It reads the file as it goes: most is how many bytes it may read of a file that isn't here
 */
export const find_next = async (source, pattern, from, { back = false, most = Infinity } = {}) => {
  const n = pattern.length;
  if (!n || n > source.size) return { at: null };
  let read = 0;
  // from where we are to the end, then from the start
  const spans = back ? [[0, from], [from, source.size]] : [[from + 1, source.size], [0, from + 1]];
  for (const [start, end] of spans)
    for (let done = 0; done < end - start; done += STEP) {
      const a = back ? Math.max(start, end - done - STEP) : start + done;
      const b = back ? end - done : Math.min(end, a + STEP);
      if (!source.whole && !source.peek(a, Math.min(source.size, b + n - 1))) {
        read += b - a;
        if (read > most) return { at: null, stopped: true };
      }
      const bytes = await source.read(a, Math.min(source.size, b + n - 1));
      if (back) {
        for (let i = Math.min(b - a - 1, bytes.length - n); i >= 0; i--) if (matches(bytes, i, pattern)) return { at: a + i };
      } else for (let i = 0; i < b - a && i + n <= bytes.length; i++) if (matches(bytes, i, pattern)) return { at: a + i };
    }
  return { at: null };
};
