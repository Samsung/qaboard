/**
 * The blocks, streams and parameters of the simulation of a run.
 * Run with: cd webapp && npm test -- simulation
 */
import { chain_from, connections, input_streams, param_label, rows_from, source_of } from '../chain';

const described = [
  { path: ['sensor'], outputs: [{ name: 'raw', file: 'streams/raw.png' }] },
  { path: ['FE', 'denoise'], inputs: [{ name: 'raw' }], outputs: [{ name: 'main', file: 'streams/denoise.png' }, { name: 'noise' }] },
  { path: ['FE', 'sharpen'], inputs: [{ name: 'main' }], outputs: [{ name: 'main', file: 'streams/sharpen.png' }], enabled: false },
  { path: ['color'], inputs: [{ name: 'main' }, { name: 'lut' }], outputs: [{ name: 'rgb' }] },
];
const params = [
  { key: 'run.hw', type: 'Bool', flag: true, label: 'Run HW' },
  { key: 'FE.denoise.strength', type: 'Real' },
  { key: 'sigma', type: 'Real', path: ['FE', 'denoise', 'chroma'] },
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

describe('the streams', () => {
  const { blocks } = chain_from(described, []);
  it('come from the nearest enabled block before that writes them', () => {
    // sharpen is off: color reads denoise's
    expect(source_of(blocks, 3, 'main')).toBe(1);
    expect(source_of(blocks, 0, 'raw')).toBe(-1);
    const { feeds, missing, used } = connections(blocks, 3);
    expect([...feeds].map(([index, names]) => [index, [...names]])).toEqual([[1, ['main']]]);
    expect([...missing]).toEqual(['lut']);
    expect(used.size).toBe(0);
    expect([...connections(blocks, 1).used]).toEqual(['main']);
  });

  it('are shown from where their source saved them', () => {
    expect(input_streams(blocks, 3)).toEqual([{ name: 'main', from: 'denoise', file: 'streams/denoise.png' }, { name: 'lut', from: null, file: null }]);
  });
});

it('groups get a title, again when others came between', () => {
  const at = path => ({ path });
  const rows = rows_from([at(['a']), at(['FE', 'b']), at(['FE', 'c']), at(['d']), at(['FE', 'e'])]);
  expect(rows.map(r => r.group ?? r.block.path.at(-1))).toEqual(['a', 'FE', 'b', 'c', 'd', 'FE', 'e']);
});
