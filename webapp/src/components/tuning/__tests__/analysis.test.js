/**
 * What the web app understands of a batch whose runs differ by their parameters.
 * Run with: cd webapp && npm test -- analysis
 */
import { analyze, compare, insights, is_tuning, tuning_kind, varying_metrics, pareto_front, place_names, can_log, log_by_default, best_within, to_look_at, as_search_space, set_filter, flatten, params_to_run } from '../analysis';
import { filter_batch } from '../../../utils/runFilters';

let next_id = 1;
const run = (input, params, metrics, extra = {}) => ({
  id: next_id++, test_input_path: input, configurations: ['base'], params, metrics, ...extra,
});
// 3 thresholds by 2 modes on 2 images: the loss is lowest at threshold 2, "fast" costs 1, b.jpg is harder
const grid = () => [1, 2, 3].flatMap(threshold => ['fast', 'slow'].flatMap(mode => ['a.jpg', 'b.jpg'].map(input => run(
  input, { threshold, mode },
  { loss: (threshold - 2) ** 2 + (mode === 'fast' ? 1 : 0) + (input === 'b.jpg' ? 10 : 0), time: mode === 'fast' ? 1 : 5 },
))));

describe('analyze', () => {
  it("counts the tests whose sets weren't scored against the same annotations", () => {
    const scored = (input, threshold, digest) => run(input, { threshold }, { loss: threshold }, { data: digest ? { annotations_used: { version: 1, digest, count: 1 } } : {} });
    const mixed = analyze([scored('a.jpg', 1, 'car'), scored('a.jpg', 2, 'van'), scored('b.jpg', 1, 'car'), scored('b.jpg', 2, 'car'), scored('c.jpg', 1, null), scored('c.jpg', 2, 'car')]);
    expect(mixed.relabeled).toBe(2);
    expect(insights(mixed, compare(mixed, 'loss', 'min')).find(i => i.kind === 'relabeled')).toMatchObject({ tests: 2 });
    // each test has its own annotations: that's fine
    expect(analyze([scored('a.jpg', 1, 'car'), scored('a.jpg', 2, 'car'), scored('b.jpg', 1, 'van'), scored('b.jpg', 2, 'van')]).relabeled).toBe(0);
  });

  it('groups runs by the parameters that change, and averages each set over its tests', () => {
    const analysis = analyze([...grid(), run('c.jpg', { threshold: 1, mode: 'fast' }, { loss: 100 }, { is_failed: true })]);
    expect(analysis.parameters.map(p => [p.name, p.type, p.values])).toEqual([
      ['threshold', 'integer', [1, 2, 3]],
      ['mode', 'categorical', ['fast', 'slow']],
    ]);
    expect(analysis.sets).toHaveLength(6);
    expect(analysis.tests).toHaveLength(3);
    expect(analysis.runs).toEqual({ total: 13, done: 12, failed: 1, pending: 0 });
    const best = analysis.sets.find(s => s.params.threshold === 2 && s.params.mode === 'slow');
    expect(best.metrics).toEqual({ loss: 5, time: 5 });
    expect(best.counts.loss).toBe(2);
    expect(is_tuning(analysis)).toBe(true);
    expect(analysis.confounded).toBe(false);
  });

  it('uses the median when asked', () => {
    const outputs = [1, 2, 30].map((loss, i) => run(`${i}.jpg`, { x: 1 }, { loss })).concat(run('0.jpg', { x: 2 }, { loss: 0 }));
    expect(analyze(outputs, { aggregation: 'median' }).sets[0].metrics.loss).toBe(2);
    expect(analyze(outputs).sets[0].metrics.loss).toBe(11);
  });

  it('ignores parameters that never change, and batches without tuning', () => {
    const analysis = analyze([run('a.jpg', { x: 1 }, { loss: 1 }), run('b.jpg', { x: 1 }, { loss: 2 })]);
    expect(analysis.parameters).toEqual([]);
    expect(is_tuning(analysis)).toBe(false);
  });

  it('knows the runs without the parameters as the defaults, and nested parameters by their dotted name', () => {
    expect(flatten({ denoise: { strength: 2 }, lut: [1, 2] })).toEqual({ 'denoise.strength': 2, lut: [1, 2] });
    const analysis = analyze([run('a.jpg', {}, { loss: 3 }), run('a.jpg', { denoise: { strength: 2 } }, { loss: 1 })]);
    expect(analysis.parameters[0]).toMatchObject({ name: 'denoise.strength', has_default: true });
    expect(analysis.sets.find(s => s.is_default).metrics.loss).toBe(3);
    const comparison = compare(analysis, 'loss', 'min');
    expect(comparison.baseline.is_default).toBe(true);
    expect(comparison.best.params).toEqual({ 'denoise.strength': 2 });
  });

  it('says when the parameters only differ between tests', () => {
    const analysis = analyze([run('a.jpg', { x: 1 }, { loss: 1 }), run('b.jpg', { x: 2 }, { loss: 2 })]);
    expect(analysis.confounded).toBe(true);
    expect(insights(analysis, compare(analysis, 'loss', 'min')).map(i => i.kind)).toContain('confounded');
  });

  it("counts what runs on as part of the test, not as a parameter: regions, and values made for each input", () => {
    // a command line written for each image, with its crops: nothing was tuned
    const cmd = (input, crop) => `--input ${input} --crop ${crop} --format raw10 --verbose`;
    const crops = [run('a.jpg', { cmd: cmd('a.jpg', '0,0,640,480') }, { loss: 1 }), run('a.jpg', { cmd: cmd('a.jpg', '640,0,640,480') }, { loss: 2 }),
      run('b.jpg', { cmd: cmd('b.jpg', '0,0,320,240') }, { loss: 3 }), run('b.jpg', { cmd: cmd('b.jpg', '10,10,320,240') }, { loss: 4 })];
    const by_cmd = analyze(crops);
    expect(by_cmd.inputs).toEqual([{ name: 'cmd', reason: 'per_test' }]);
    expect(is_tuning(by_cmd)).toBe(false);
    expect(by_cmd.tests).toHaveLength(4);
    expect(tuning_kind({ outputs: Object.fromEntries(crops.map(o => [o.id, o])) })).toBeNull();

    // a region of interest, with a threshold tuned on each: the threshold is the parameter, each region a test
    const rois = ['a.jpg', 'b.jpg'].flatMap(input => [[0, 0, 10, 10], [5, 5, 10, 10]].flatMap(roi => [1, 2].map(threshold =>
      run(input, { roi, threshold }, { loss: threshold }))));
    const with_roi = analyze(rois);
    expect(with_roi.inputs).toEqual([{ name: 'roi', reason: 'region' }]);
    expect(with_roi.parameters.map(p => p.name)).toEqual(['threshold']);
    expect(with_roi.tests).toHaveLength(4);
    expect(Object.values(with_roi.names)).toContain('a.jpg · base · [5,5,10,10]');
    // even on a single image
    expect(analyze([run('a.jpg', { crop: { x: 0 } }, {}), run('a.jpg', { crop: { x: 9 } }, {})]).inputs).toEqual([{ name: 'crop.x', reason: 'region' }]);
    // a collection's crops: `qa batch` gives each run its region (RunContext.annotation)
    expect(analyze([run('a.jpg', { input_region: { x: 0, y: 0, w: 5, h: 5 } }, {}), run('a.jpg', { input_region: { x: 9, y: 0, w: 5, h: 5 } }, {})]).inputs).toEqual([{ name: 'input_region.x', reason: 'region' }]);
    const crop = (x, labels, threshold) => ({ ...run('a.jpg', { input_region: { x, y: 0, w: 5, h: 5 }, threshold }, {}), extra_parameters: { input_region: { x, y: 0, w: 5, h: 5 }, threshold }, data: { annotations: [{ id: `${x}`, labels }] } });
    expect(Object.values(analyze([crop(0, ['sky'], 1), crop(9, [], 1), crop(0, ['sky'], 2), crop(9, [], 2)]).names)).toEqual(['a.jpg · sky · base', 'a.jpg · 5×5 at (9, 0) · base']);
    // coordinates as their own settings, numbers or not
    const corners = analyze([run('a.jpg', { crop_x: 0, roi_width: 8, threshold: 1 }, {}), run('a.jpg', { crop_x: 9, roi_width: 4, threshold: 1 }, {}),
      run('a.jpg', { crop_x: 0, roi_width: 8, threshold: 2 }, {}), run('a.jpg', { crop_x: 9, roi_width: 4, threshold: 2 }, {})]);
    expect(corners.inputs).toEqual([{ name: 'crop_x', reason: 'region' }, { name: 'roi_width', reason: 'region' }]);
    expect(corners.parameters.map(p => p.name)).toEqual(['threshold']);
    expect(analyze([run('a.jpg', { cropped: 0 }, {}), run('a.jpg', { cropped: 1 }, {})]).inputs).toEqual([]);

    // the annotation a run is about, as its last configuration: its fields are part of the test, even shared by tests
    const annotated = ['a.jpg', 'b.jpg'].flatMap(input => ['car', 'person'].flatMap(label => [1, 2].map(threshold => {
      const annotation = { id: `${input}-${label}`, label };
      return run(input, { annotation, threshold }, { loss: threshold }, { configurations: ['base', { annotation }] });
    })));
    const by_annotation = analyze(annotated);
    expect(by_annotation.inputs).toEqual([{ name: 'annotation.id', reason: 'annotation' }, { name: 'annotation.label', reason: 'annotation' }]);
    expect(by_annotation.parameters.map(p => p.name)).toEqual(['threshold']);
    expect(by_annotation.sets).toHaveLength(2);
    expect(by_annotation.tests).toHaveLength(4);
    expect(Object.values(by_annotation.names)).toContain('b.jpg · base · b.jpg-car · car');
    // without the configuration, a setting named `annotation` is a parameter like the others
    expect(analyze([run('a.jpg', { annotation: 1 }, {}), run('a.jpg', { annotation: 2 }, {})]).parameters.map(p => p.name)).toEqual(['annotation']);

    // values tried on several tests are parameters, even if one ran on a single test
    const modes = [run('a.jpg', { mode: 'fast' }, {}), run('b.jpg', { mode: 'fast' }, {}), run('a.jpg', { mode: 'slow' }, {}),
      run('b.jpg', { mode: 'slow' }, {}), run('a.jpg', { mode: 'exact' }, {})];
    expect(analyze(modes).inputs).toEqual([]);
    expect(analyze(modes).parameters.map(p => p.name)).toEqual(['mode']);
    // numbers too, even new on each test: a random search
    expect(analyze([run('a.jpg', { x: 0.1 }, {}), run('a.jpg', { x: 0.7 }, {}), run('b.jpg', { x: 0.3 }, {}), run('b.jpg', { x: 0.9 }, {})]).inputs).toEqual([]);
  });

  it('leaves the iterations of automated tunings to their own report', () => {
    expect(analyze([{ ...run('a.jpg', { x: 1 }, { objective: 1 }), output_type: 'optim_iteration' }]).sets).toEqual([]);
    expect(tuning_kind({ data: { optimization: true }, outputs: { 1: { output_type: 'optim_iteration' } } })).toEqual({ kind: 'automated', evaluations: 1 });
    expect(tuning_kind({ outputs: Object.fromEntries(grid().map(o => [o.id, o])) })).toMatchObject({ kind: 'manual', sets: 6, tests: 2, has_metrics: true });
    expect(tuning_kind({ outputs: {} })).toBeNull();
  });
});

