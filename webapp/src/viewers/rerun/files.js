// How large a recording is, once opened: what a web page can open, what it asks before opening, and its download.
// The Rerun viewer reads files over HTTP whole, .rrd files too (only local files are read in parts), and keeps all their
// data in its WebAssembly's memory: 4 GiB at most, by default 2.3 GiB before it drops the oldest data. An MCAP file is
// also copied there before it's decoded: at 1 GB, nothing is ever shown. Measured with 0.46.1, December 2026 (docs/todo/webapp.md, "Recording viewer").
import { formatSize } from './format';

const MiB = 1024 * 1024;
const GB = 1e9;
// What Rerun's viewer keeps at most, alone or next to another one: a tab with two of them stays under 4 GB
export const MEMORY = { alone: '2300MiB', pair: '1500MiB' };
const LIMITS = { alone: 2300 * MiB, pair: 1500 * MiB };
// Above LIMITS.alone people can still try, up to this. MCAP: files estimated at 3.6 GB opened, those at 4.3 GB filled
// WebAssembly's 4 GiB and showed nothing. .rrd: at 6.4 GB it showed the end of the recording, at 12 GB it never finished.
const TRY_BELOW = { mcap: 4e9, rrd: 6.5e9 };
// Files are opened without asking up to this size, all together
const ASK_ABOVE = 100e6;

