// What we know of two files from what was read of them: whole when they are small or people asked, else in parts.
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';

import { align, in_place, regions_of } from './diff';
import { explain, explain_sampled } from './explain';
import { guess_contents } from './guess';
import { as_layout } from './layout';
import { AUTOMATIC, HEAD, LARGEST_WHOLE, TAIL, read_parts, sampled_bytes, window_of } from './source';
import { class_shares, histogram_of, profile_of } from './stats';
import { parse_struct, proposed_struct } from './struct';

// Lets the page draw between two long computations
const pause = () => new Promise(resolve => { setTimeout(resolve, 0); });

const part_of = (parts, from, to) => {
  const part = parts.find(({ from: start, bytes }) => from >= start && to <= start + bytes.length);
  return part ? part.bytes.subarray(from - part.from, to - part.from) : new Uint8Array(0);
};

const look_at = (source, parts, path) => {
  const { size } = source;
  const [a, b] = window_of(size);
  const counts = histogram_of(parts);
  const guess = guess_contents({
    head: part_of(parts, 0, Math.min(size, HEAD)), window: part_of(parts, a, b), from: a, tail: part_of(parts, Math.max(0, size - TAIL), size), size, path,
  });
  return { source, parts, counts, shares: class_shares(counts), ...guess, size };
};

/** Whether files are read whole without asking */
export const is_small = (first, second) => first.size + (second?.size ?? 0) <= 2 * AUTOMATIC && Math.max(first.size, second?.size ?? 0) <= AUTOMATIC;
export const can_read_whole = (first, second) => Math.max(first.size, second?.size ?? 0) <= Math.min(first.largest_whole ?? LARGEST_WHOLE, second?.largest_whole ?? LARGEST_WHOLE);
/** What was, or will be, read of files that aren't read whole */
export const sampled_size = (first, second) => sampled_bytes(first.size) + (second ? sampled_bytes(second.size) : 0);

export const analyse = async (first, second, { whole, path, path_ref = path, on_progress, signal } = {}) => {
  const sources = [first, second].filter(Boolean);
  if (whole) {
    const total = sources.reduce((sum, { size }) => sum + size, 0);
    const done = [0, 0];
    await Promise.all(sources.map((source, i) => source.read_whole(read => {
      done[i] = read;
      on_progress?.((done[0] + done[1]) / total);
    }, signal)));
  }
  const [parts_a, parts_b] = await Promise.all(sources.map(source => read_parts(source)));
  signal?.throwIfAborted();
  await pause();
  const a = look_at(first, parts_a, path);
  if (!second) return { whole: !!first.whole, first: { ...a, profile: profile_of(parts_a, first.size) }, second: null };
  await pause();
  const b = look_at(second, parts_b, path_ref);
  const all_here = !!(first.whole && second.whole);
  let alignment = { parts: in_place(first.size, second.size), same: null, moved: 0 }, found = null;
  if (all_here) {
    await pause();
    alignment = align(first.whole, second.whole);
    found = regions_of(first.whole, second.whole, alignment.parts);
  }
  signal?.throwIfAborted();
  // the reference's bytes at the same places
  const shifted = alignment.parts.length > 2 || alignment.parts.some(({ first: x, second: y }) => x !== undefined && y !== undefined && x !== y);
  const profile = profile_of(parts_a, first.size, { compared: shifted ? undefined : parts_a.map(({ from, bytes }) => ({ bytes: second.peek(from, from + bytes.length) ?? undefined })) });
  if (shifted) mark_regions(profile, found, first.size);
  return { whole: all_here, first: { ...a, profile }, second: { ...b, profile: profile_of(parts_b, second.size) }, alignment, found, shifted };
};
// Bytes that moved are the same: only what the alignment says changed is marked
const mark_regions = ({ step, blocks }, { regions }, size) => {
  for (const block of blocks) if (block) block.differs = 0;
  for (const { first, length, differing, kind } of regions) {
    const end = kind === 'removed' ? first + 1 : first + length;
    for (let i = Math.floor(first / step); i * step < Math.min(size, end); i++) if (blocks[i]) blocks[i].differs = Math.min(1, blocks[i].differs + (kind === 'removed' ? 1 : differing) / step);
  }
};

/** { status: 'reading' | 'ready' | 'error', progress, ...analysis }. whole: people asked for all the bytes */
export const useAnalysis = (first, second, { whole, path, path_ref }) => {
  const [state, setState] = useState({ status: 'reading' });
  const everything = whole || is_small(first, second);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    analyse(first, second, { whole: everything, path, path_ref, signal, on_progress: progress => !signal.aborted && setState(was => ({ ...was, progress })) }).then(
      result => !signal.aborted && setState({ status: 'ready', key: first, ...result }),
      error => !signal.aborted && setState(was => ({ ...was, status: was.first && was.key === first ? 'ready' : 'error', progress: undefined, error })));
    return () => controller.abort();
  }, [first, second, everything, path, path_ref]);
  return state.key && state.key !== first ? { status: 'reading' } : state;
};

const INFERRED_FROM = 64 * 1024;
const ANY_STRUCT = 'struct {\n  uint32_t a;\n  float b;\n}';
/** The struct in use: people's, else one that makes sense of the records we guess. { text, skip, guess } */
const records_of = (first, { struct, skip: chosen }) => {
  const guess = first?.guesses.find(({ kind }) => kind === 'records') ?? null;
  const skip = Number(chosen ?? guess?.layout.offset ?? 0);
  if (struct) return { text: struct, skip, guess };
  if (!guess) return { text: ANY_STRUCT, skip, guess };
  const head = first.parts[0].bytes;
  return { text: proposed_struct(head.subarray(skip, skip + Math.max(INFERRED_FROM, guess.stride * 64)), guess.stride), skip, guess };
};

/** How the file is read, { layout, chosen, records }: what people chose, else the best guess. And what changed, read that way */
export const useReading = (analysis, { layout: layout_text, struct, skip }) => {
  const { first, second, whole, alignment, found } = analysis;
  const chosen = useMemo(() => (layout_text ? as_layout(layout_text) : null), [layout_text]);
  const records = useMemo(() => records_of(first, { struct, skip }), [first, struct, skip]);
  const guessed = first?.guesses?.find(({ layout, kind }) => layout && kind !== 'records') ?? null;
  const layout = chosen ?? guessed?.layout ?? null;
  // as structs when people gave one, or when it's what the file looks like most
  const as_records = !chosen && (struct || (records.guess && records.guess === first.guesses[0]));
  const explained = useMemo(() => {
    if (!first || !second) return null;
    if (!whole) return explain_sampled(first.parts, second.parts, first.size, second.size, { can_read: can_read_whole(first, second) });
    let parsed = null;
    if (as_records) try { parsed = { struct: parse_struct(records.text), skip: records.skip }; } catch { /* the lens says why */ }
    // a type we aren't sure of would explain nothing
    const known = as_records || (!chosen && (first.format || !(guessed?.confidence >= 0.5))) ? null : layout;
    return explain(first.source.whole, second.source.whole, { alignment, found, layout: known, records: parsed });
  }, [first, second, whole, alignment, found, layout, chosen, guessed, records, as_records]);
  return { layout, chosen, explained, records };
};

/** Components that read a source's bytes render again when more came */
export const useReceived = source => useSyncExternalStore(source?.subscribe ?? never, () => source?.received ?? 0);
const never = () => () => {};