describe('pipelines', () => {
  const pipeline = params => ({ ...run('PIPELINE', params, {}), output_type: 'pipeline' });

  test('a pipeline is not a parameter set of the runs it started', () => {
    const outputs = [run('a.jpg', {}, { loss: 3 }), run('b.jpg', {}, { loss: 1 }), pipeline({ batch: 'evaluation', label: 'x', run: 'python report.py' })];
    const analysis = analyze(outputs);
    expect(analysis.parameters).toEqual([]);
    expect(analysis.sets).toHaveLength(1);
  });

  test('pipelines tuned together are compared', () => {
    const analysis = analyze([pipeline({ gain: 1, run: 'report.py' }), pipeline({ gain: 2, run: 'report.py' })]);
    expect(analysis.parameters.map(p => p.name)).toEqual(['gain']);
    expect(analysis.sets).toHaveLength(2);
  });
});

describe('compare', () => {
  it('ranks the parameter sets, the best first, whichever way is better', () => {
    const analysis = analyze(grid());
    const comparison = compare(analysis, 'loss', 'min');
    expect(comparison.best.params).toEqual({ threshold: 2, mode: 'slow' });
    expect(comparison.ranked).toHaveLength(6);
    expect(comparison.worst.metrics.loss).toBe(7);
    expect(comparison.wins).toBe(2);
    expect(compare(analysis, 'loss', 'max').best.metrics.loss).toBe(7);
    // without knowing which way is better, there is no best
    expect(compare(analysis, 'loss', null).best).toBeNull();
  });

  it('says how much each parameter matters', () => {
    const { importances } = compare(analyze(grid()), 'time', 'min');
    expect(importances.mode).toBeCloseTo(1);
    expect(importances.threshold).toBe(0);
  });

  it("doesn't rank the sets that miss tests", () => {
    const outputs = grid().filter(o => !(o.params.threshold === 2 && o.params.mode === 'slow' && o.test_input_path === 'b.jpg'));
    const analysis = analyze(outputs);
    const comparison = compare(analysis, 'loss', 'min');
    expect(comparison.partial).toHaveLength(1);
    // it ran on the easy image only: its average of 0 would win
    expect(comparison.best.metrics.loss).toBe(6);
    expect(comparison.partial[0].metrics.loss).toBe(0);
    expect(insights(analysis, comparison).map(i => i.kind)).toContain('partial');
  });

  it('finds the tests where the best on average loses', () => {
    // x=1 is the best on average, but loses on c.jpg
    const outputs = [
      run('a.jpg', { x: 1 }, { loss: 1 }), run('b.jpg', { x: 1 }, { loss: 1 }), run('c.jpg', { x: 1 }, { loss: 5 }),
      run('a.jpg', { x: 2 }, { loss: 3 }), run('b.jpg', { x: 2 }, { loss: 3 }), run('c.jpg', { x: 2 }, { loss: 2 }),
    ];
    const comparison = compare(analyze(outputs), 'loss', 'min');
    expect(comparison.wins).toBe(2);
    expect(comparison.regrets).toHaveLength(1);
    expect(comparison.regrets[0]).toMatchObject({ value: 5, best: 2 });
  });
});