const is_mcap = src => !/\.rrd$/i.test((src ?? '').split(/[?#]/)[0]);

// Reading MCAP's index ---------------------------------------------------------------------------------------------
// The end of the file lists its chunks with their size once uncompressed (https://mcap.dev/spec): from 1.5 times the
// file's for camera images to 20 times for grids that are mostly empty.
const FOOTER = 1 + 8 + 20 + 8; // record type, length, content, and the magic bytes that end the file
const MAGIC = [0x89, 0x4d, 0x43, 0x41, 0x50, 0x30, 0x0d, 0x0a];
const TAIL = 256 * 1024;
// below, whatever they compress, they fit
const SMALL = 5e6;
const LARGEST_INDEX = 32 * MiB;

const viewOf = bytes => new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);

// Where the summary starts, from the end of the file. undefined: not an MCAP, or without a summary
export const summaryStart = tail => {
  if (tail.length < FOOTER || MAGIC.some((byte, i) => tail[tail.length - 8 + i] !== byte)) return undefined;
  const footer = tail.length - FOOTER;
  return tail[footer] === 0x02 ? Number(viewOf(tail).getBigUint64(footer + 9, true)) || undefined : undefined;
};

// The size of all the chunks once uncompressed, from the summary's ChunkIndex records
export const uncompressedSize = summary => {
  const view = viewOf(summary);
  let total;
  for (let at = 0; at + 9 <= summary.length;) {
    const type = summary[at];
    const length = Number(view.getBigUint64(at + 1, true));
    const end = at + 9 + length;
    if (end > summary.length) break;
    // its last field
    if (type === 0x08) total = (total ?? 0) + Number(view.getBigUint64(end - 8, true));
    at = end;
  }
  return total;
};

// The end of a file, and its size, with an HTTP range request. Throws when the server doesn't do them.
const readRange = async (src, range, signal) => {
  const response = await fetch(src, { headers: { Range: `bytes=${range}` }, signal });
  if (response.status !== 206) {
    // it would send the whole file
    await response.body?.cancel().catch(() => undefined);
    throw new Error(`HTTP ${response.status}`);
  }
  const size = Number(/\/(\d+)$/.exec(response.headers.get('Content-Range') ?? '')?.[1]) || undefined;
  return { bytes: new Uint8Array(await response.arrayBuffer()), size };
};

// What we can know of a recording before opening it: { size, uncompressed }, in bytes, each undefined if we can't
export const measure = async (src, { size, signal } = {}) => {
  // what the server's list of files says is enough for small files and for .rrd files
  if (size !== undefined && (size < SMALL || !is_mcap(src))) return { size };
  try {
    const tail = await readRange(src, `-${TAIL}`, signal);
    const total = tail.size ?? size;
    if (!is_mcap(src)) return { size: total };
    const start = summaryStart(tail.bytes);
    if (start === undefined || total === undefined || total - start > LARGEST_INDEX) return { size: total };
    const summary = total - start <= tail.bytes.length
      ? tail.bytes.subarray(tail.bytes.length - (total - start))
      : (await readRange(src, `${start}-`, signal)).bytes;
    return { size: total, uncompressed: uncompressedSize(summary) };
  } catch {
    return { size };
  }
};

// The memory the viewer needs to keep all of a recording
export const memoryOf = (src, { size, uncompressed } = {}) => {
  if (size === undefined) return undefined;
  // from 5% less to 13% more than what we measured with point clouds, raw images and JPEG images
  return 150 * MiB + (is_mcap(src) ? 2.3 * size + (uncompressed ?? 1.8 * size) : 4 * size);
};

// How to open recordings: { files: { new: { size, memory, too_large, can_try } , reference }, mode, ask }
// - too_large: not opened, it would drop data or kill the page. can_try: unless people want to, the estimate can be wrong
// - mode: 'together', or 'alone' when they only fit one at a time
// - ask: whether to wait for people to say so
// anyway: the sides that people opened anyway, one at a time
export const planFor = (files, anyway = []) => {
  const sides = Object.entries(files).map(([side, { src, ...measured }]) => {
    const memory = memoryOf(src, measured);
    const above = memory > LIMITS.alone;
    return [side, { ...measured, memory, too_large: above && !anyway.includes(side), can_try: above && memory <= TRY_BELOW[is_mcap(src) ? 'mcap' : 'rrd'] }];
  });
  const opened = sides.filter(([, file]) => !file.too_large);
  const together = !anyway.length && (opened.length < 2 || opened.every(([, file]) => !(file.memory > LIMITS.pair)));
  const total = opened.reduce((sum, [, file]) => sum + (file.size ?? 0), 0);
  const memory = together ? opened.reduce((sum, [, file]) => sum + (file.memory ?? 0), 0) : Math.max(...opened.map(([, file]) => file.memory));
  return {
    files: Object.fromEntries(sides),
    mode: together ? 'together' : 'alone',
    ask: opened.length > 0 && !anyway.length && (!together || total > ASK_ABOVE || memory > 2 * LIMITS.pair / 3),
    memory,
  };
};

// What we say of a recording instead of opening it: too_large, may_not_fit (people can open it anyway), asked (it waits for a click)
export const heldBack = (plan, side, { accepted } = {}) => {
  const { too_large, can_try } = plan.files[side];
  if (too_large) return can_try ? 'may_not_fit' : 'too_large';
  return plan.ask && !accepted ? 'asked' : undefined;
};

// How large a file is, for usage events
const SIZE_RANGES = [[100e6, 'under 100 MB'], [400e6, '100-400 MB'], [1e9, '400 MB-1 GB'], [2e9, '1-2 GB'], [Infinity, 'over 2 GB']];
export const sizeRange = size => size === undefined ? 'unknown' : SIZE_RANGES.find(([below]) => size < below)[1];

// "about 1.4 GB"
export const formatMemory = bytes => `about ${bytes < GB ? `${Math.round(bytes / 1e8) * 100} MB` : formatSize(bytes)}`;

// Above this size, Rerun downloads files itself: Chrome can't read back more than about 500 MiB of blobs
export const LARGEST_BLOB = 400e6;

// Downloads a file, onProgress(received, total) a few times per second. Returns an object URL that Rerun can open: it
// doesn't say how far its own downloads are. Revoke it once opened. undefined when the browser can't keep the file.
export const download = async (src, { signal, onProgress, now = () => performance.now() } = {}) => {
  const response = await fetch(src, { signal });
  if (!response.ok) throw new Error(response.status === 404 ? "The server doesn't have this file anymore" : `The server answered with an error (HTTP ${response.status})`);
  // when it's compressed on the way, we don't know how much will come
  const total = response.headers.get('Content-Encoding') ? undefined : Number(response.headers.get('Content-Length')) || undefined;
  const parts = [];
  let received = 0, last = -Infinity;
  const reader = response.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    received += value.byteLength;
    if (now() - last > 200) {
      last = now();
      onProgress?.(received, total);
    }
  }
  onProgress?.(received, total);
  const blob = new Blob(parts, { type: 'application/octet-stream' });
  try {
    await blob.slice(0, 1).arrayBuffer();
  } catch {
    return undefined;
  }
  return URL.createObjectURL(blob);
};
