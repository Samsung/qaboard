/**
 * The blocks, streams and parameters of the simulation of a run.
 * Run with: cd webapp && npm test -- simulation
 */
import { blocks_of_run, chain_from, change_label, connections, end_key, param_label, rows_from, run_images, source_of, stream_ends } from '../chain';

const described = [
  { path: ['sensor'], outputs: [{ name: 'raw', file: 'streams/raw.png' }] },
  { path: ['FE', 'denoise'], inputs: [{ name: 'raw' }], outputs: [{ name: 'main', file: 'streams/denoise.png' }, { name: 'noise' }] },
  { path: ['FE', 'sharpen'], inputs: [{ name: 'main' }], outputs: [{ name: 'main', file: 'streams/sharpen.png' }], enabled: false },
  { path: ['color'], inputs: [{ name: 'main' }, { name: 'lut' }], outputs: [{ name: 'rgb' }] },
];
const params = [
  { key: 'run.hw', type: 'Bool', flag: true, label: 'Run HW' },
  { key: 'FE.denoise.strength', type: 'Real' },
  { key: 'sigma', type: 'Real', group: ['FE', 'denoise', 'chroma'] },
  { key: 'awb.gain', type: 'Real' },
];

describe('chain_from', () => {
  it('gives each parameter to its block, flags apart, and the others a block at the end', () => {
    const { blocks, flags, has_streams } = chain_from(described, params);
    expect(flags.map(param_label)).toEqual(['Run HW']);
    expect(has_streams).toBe(true);
    expect(blocks.map(b => b.name)).toEqual(['sensor', 'denoise', 'sharpen', 'color', 'awb']);
    expect(blocks[1].sections.map(s => [s.name, s.params.map(param_label)])).toEqual([['', ['strength']], ['chroma', ['sigma']]]);
    expect(blocks.map(b => b.enabled)).toEqual([true, true, false, true, true]);
  });

  it('without blocks, reads them from the parameters', () => {
    const { blocks, has_streams } = chain_from(undefined, [...params, { key: 'alone', type: 'Real' }]);
    expect(blocks.map(b => b.id)).toEqual(['FE/denoise', 'awb', 'parameters']);
    expect(has_streams).toBe(false);
  });
});

describe('which blocks run', () => {
  const chain = chain_from(described.map(b => ({ ...b, enabled: true, bypass: `${b.path.at(-1)}.bypass` })), [
    ...params, { key: 'stop', type: 'String', stop: true }, { key: 'denoise.bypass', type: 'Bool' }, { key: 'sharpen.bypass', type: 'Bool' },
  ]);

  it('is offered only for the parameters the project has, and not repeated with the others', () => {
    expect(chain.stop).toBe('stop');
    expect(chain.blocks.map(b => b.bypass)).toEqual([undefined, 'denoise.bypass', 'sharpen.bypass', undefined, undefined]);
    expect(chain.blocks.flatMap(b => b.sections.flatMap(s => s.params.map(p => p.key)))).toEqual(['FE.denoise.strength', 'sigma', 'awb.gain']);
  });

  it('stops after the block chosen, or runs them all', () => {
    const after = values => blocks_of_run(chain, values).map(b => b.after_stop);
    expect(after({ stop: 'FE/denoise' })).toEqual([false, false, true, true, true]);
    expect(after({ stop: '' })).toEqual([false, false, false, false, false]);
    expect(after({ stop: 'gone' })).toEqual([false, false, false, false, false]);
  });

  it('reads through a bypassed block', () => {
    const blocks = blocks_of_run(chain, { 'sharpen.bypass': true });
    expect(source_of(blocks, 3, 'main')).toBe(1);
    expect(source_of(blocks_of_run(chain, { 'sharpen.bypass': true, 'denoise.bypass': true }), 3, 'main')).toBe(2);
  });

  it('is said in words in the history', () => {
    expect(change_label(chain, 'stop', 'FE/denoise')).toBe('stop after denoise');
    expect(change_label(chain, 'stop', '')).toBe('no stop');
    expect(change_label(chain, 'denoise.bypass', true)).toBe('bypass denoise');
    expect(change_label(chain, 'denoise.bypass', false)).toBe('no bypass of denoise');
    expect(change_label(chain, 'awb.gain', 2)).toBe(null);
  });
});