describe('insights', () => {
  const kinds = outputs => {
    const analysis = analyze(outputs);
    return insights(analysis, compare(analysis, 'loss', 'min')).map(i => i.kind);
  };

  it('says when the best value is at the edge of what was tried, and suggests a search', () => {
    const outputs = [1, 2, 3, 4].flatMap(x => ['a.jpg', 'b.jpg'].map(input => run(input, { x }, { loss: 10 - x })));
    const analysis = analyze(outputs);
    const comparison = compare(analysis, 'loss', 'min');
    const found = insights(analysis, comparison);
    expect(found.find(i => i.kind === 'edge')).toMatchObject({ name: 'x', side: 'high', value: 4 });
    expect(found.at(-1).kind).toBe('automate');
    // the search starts wider on the side where the best was
    expect(as_search_space(analysis, comparison)).toEqual([{ kind: 'Integer', name: 'x', low: 1, high: 6, log: false }]);
  });

  it('says when nothing changes the metric, when runs failed, and when one test was used', () => {
    expect(kinds([1, 2, 3].map(x => run('a.jpg', { x }, { loss: 100 + x / 100 })))).toEqual(['flat']);
    expect(kinds([...grid(), run('c.jpg', { threshold: 1, mode: 'fast' }, {}, { is_failed: true })])[0]).toBe('failed');
    expect(kinds([1, 2, 3].map(x => run('a.jpg', { x }, { loss: (x - 2) ** 2 + 1 })))).toEqual(['one_test', 'automate']);
  });
});

