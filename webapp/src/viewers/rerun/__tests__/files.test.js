// How large recordings are once open, and what the recording viewer does with them.
// Run with: cd webapp && npm test -- rerun
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { download, formatMemory, measure, memoryOf, planFor, summaryStart, uncompressedSize } from '../files';

const recording = new Uint8Array(readFileSync(path.join(import.meta.dirname, '../../../../../tests/fixtures/recordings/new.mcap')));
// a server that knows range requests, or not
const serve = (bytes, { ranges = true } = {}) => vi.fn(async (url, { headers } = {}) => {
  const [, start, end] = /^bytes=(\d*)-(\d*)$/.exec(headers?.Range ?? '') ?? [];
  if (!ranges || start === undefined) return new Response(bytes, { headers: { 'Content-Length': String(bytes.length) } });
  const from = start ? Number(start) : Math.max(0, bytes.length - Number(end));
  return new Response(bytes.slice(from), { status: 206, headers: { 'Content-Range': `bytes ${from}-${bytes.length - 1}/${bytes.length}` } });
});
afterEach(() => vi.unstubAllGlobals());

const MB = 1e6;

describe('the size of recordings', () => {
  it('reads the uncompressed size in the index of an MCAP file', () => {
    const start = summaryStart(recording);
    expect(start).toBeGreaterThan(0);
    const uncompressed = uncompressedSize(recording.slice(start));
    expect(uncompressed / recording.length).toBeGreaterThan(4);
    expect(uncompressed / recording.length).toBeLessThan(7);
  });
  it("isn't known for other files, or without an index", () => {
    expect(summaryStart(new Uint8Array(100))).toBeUndefined();
    expect(summaryStart(recording.slice(0, 1000))).toBeUndefined();
    expect(uncompressedSize(new Uint8Array())).toBeUndefined();
    expect(uncompressedSize(new Uint8Array(100))).toBeUndefined();
  });
  it('is asked with range requests, only the end of the file', async () => {
    vi.stubGlobal('fetch', serve(recording));
    const { size, uncompressed } = await measure('/a.mcap');
    expect(size).toBe(recording.length);
    expect(uncompressed).toBe(uncompressedSize(recording.slice(summaryStart(recording))));
    expect(fetch.mock.calls.every(([, { headers }]) => headers.Range)).toBe(true);
  });
  it('is what we were told when the server has no range requests, or fails', async () => {
    vi.stubGlobal('fetch', serve(recording, { ranges: false }));
    expect(await measure('/a.mcap', { size: 5 * MB })).toEqual({ size: 5 * MB });
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline'); }));
    expect(await measure('/a.mcap')).toEqual({ size: undefined });
  });
  it("isn't asked when we know enough", async () => {
    vi.stubGlobal('fetch', vi.fn());
    expect(await measure('/a.rrd', { size: 900 * MB })).toEqual({ size: 900 * MB });
    expect(await measure('/a.mcap', { size: 1000 })).toEqual({ size: 1000 });
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe('what to open', () => {
  const pair = (new_, reference) => ({ new: { src: '/n.mcap', ...new_ }, reference: { src: '/r.mcap', ...reference } });
  it('is close to the memory we measured (files.js)', () => {
    // MB of WebAssembly memory with these MCAP files, and an .rrd
    for (const [size, uncompressed, measured] of [[258.9, 467.4, 1186], [356, 642.7, 1622], [501.7, 905.6, 2279]]) {
      expect(memoryOf('/a.mcap', { size: size * MB, uncompressed: uncompressed * MB }) / MB / measured).toBeCloseTo(1, 1);
    }
    expect(memoryOf('/a.rrd?v=1', { size: 402 * MB }) / MB / 1755).toBeCloseTo(1, 1);
  });
  it('is both recordings, without asking, when they are small or unknown', () => {
    expect(planFor(pair({ size: 18.4 * MB }, { size: 10.5 * MB }))).toMatchObject({ mode: 'together', ask: false });
    expect(planFor(pair({}, {}))).toMatchObject({ mode: 'together', ask: false });
    expect(planFor({ new: { src: '/n.rrd', size: 60 * MB } })).toMatchObject({ mode: 'together', ask: false });
  });
  it('asks before large ones', () => {
    expect(planFor(pair({ size: 113 * MB }, { size: 113 * MB }))).toMatchObject({ mode: 'together', ask: true });
    expect(planFor({ new: { src: '/n.mcap', size: 113 * MB } })).toMatchObject({ mode: 'together', ask: true });
    // small, but large once uncompressed
    expect(planFor({ new: { src: '/n.mcap', size: 49 * MB, uncompressed: 1000 * MB } })).toMatchObject({ ask: true });
  });
  it('opens them one at a time when both are too much', () => {
    const plan = planFor(pair({ size: 502 * MB }, { size: 502 * MB }));
    expect(plan).toMatchObject({ mode: 'alone', ask: true });
    expect(plan.memory).toBe(plan.files.new.memory);
  });
  it("doesn't open what is too large, the other one still does", () => {
    const plan = planFor(pair({ size: 1004 * MB }, { size: 18 * MB }));
    expect(plan.files.new.too_large).toBe(true);
    expect(plan.files.reference.too_large).toBe(false);
    expect(plan).toMatchObject({ mode: 'together', ask: false });
    expect(planFor(pair({ size: 2e9 }, { size: 2e9 }))).toMatchObject({ ask: false, files: { new: { too_large: true }, reference: { too_large: true } } });
  });
  it('says the memory in round numbers', () => {
    expect(formatMemory(618e6)).toBe('about 600 MB');
    expect(formatMemory(2199e6)).toBe('about 2.2 GB');
  });
});

describe('download', () => {
  it('says how far it is, and gives a URL to open', async () => {
    vi.stubGlobal('fetch', serve(recording));
    const createObjectURL = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    const onProgress = vi.fn();
    expect(await download('/a.mcap', { onProgress })).toBe('blob:x');
    expect(createObjectURL.mock.calls[0][0].size).toBe(recording.length);
    expect(onProgress).toHaveBeenLastCalledWith(recording.length, recording.length);
    createObjectURL.mockRestore();
  });
  it('says what failed', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 404 })));
    await expect(download('/a.mcap')).rejects.toThrow("doesn't have this file");
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 502 })));
    await expect(download('/a.mcap')).rejects.toThrow('HTTP 502');
  });
});
