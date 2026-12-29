// What's read of a file, and when: files can have gigabytes
import { AUTOMATIC, bytes_source, ranged_source, read_parts, sampled_bytes, sampled_parts, window_of } from '../source';

const content = Uint8Array.from({ length: 1_000_000 }, (_, i) => (i * 31 + (i >> 8)) & 255);
const open = (options = {}) => {
  const fetch_range = vi.fn(async (from, to) => content.slice(from, to));
  return { fetch_range, source: ranged_source({ size: content.length, fetch_range, ...options }) };
};

describe('a file read by ranges', () => {
  it('gives the bytes asked, remembers them, and says how many came', async () => {
    const { source, fetch_range } = open();
    const told = vi.fn();
    source.subscribe(told);
    expect(source.peek(70_000, 140_000)).toBeNull();
    expect(await source.read(70_000, 140_000)).toEqual(content.slice(70_000, 140_000));
    // whole blocks, in one request
    expect(fetch_range.mock.calls).toEqual([[65536, 163840]]);
    expect(source.peek(100_000, 100_010)).toEqual(content.slice(100_000, 100_010));
    await source.read(70_000, 80_000);
    expect(fetch_range).toHaveBeenCalledTimes(1);
    expect(source.received).toBe(98304);
    expect(told).toHaveBeenCalled();
  });

  it('asks once for what two readers want, and only for what it misses', async () => {
    const { source, fetch_range } = open({ start: content.slice(0, 65536) });
    await Promise.all([source.read(0, 150_000), source.read(100_000, 150_000)]);
    expect(fetch_range.mock.calls).toEqual([[65536, 163840]]);
  });

  it('stays in the file', async () => {
    const { source } = open();
    expect(await source.read(999_990, 2_000_000)).toEqual(content.slice(999_990));
    expect(await source.read(-5, 3)).toEqual(content.slice(0, 3));
    expect(await source.read(2_000_000, 2_000_001)).toHaveLength(0);
  });

  it('makes requests no larger than what the other side sends', async () => {
    const { source, fetch_range } = open({ largest_request: 128 * 1024 });
    expect(await source.read(0, 1_000_000)).toEqual(content);
    expect(Math.max(...fetch_range.mock.calls.map(([from, to]) => to - from))).toBe(128 * 1024);
    const other = open({ largest_request: 128 * 1024 });
    expect(await other.source.read_whole()).toEqual(content);
    expect(other.source.whole).toEqual(content);
    expect(Math.max(...other.fetch_range.mock.calls.map(([from, to]) => to - from))).toBe(128 * 1024);
  });

  it('says when the file changed under us, and asks again after an error', async () => {
    const { source, fetch_range } = open();
    fetch_range.mockResolvedValueOnce(new Uint8Array(10));
    await expect(source.read(0, 100)).rejects.toThrow('The file is shorter than expected');
    fetch_range.mockRejectedValueOnce(new Error('offline'));
    await expect(source.read(0, 100)).rejects.toThrow('offline');
    expect(await source.read(0, 100)).toEqual(content.slice(0, 100));
  });
});

describe('the parts of a file we read before people ask for all of it', () => {
  it.each([0, 1, 1000, AUTOMATIC, 100_000_000, 50_000_000_000])('of %d bytes', size => {
    const parts = sampled_parts(size);
    for (const [i, [from, to]] of parts.entries()) {
      expect(from).toBeLessThan(to);
      expect(from).toBeGreaterThanOrEqual(i ? parts[i - 1][1] : 0);
    }
    expect(parts.at(-1)?.[1] ?? 0).toBe(size);
    expect(sampled_bytes(size)).toBeLessThan(2_000_000);
    const [from, to] = window_of(size);
    expect(parts.some(([a, b]) => a <= from && b >= to) || size === 0).toBe(true);
  });

  it('of a file that is here', async () => {
    expect(await read_parts(bytes_source(content))).toEqual([{ from: 0, bytes: content }]);
  });
});