describe('the streams', () => {
  const { blocks } = chain_from(described, []);
  it('come from the nearest enabled block before that writes them', () => {
    // sharpen is off: color reads denoise's
    expect(source_of(blocks, 3, 'main')).toBe(1);
    expect(source_of(blocks, 0, 'raw')).toBe(-1);
    const { feeds, missing } = connections(blocks, 3);
    expect([...feeds].map(([index, names]) => [index, [...names]])).toEqual([[1, ['main']]]);
    expect([...missing]).toEqual(['lut']);
  });

  it('link an input to the output it comes from, an output to the inputs that read it', () => {
    const ends = (index, side, name) => [...stream_ends(blocks, { index, side, name })];
    const [denoise_out, color_in] = [end_key({ index: 1, side: 'out', name: 'main' }), end_key({ index: 3, side: 'in', name: 'main' })];
    expect(ends(1, 'out', 'main')).toEqual([denoise_out, end_key({ index: 2, side: 'in', name: 'main' }), color_in]);
    expect(ends(3, 'in', 'main')).toEqual([color_in, denoise_out]);
    // nothing writes it
    expect(ends(3, 'in', 'lut')).toEqual([]);
    // nothing reads these: noise, and what sharpen would write, but it's off
    expect(ends(1, 'out', 'noise')).toEqual([end_key({ index: 1, side: 'out', name: 'noise' })]);
    expect(ends(2, 'out', 'main')).toEqual([end_key({ index: 2, side: 'out', name: 'main' })]);
  });
});

describe('the image of a run', () => {
  const { blocks, stop } = chain_from([
    { path: ['sensor'], inputs: [], outputs: [{ name: 'raw', file: 'raw.png' }] },
    { path: ['FE', 'denoise'], inputs: [{ name: 'raw' }], outputs: [{ name: 'main', file: 'denoise.png' }, { name: 'noise', file: 'noise.png' }], bypass: 'skip' },
    { path: ['color'], inputs: [{ name: 'main' }], outputs: [{ name: 'rgb', file: 'rgb.png' }] },
  ], [{ key: 'stop', type: 'String', stop: true }, { key: 'skip', type: 'Bool' }]);
  const images = values => run_images(blocks_of_run({ blocks, stop }, values));
  const raw = { name: 'raw', file: 'raw.png' };

  it('is what its last block saved', () => {
    expect(images({})).toEqual({ input: raw, output: { name: 'rgb', file: 'rgb.png' }, until: null });
    expect(images({ stop: 'FE/denoise' })).toEqual({ input: raw, output: { name: 'main', file: 'denoise.png' }, until: 'denoise' });
    // it says what the image is, not where the run stopped
    expect(images({ stop: 'FE/denoise', skip: true })).toEqual({ input: raw, output: raw, until: 'sensor' });
  });

  it("starts from the file the first block reads, when the project says it", () => {
    const own = { path: ['isp'], inputs: [{ name: 'raw', file: 'in.raw' }], outputs: [{ name: 'rgb' }] };
    expect(run_images(blocks_of_run(chain_from([own], []), {}))).toEqual({ input: { name: 'raw', file: 'in.raw' }, output: null, until: null });
  });
});

it('groups get a title, again when others came between', () => {
  const at = path => ({ path });
  const rows = rows_from([at(['a']), at(['FE', 'b']), at(['FE', 'c']), at(['d']), at(['FE', 'e'])]);
  expect(rows.map(r => r.group ?? r.block.path.at(-1))).toEqual(['a', 'FE', 'b', 'c', 'd', 'FE', 'e']);
});

describe('sub-chains', () => {
  const stream = name => ({ name });
  const at = (path, inputs, outputs) => ({ path, id: path.join('/'), enabled: true, inputs: inputs.map(stream), outputs: outputs.map(stream) });
  const rows = rows_from([
    at(['sensor'], [], ['raw']), at(['FE', 'black'], ['raw'], ['raw', 'stats']), at(['FE', 'NR', 'denoise'], ['raw'], ['main']), at(['FE', 'sharpen'], ['main', 'lut'], ['main']),
    at(['color'], ['main'], ['rgb']), at(['Tone', 'gamma'], ['rgb'], ['rgb', 'hist']),
  ]);
  const group = name => rows.find(row => row.group === name);

  it('are numbered with their blocks', () => {
    expect(rows.map(row => `${row.number} ${row.group ?? row.block.path.at(-1)}`)).toEqual(
      ['1 sensor', '2 FE', '2.1 black', '2.2 NR', '2.2.1 denoise', '2.3 sharpen', '3 color', '4 Tone', '4.1 gamma']);
    expect(rows.find(row => row.number === '2.2.1').parents).toEqual([group('FE').id, group('NR').id]);
  });

  it('read and write what goes in and out of them', () => {
    expect(group('FE').inputs).toMatchObject([{ name: 'raw', index: 1 }, { name: 'lut', index: 3 }]);
    expect(group('FE').outputs).toMatchObject([{ name: 'main', index: 3 }]);
    // nothing reads it after: what its last block writes
    expect(group('Tone').outputs).toMatchObject([{ name: 'rgb', index: 5 }, { name: 'hist', index: 5 }]);
  });
});