describe('what to try next', () => {
  const found = outputs => {
    const analysis = analyze(outputs);
    return insights(analysis, compare(analysis, 'loss', 'min')).find(i => i.kind === 'automate');
  };

  it('has values in between for numbers, only the combinations left for choices', () => {
    expect(found(grid())).toMatchObject({ between: true });
    // three prompts, all tried: nothing is left to search
    const prompts = ['v2', 'v3', 'v4'].flatMap((prompt, i) => ['a', 'b'].map(input => run(input, { prompt }, { loss: 1 + i })));
    expect(found(prompts)).toBeUndefined();
    const choices = (prompt, model, loss) => ['a', 'b'].map(input => run(input, { prompt, model }, { loss }));
    const all = [choices('v2', 's', 1), choices('v2', 'm', 2), choices('v3', 's', 3), choices('v3', 'm', 4)];
    expect(found(all.flat())).toBeUndefined();
    expect(found(all.slice(0, 3).flat())).toMatchObject({ between: false });
  });

  it("doesn't say that a parameter barely matters when the trade-offs' metric moves with it", () => {
    // the batch size drives the CPU, the delay only the latency
    const outputs = [1, 2, 3, 4].flatMap(batch => [0, 1, 2].flatMap(delay => ['a', 'b'].map(input => run(input, { batch, delay }, { loss: 10 / batch, latency: 3 + 4 * delay, other: 10 / batch }))));
    const analysis = analyze(outputs);
    const unimportant = second => insights(analysis, compare(analysis, 'loss', 'min'), second && compare(analysis, second, null)).find(i => i.kind === 'unimportant');
    expect(unimportant()).toMatchObject({ names: ['delay'], metrics: ['loss'] });
    expect(unimportant('latency')).toBeUndefined();
    expect(unimportant('other')).toMatchObject({ names: ['delay'], metrics: ['loss', 'other'] });
  });
});

