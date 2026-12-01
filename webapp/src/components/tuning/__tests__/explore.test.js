/**
 * "By parameters": choosing a test's run by its parameters' values.
 * Run with: cd webapp && npm test -- explore
 */
import { distinct_texts } from "../report";
import { differences, explorable, explore, initial_values, neighbours, profile, resolve, valid_values, with_value } from '../explore';

let next_id = 1;
const run = (input, params, metrics, extra = {}) => ({
  id: next_id++, test_input_path: input, configurations: ['base'], params, metrics, ...extra,
});
// 3 thresholds by 2 modes on 2 images
const grid = () => [1, 2, 3].flatMap(threshold => ['fast', 'slow'].flatMap(mode => ['a.jpg', 'b.jpg'].map(input => run(
  input, { threshold, mode }, { loss: (threshold - 2) ** 2 + (mode === 'fast' ? 1 : 0) },
))));

describe('explore', () => {
  it('groups the runs by test, in the order they are shown', () => {
    const outputs = grid();
    const b_first = [...outputs.filter(o => o.test_input_path === 'b.jpg'), ...outputs.filter(o => o.test_input_path === 'a.jpg')];
    const explored = explore(b_first);
    expect(explored.parameters.map(p => [p.name, p.choices])).toEqual([['threshold', [1, 2, 3]], ['mode', ['fast', 'slow']]]);
    expect(explored.tests.map(t => t.name)).toEqual(['b.jpg · base', 'a.jpg · base']);
    expect(explored.tests[0].runs).toHaveLength(6);
    expect(explored.coverage).toBe(1);
  });

  it("is null when the runs don't differ by their parameters", () => {
    expect(explore([run('a.jpg', { x: 1 }, {}), run('b.jpg', { x: 1 }, {})])).toBeNull();
    expect(explore([])).toBeNull();
  });

  it('leaves out parameters that change with the test but not on it', () => {
    // each image has its own exposure, and tried 2 thresholds
    const outputs = [1, 2].flatMap(threshold => [['a.jpg', 10], ['b.jpg', 20]].map(([input, exposure]) => run(input, { threshold, exposure }, {})));
    expect(explore(outputs).parameters.map(p => p.name)).toEqual(['threshold']);
    // each test ran with one parameter set: nothing to choose
    expect(explore([run('a.jpg', { exposure: 10 }, {}), run('b.jpg', { exposure: 20 }, {})])).toBeNull();
  });

  it('says once per batch whether its runs can be shown by parameters', () => {
    const as_batch = (outputs, data = {}) => ({ data, outputs: Object.fromEntries(outputs.map(o => [o.id, o])) });
    expect(explorable(as_batch(grid()))).toBe(true);
    expect(explorable(as_batch([run('a.jpg', { exposure: 10 }, {}), run('b.jpg', { exposure: 20 }, {})]))).toBe(false);
    expect(explorable(as_batch(grid(), { optimization: {} }))).toBe(false);
    expect(explorable(null)).toBe(false);
  });

  it("offers the code's default when some runs don't set a parameter", () => {
    const explored = explore([run('a.jpg', {}, {}), run('a.jpg', { x: 2 }, {}), run('a.jpg', { x: 1 }, {})]);
    expect(explored.parameters[0].choices).toEqual([undefined, 1, 2]);
    const [test] = explored.tests;
    expect(resolve(test, explored.parameters, {}).run.params).toEqual({});
  });
});

describe('resolve', () => {
  it('finds the run with the values wanted', () => {
    const { tests, parameters } = explore(grid());
    const found = resolve(tests[0], parameters, { threshold: 3, mode: 'slow' });
    expect(found.exact).toBe(true);
    expect(found.run.params).toEqual({ threshold: 3, mode: 'slow' });
    expect(found.run.output.test_input_path).toBe('a.jpg');
  });

  it("shows the closest run when a test doesn't have them, keeping the value just moved", () => {
    // threshold 3 only ran in "fast" mode
    const outputs = grid().filter(o => !(o.params.threshold === 3 && o.params.mode === 'slow'));
    const { tests, parameters } = explore(outputs);
    const found = resolve(tests[0], parameters, { threshold: 3, mode: 'slow' }, 'threshold');
    expect(found.exact).toBe(false);
    expect(found.run.params).toEqual({ threshold: 3, mode: 'fast' });
    expect(differences(found.run, parameters, { threshold: 3, mode: 'slow' }).map(d => [d.name, d.wanted, d.shown])).toEqual([['mode', 'slow', 'fast']]);
    // moving the mode instead: the mode is kept, the threshold the closest
    expect(resolve(tests[0], parameters, { threshold: 3, mode: 'slow' }, 'mode').run.params).toEqual({ threshold: 2, mode: 'slow' });
  });
});

describe('values', () => {
  it('start from the parameter set that ran on the most tests', () => {
    const outputs = grid().filter(o => !(o.params.threshold === 1 && o.params.mode === 'fast' && o.test_input_path === 'b.jpg'));
    expect(initial_values(explore(outputs))).toEqual({ threshold: 1, mode: 'slow' });
  });

  it('from the URL keep only the parameters and values tried', () => {
    const { parameters } = explore(grid());
    expect(valid_values({ threshold: 2, mode: 'turbo', other: 1 }, parameters)).toEqual({ threshold: 2 });
    expect(valid_values('nope', parameters)).toBeNull();
    expect(valid_values(null, parameters)).toBeNull();
  });

  it("change one at a time, the default removes the parameter", () => {
    expect(with_value({ a: 1, b: 2 }, 'a', 3)).toEqual({ a: 3, b: 2 });
    expect(with_value({ a: 1, b: 2 }, 'a', undefined)).toEqual({ b: 2 });
  });
});

describe('around the values chosen', () => {
  it('loads ahead the runs one step away along each parameter', () => {
    const { tests, parameters } = explore(grid());
    const next = neighbours(tests[0], parameters, { threshold: 2, mode: 'fast' }).map(r => r.params);
    expect(next).toEqual(expect.arrayContaining([{ threshold: 1, mode: 'fast' }, { threshold: 3, mode: 'fast' }, { threshold: 2, mode: 'slow' }]));
    expect(next).toHaveLength(3);
  });

  it("draws a metric along a parameter, the others as chosen, from exact runs only", () => {
    const outputs = grid().filter(o => !(o.params.threshold === 3 && o.params.mode === 'slow'));
    const { tests, parameters } = explore(outputs);
    const threshold = parameters.find(p => p.name === 'threshold');
    expect(profile(tests[0], parameters, { threshold: 1, mode: 'slow' }, threshold, 'loss')).toEqual([
      { value: 1, metric: 1, current: true },
      { value: 2, metric: 0, current: false },
      { value: 3, metric: undefined, current: false },
    ]);
  });
});

describe('distinct_texts', () => {
  it('shows what tells long values apart, at word boundaries, and leaves short ones alone', () => {
    const cmd = crop => `--input /data/scenes/street.png --crop ${crop} --pipeline full --denoise nlm --sharpen unsharp`;
    expect(distinct_texts([cmd('0,0,640,480'), cmd('640,0,640,480')])).toEqual(['…--crop 0,0,640,480 …', '…--crop 640,0,640,480 …']);
    expect(distinct_texts(['fast', 'slow'])).toEqual(['fast', 'slow']);
    const [only] = distinct_texts(['x'.repeat(100)], 20);
    expect(only).toHaveLength(20);
  });
});