describe('helpers', () => {
  it('lists the metrics that change between sets, the preferred first', () => {
    const outputs = [...grid()].map(o => ({ ...o, metrics: { ...o.metrics, constant: 1 } }));
    expect(varying_metrics(analyze(outputs), ['time'])).toEqual(['time', 'loss']);
  });

  it('finds the best trade-offs', () => {
    const analysis = analyze(grid());
    const front = pareto_front(analysis.sets, ['loss', 'time'], ['min', 'min']).map(id => analysis.sets.find(s => s.id === id).params);
    expect(front).toEqual(expect.arrayContaining([{ threshold: 2, mode: 'fast' }, { threshold: 2, mode: 'slow' }]));
    expect(front).toHaveLength(2);
  });

  it("runs a set's settings without those of its test: regions, the annotation, values made for each input", () => {
    // each test has its region and annotation, and a command line of its own; only the threshold was tuned
    const outputs = ['a.jpg', 'b.jpg'].flatMap((input, i) => [1, 2].map(threshold => {
      const annotation = { id: input, label: 'car' };
      return run(input, { roi: { x: i, y: 2 * i, w: 8 }, crop_x: i * 4, annotation, cmd: `--in ${input} --crop ${i}`, threshold, gain: { iso: 100, mode: 'auto' } }, { loss: threshold },
        { configurations: ['base', { annotation }] });
    }));
    const analysis = analyze(outputs);
    expect(analysis.parameters.map(p => p.name)).toEqual(['threshold']);
    const [first] = analysis.sets;
    // whole: the region, even its width that didn't change, and the annotation, even its label. The gain stays
    expect(params_to_run(first, analysis.inputs)).toEqual({ threshold: 1, gain: { iso: 100, mode: 'auto' } });
    expect(first.all_params).toHaveProperty('crop_x');
    // nothing to drop: the settings as they ran
    const plain = analyze(grid());
    expect(params_to_run(plain.sets[0], plain.inputs)).toEqual(plain.sets[0].all_params);
  });

  it("filters a parameter set's runs exactly", () => {
    const outputs = [run('a.jpg', { x: 0.3, mode: 'fast' }, {}), run('a.jpg', { x: 0.35, mode: 'fast' }, {}), run('a.jpg', { x: 0.3, mode: 'faster' }, {})];
    const analysis = analyze(outputs);
    const filter = set_filter(analysis.sets[0]);
    const batch = { outputs: Object.fromEntries(outputs.map(o => [o.id, { ...o, configurations_str: '["base"]' }])) };
    expect(filter_batch(batch, filter).outputs).toEqual([String(outputs[0].id)]);
  });

  it('finds the best set within a limit on another metric', () => {
    const sets = [[1, 9000], [2, 4000], [2, 3000], [3, 100]].map(([error, nodes], i) => ({ id: i + 1, metrics: { error, nodes } }));
    const best = (goal, limit) => best_within(sets, 'error', { metric: 'nodes', goal, limit })?.id;
    expect(best('min', 10000)).toBe(1);
    // as good on the error: the smaller one
    expect(best('min', 5000)).toBe(3);
    // the limit itself is within it
    expect(best('min', 100)).toBe(4);
    expect(best('min', 50)).toBeUndefined();
    // at least, when higher is better
    expect(best('max', 9000)).toBe(1);
  });

  it('looks at the Pareto front first, test by test', () => {
    const ranked = Array.from({ length: 12 }, (_, i) => ({ id: i + 1 }));
    const ids = (front, count) => to_look_at(ranked, new Set(front), count).map(s => s.id);
    expect(ids([1, 5, 11])).toEqual([1, 5, 11, 2, 3, 4, 6, 7]);
    // no other metric: the best
    expect(ids([])).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    // a long front is shown whole
    expect(ids([1, 3, 5, 7], 2)).toEqual([1, 3, 5, 7]);
  });

  it('reads values over orders of magnitude on a log scale', () => {
    expect(log_by_default([153, 21940])).toBe(true);
    expect(log_by_default([1, 50])).toBe(false);
    // a log scale can't show them
    expect(can_log([0, 21940])).toBe(false);
    expect(log_by_default([-1, 0.001, 100])).toBe(false);
    expect(log_by_default([])).toBe(false);
  });
});

describe('the names of the dots', () => {
  it('go where they cover neither each other nor another dot', () => {
    // far apart, then three in a row, a few pixels from each other
    expect(place_names([{ x: 0, y: 0, name: '#1' }, { x: 1, y: 1, name: '#2' }])).toEqual(['top center', 'top center']);
    const row = [0.5, 0.52, 0.54].map((x, i) => ({ x, y: 0.5, name: `#${i + 3}` }));
    const places = place_names([{ x: 0, y: 0, name: '#1' }, { x: 1, y: 1, name: '#2' }, ...row]);
    expect(places.slice(2)).toEqual(['top center', 'bottom center', 'top center']);
  });

  it('are left out when there is no room', () => {
    const same = Array.from({ length: 6 }, (_, i) => ({ x: 1, y: 1, name: `#${i}` }));
    expect(place_names([...same, { x: 0, y: 0, name: 'far' }]).filter(Boolean)).toHaveLength(5);
  });
});
