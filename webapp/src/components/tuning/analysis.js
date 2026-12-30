// What the web app understands of a batch where runs differ by their parameters, without `qa optimize`: a grid, a
// sampling, runs started by hand with other values... Pure functions, for TuningReport.jsx. Automated tunings are in
// optimization.js.
//
// The unit is the *parameter set*: the runs that share the same values of the parameters that change in the batch.
// Each parameter set usually ran on several tests (an input with its configurations): its metrics are aggregated over
// them, so that a set that ran on more tests doesn't weigh more.
import { INPUT_REGION, describes_input, with_area } from '../../utils/runArea';
import { is_pipeline } from "../../utils/runName";
import { is_number } from '../../utils/types';

const is_plain = v => typeof v === 'object' && v !== null && !Array.isArray(v);
const MISSING = '\u0000';
const value_key = v => v === undefined ? MISSING : JSON.stringify(v);

// {a: {b: 1}, c: [1, 2]} => {"a.b": 1, c: [1, 2]}: nested settings by their dotted name, lists as one value
export const flatten = (params, prefix = '', flat = {}) => {
  for (const [key, value] of Object.entries(params ?? {})) {
    const name = prefix ? `${prefix}.${key}` : key;
    if (is_plain(value)) flatten(value, name, flat);
    else flat[name] = value;
  }
  return flat;
};

// A value in a test's name: long ones (command lines) cut in the middle
export const short_value = (value, max = 60) => {
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  return text.length <= max ? text : `${text.slice(0, max / 2 - 1)}…${text.slice(-(max / 2 - 1))}`;
};

// which annotations a run got: '' when it got none
const annotations_of = output => {
  const used = output.data?.annotations_used;
  return used ? `${used.version}:${used.digest}` : '';
};

const average = values => values.reduce((a, b) => a + b, 0) / values.length;
const median = values => {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = sorted.length >> 1;
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};
export const aggregations = { average, median };

const test_key = (output, flat, is_varying) => {
  const fixed = Object.entries(flat).filter(([name]) => !is_varying.has(name)).sort(([a], [b]) => a.localeCompare(b));
  const configurations = (output.configurations ?? []).filter(c => typeof c === 'string');
  return { key: JSON.stringify([output.test_input_path, configurations, fixed]), configurations };
};

// The parameters that change which describe the input rather than how it's processed: [{name, reason}]
// - 'annotation': from the configuration that says which annotation the run is about
// - 'region': named like a region of the input
// - 'per_test': not numbers, and most of their values ran on a single test, e.g. a command line written for each
//   image, with its crop. Numbers are left alone: a random search tries new values on each test.
const input_like = (runs, changing) => {
  const is_changing = new Set(changing.map(p => p.name));
  const tests = runs.map(({ output, flat }) => test_key(output, flat, is_changing).key);
  const nb_tests = new Set(tests).size;
  const describes = describes_input(runs.map(({ output }) => output));
  const found = [];
  for (const p of changing) {
    const reason = describes(p.name);
    if (reason) {
      found.push({ name: p.name, reason });
      continue;
    }
    if (nb_tests < 2 || [...p.values.values()].every(is_number)) continue;
    const tests_of = new Map();
    runs.forEach(({ flat }, i) => {
      const value = value_key(flat[p.name]);
      if (!tests_of.has(value)) tests_of.set(value, new Set());
      tests_of.get(value).add(tests[i]);
    });
    const single = [...tests_of.values()].filter(t => t.size === 1).length;
    if (single >= 0.75 * tests_of.size) found.push({ name: p.name, reason: 'per_test' });
  }
  return found;
};

const is_done = o => !o.is_pending && !o.is_running && !o.is_failed && !o.deleted;

// The batch's parameter sets, the parameters that change between them, and the tests they ran on.
// - parameters: [{name, type: integer|real|categorical, values, low, high, log, choices, has_default}], the most varied first.
//   `has_default`: some runs don't set it, and use the code's default.
// - sets: [{id, key, params, all_params, tests: Map(test => run), runs, done, failed, pending, metrics, counts}]
// - tests: the tests' keys; `names[test]` is how to call them
// - confounded: no test ran with 2 parameter sets: we can't tell the parameters' effect from the tests'
// - relabeled: how many tests weren't scored against the same annotations with every parameter set
// - inputs: [{name, reason: annotation|region|per_test}], settings that change but describe the input (the annotation
//   a run is about, a crop, a region, a command line made for each image): part of the test, not parameters
export const analyze = (outputs, { aggregation = 'average' } = {}) => {
  const aggregate = aggregations[aggregation] ?? average;
  // in the order the runs were made, whatever the page sorts them by: a parameter set keeps its number
  const by_id = (a, b) => (typeof a.id === 'number' && typeof b.id === 'number' ? a.id - b.id : 0);
  const candidates = (outputs ?? []).filter(o => o && o.output_type !== 'optim_iteration');
  // A pipeline next to the runs it started isn't one more parameter set: its "parameters" are its steps
  const non_pipelines = candidates.filter(o => !is_pipeline(o));
  const runs = (non_pipelines.length > 0 ? non_pipelines : candidates).sort(by_id).map(o => ({ output: o, flat: flatten(o.params) }));

  // which parameters change
  const seen = new Map();
  for (const { flat } of runs)
    for (const [name, value] of Object.entries(flat)) {
      if (!seen.has(name)) seen.set(name, new Map());
      seen.get(name).set(value_key(value), value);
    }
  const changing = [...seen.entries()]
    .map(([name, values]) => ({ name, values, has_default: runs.some(r => !(name in r.flat)) }))
    .filter(p => p.values.size + (p.has_default ? 1 : 0) > 1);
  // Some of them say what runs on, not how: a crop, a region of interest, a command line made for each input. They are
  // part of the test: as parameters, they would make sets nobody tuned, and sliders that change the input
  const inputs = input_like(runs, changing);
  const varying = changing.filter(p => !inputs.some(i => i.name === p.name));
  const parameters = varying.map(({ name, values, has_default }) => {
    const all = [...values.values()];
    if (all.every(is_number)) {
      const sorted = [...all].sort((a, b) => a - b);
      const low = sorted[0], high = sorted[sorted.length - 1];
      return {
        name, type: sorted.every(Number.isInteger) ? 'integer' : 'real', values: sorted, low, high,
        // values over orders of magnitude read better on a log scale
        log: low > 0 && high / low >= 100 && sorted.length > 2,
        has_default, inferred: true,
      };
    }
    return { name, type: 'categorical', values: all, choices: all, has_default, inferred: true };
  }).sort((a, b) => b.values.length - a.values.length || a.name.localeCompare(b.name));
  const names = parameters.map(p => p.name);
  const is_varying = new Set(names);

  // the tests, and the parameter sets
  const tests = new Map();
  const sets = new Map();
  for (const { output, flat } of runs) {
    const { key: test, configurations } = test_key(output, flat, is_varying);
    if (!tests.has(test)) {
      // the test's own crop, region... tell its runs apart from those of other regions of the same input
      const own = inputs.filter(i => i.name in flat && !i.name.startsWith(`${INPUT_REGION}.`)).map(i => short_value(flat[i.name]));
      const input = with_area(String(output.test_input_path ?? ''), output);
      tests.set(test, [configurations.length ? `${input} · ${configurations.join(' ')}` : input, ...own].join(' · '));
    }
    const params = Object.fromEntries(names.filter(name => name in flat).map(name => [name, flat[name]]));
    const key = JSON.stringify(names.map(name => value_key(flat[name])));
    if (!sets.has(key))
      sets.set(key, { key, params, all_params: output.params ?? {}, tests: new Map(), runs: 0, done: 0, failed: 0, pending: 0 });
    const set = sets.get(key);
    set.runs += 1;
    if (output.is_failed) set.failed += 1;
    else if (output.is_pending || output.is_running) set.pending += 1;
    if (is_done(output)) {
      set.done += 1;
      set.tests.set(test, output);
    }
  }
  const all_sets = [...sets.values()].map((set, index) => {
    const values = {};
    for (const output of set.tests.values())
      for (const [metric, value] of Object.entries(output.metrics ?? {}))
        if (is_number(value)) (values[metric] ??= []).push(value);
    return {
      ...set,
      id: index + 1,
      // the code's defaults: none of the parameters that change is set
      is_default: Object.keys(set.params).length === 0,
      metrics: Object.fromEntries(Object.entries(values).map(([metric, v]) => [metric, aggregate(v)])),
      counts: Object.fromEntries(Object.entries(values).map(([metric, v]) => [metric, v.length])),
    };
  });

  const per_test = new Map();
  for (const set of all_sets)
    for (const test of set.tests.keys()) per_test.set(test, (per_test.get(test) ?? 0) + 1);
  // tests whose parameter sets weren't all scored against the same annotations: someone changed them between two runs
  const relabeled = [...per_test].filter(([test, n]) => n > 1 && new Set(all_sets.filter(set => set.tests.has(test)).map(set => annotations_of(set.tests.get(test)))).size > 1).length;
  const metrics = new Set(all_sets.flatMap(set => Object.keys(set.metrics)));
  return {
    parameters,
    sets: all_sets,
    tests: [...tests.keys()],
    names: Object.fromEntries(tests),
    metrics: [...metrics],
    aggregation: aggregations[aggregation] ? aggregation : 'average',
    runs: {
      total: runs.length,
      done: all_sets.reduce((n, s) => n + s.done, 0),
      failed: all_sets.reduce((n, s) => n + s.failed, 0),
      pending: all_sets.reduce((n, s) => n + s.pending, 0),
    },
    relabeled,
    confounded: all_sets.length > 1 && [...per_test.values()].every(n => n < 2),
    inputs,
  };
};

// What to run a parameter set with on other tests: the settings it ran with (`all_params`), without those `inputs` says
// are part of its test (analyze's). Whole: a region whose coordinates change (`roi.x`: all of `roi`), the annotation's
// configuration. Else one test's crop or annotation would be applied to every input.
export const params_to_run = (set, inputs = []) => {
  const dropped = new Set(inputs.map(({ name, reason }) =>
    reason === 'annotation' ? name.split('.')[0]
      : reason === 'region' && name.includes('.') ? name.slice(0, name.lastIndexOf('.'))
        : name));
  if (!dropped.size) return set.all_params;
  // walks the settings like flatten names them
  const keep = (params, prefix) => {
    const kept = {};
    for (const [key, value] of Object.entries(params)) {
      const name = prefix ? `${prefix}.${key}` : key;
      if (dropped.has(name)) continue;
      if (!is_plain(value) || !Object.keys(value).length) kept[key] = value;
      else {
        const inner = keep(value, name);
        if (Object.keys(inner).length) kept[key] = inner;
      }
    }
    return kept;
  };
  return keep(set.all_params ?? {}, '');
};

// A batch is worth analyzing when it has parameter sets to compare
export const is_tuning = analysis => analysis.parameters.length > 0 && analysis.sets.length > 1;

// What a batch is, for the sidebar and the page's banner, without analyzing it twice
const kinds = new WeakMap();
export const tuning_kind = batch => {
  if (!batch?.outputs) return null;
  if (batch.data?.optimization) return { kind: 'automated', evaluations: Object.values(batch.outputs).filter(o => o.output_type === 'optim_iteration').length };
  if (!kinds.has(batch.outputs)) {
    const analysis = analyze(Object.values(batch.outputs));
    kinds.set(batch.outputs, is_tuning(analysis)
      ? { kind: 'manual', analysis, sets: analysis.sets.length, parameters: analysis.parameters.map(p => p.name), tests: analysis.tests.length, has_metrics: analysis.metrics.length > 0 }
      : null);
  }
  return kinds.get(batch.outputs);
};


// The metrics worth comparing parameter sets with: those that change between them. The ones users picked come first.
export const varying_metrics = (analysis, preferred = []) => {
  const changes = metric => new Set(analysis.sets.map(s => s.metrics[metric]).filter(is_number)).size > 1;
  const varying = analysis.metrics.filter(changes);
  return [...preferred.filter(m => varying.includes(m)), ...varying.filter(m => !preferred.includes(m)).sort()];
};

const better_than = goal => goal === 'max' ? (a, b) => a > b : (a, b) => a < b;

// How much of the metric's variation between parameter sets a parameter explains on its own, from 0 to 1 (epsilon squared,
// a less optimistic eta squared: en.wikipedia.org/wiki/Effect_size). Numbers with many values are binned.
// null when there is too little to say: one parameter, or as many groups as parameter sets.
const impact = (parameter, points) => {
  const defined = points.filter(p => p.params[parameter.name] !== undefined || parameter.has_default);
  let group_of = p => value_key(p.params[parameter.name]);
  if (parameter.type !== 'categorical' && parameter.values.length > 6) {
    const bins = Math.max(3, Math.min(5, Math.floor(Math.sqrt(defined.length))));
    const sorted = defined.map(p => p.params[parameter.name]).filter(is_number).sort((a, b) => a - b);
    const edges = Array.from({ length: bins - 1 }, (_, i) => sorted[Math.floor((i + 1) * sorted.length / bins)]);
    group_of = p => is_number(p.params[parameter.name]) ? String(edges.filter(e => p.params[parameter.name] >= e).length) : MISSING;
  }
  const groups = new Map();
  for (const p of defined) {
    const key = group_of(p);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(p.value);
  }
  const n = defined.length, k = groups.size;
  if (k < 2 || n <= k) return null;
  const mean = average(defined.map(p => p.value));
  const total = defined.reduce((sum, p) => sum + (p.value - mean) ** 2, 0);
  if (total <= 0) return 0;
  let within = 0;
  for (const values of groups.values()) {
    const group_mean = average(values);
    within += values.reduce((sum, v) => sum + (v - group_mean) ** 2, 0);
  }
  const between = total - within;
  return Math.min(1, Math.max(0, (between - (k - 1) * within / (n - k)) / total));
};

// Parameter sets none of the others beats on both metrics: [ids]. goals: 'min' or 'max' for each metric.
export const pareto_front = (sets, [mx, my], [gx, gy]) => {
  const points = sets.filter(s => is_number(s.metrics[mx]) && is_number(s.metrics[my]));
  const sign = goal => goal === 'max' ? -1 : 1;
  const cost = s => [sign(gx) * s.metrics[mx], sign(gy) * s.metrics[my]];
  return points.filter(s => {
    const [x, y] = cost(s);
    return !points.some(other => {
      const [ox, oy] = cost(other);
      return ox <= x && oy <= y && (ox < x || oy < y);
    });
  }).map(s => s.id);
};

// Does an axis read better on a log scale? When its values are all positive and span more than a factor of 50, a linear one
// flattens most of them together.
export const can_log = values => values.length > 0 && values.every(v => v > 0);
export const log_by_default = values => can_log(values) && Math.max(...values) / Math.min(...values) > 50;

// The best set on the metric compared, among those that respect a limit on another metric: "the best error under 5,000 nodes".
// - ranked: compare()'s, the best first. limit: the most `metric` can be, or the least when higher is better (goal 'max')
// Of sets as good as each other, the one that is best on the other metric: it's on the Pareto front.
export const best_within = (ranked, compared, { metric, goal, limit }) => {
  const within = ranked.filter(s => is_number(s.metrics[metric]) && (goal === 'max' ? s.metrics[metric] >= limit : s.metrics[metric] <= limit));
  const better = better_than(goal);
  return within.filter(s => s.metrics[compared] === within[0].metrics[compared])
    .reduce((best, s) => best && !better(s.metrics[metric], best.metrics[metric]) ? best : s, null);
};

// The sets to look at test by test: the best, then the others of the Pareto front, then the best of those they beat, at least
// `count`. Without another metric (or when we don't know which way it's better), the best on the metric compared.
// - ranked: compare()'s, the best first. front: ids, pareto_front()'s
export const to_look_at = (ranked, front, count = 8) => {
  const first = ranked.filter((s, index) => index === 0 || front.has(s.id));
  return [...first, ...ranked.filter(s => !first.includes(s)).slice(0, Math.max(0, count - first.length))];
};

// Where to write the dots' names in a scatter plot, so that they cover neither each other nor another dot: a Plotly
// `textposition` per dot, or null when there is no room (its name is in its hover). The first dots choose first.
// width, height: the plot's area in pixels. We don't know its width: a narrow one, names have more room in others.
export const place_names = (dots, { width = 480, height = 240 } = {}) => {
  const pixels = (key, size) => {
    const values = dots.map(d => d[key]);
    const low = Math.min(...values), range = Math.max(...values) - low;
    return value => range > 0 ? (value - low) / range * size : size / 2;
  };
  const to_x = pixels('x', width), to_y = pixels('y', height);
  const marks = dots.map(d => ({ x: to_x(d.x), y: to_y(d.y), w: 10, h: 10 }));
  const covers = (a, b) => Math.abs(a.x - b.x) < (a.w + b.w) / 2 && Math.abs(a.y - b.y) < (a.h + b.h) / 2;
  const placed = [];
  return dots.map(({ name }, i) => {
    const w = 7 * String(name).length, h = 13, { x, y } = marks[i];
    const boxes = {
      'top center': { x, y: y + 13, w, h },
      'bottom center': { x, y: y - 13, w, h },
      'middle right': { x: x + 9 + w / 2, y, w, h },
      'middle left': { x: x - 9 - w / 2, y, w, h },
    };
    const place = Object.keys(boxes).find(p => ![...placed, ...marks.filter((_, k) => k !== i)].some(other => covers(boxes[p], other)));
    if (!place) return null;
    placed.push(boxes[place]);
    return place;
  });
};

// The parameter sets compared on a metric. goal: 'min', 'max', or null when we don't know which way is better: then
// there is no best.
// - ranked: the sets that have the metric on as many tests as the most complete one, the best first. The others are
//   `partial`: comparing their average with the others' wouldn't be fair.
// - wins: on how many of the tests the best set ran, it is the best (or tied)
// - regrets: per test, how far the best set is from that test's own best: [{test, value, best, set}], the worst first
export const compare = (analysis, metric, goal) => {
  const with_metric = analysis.sets.filter(s => is_number(s.metrics[metric]));
  const coverage = Math.max(0, ...with_metric.map(s => s.counts[metric]));
  const complete = with_metric.filter(s => s.counts[metric] === coverage);
  const partial = with_metric.filter(s => s.counts[metric] < coverage);
  const better = goal ? better_than(goal) : null;
  const ranked = better ? [...complete].sort((a, b) => better(a.metrics[metric], b.metrics[metric]) ? -1 : better(b.metrics[metric], a.metrics[metric]) ? 1 : a.id - b.id) : complete;
  const best = better ? ranked[0] ?? null : null;
  const values = complete.map(s => s.metrics[metric]);
  const low = Math.min(...values), high = Math.max(...values);
  const baseline = complete.find(s => s.is_default) ?? null;

  const points = complete.map(s => ({ params: s.params, value: s.metrics[metric] }));
  const importances = analysis.parameters.length >= 2
    ? Object.fromEntries(analysis.parameters.map(p => [p.name, impact(p, points)]).filter(([, v]) => v !== null))
    : {};

  let wins = null, regrets = [];
  if (best && coverage > 1) {
    wins = 0;
    for (const [test, output] of best.tests) {
      const value = output.metrics?.[metric];
      if (!is_number(value)) continue;
      let test_best = { value, set: best };
      for (const other of complete) {
        const v = other.tests.get(test)?.metrics?.[metric];
        if (is_number(v) && better(v, test_best.value)) test_best = { value: v, set: other };
      }
      if (test_best.set === best) wins += 1;
      else regrets.push({ test, value, best: test_best.value, set: test_best.set });
    }
    regrets.sort((a, b) => Math.abs(b.value - b.best) - Math.abs(a.value - a.best));
  }
  return {
    metric, goal: goal ?? null, coverage, ranked, partial, best, baseline,
    worst: better ? ranked[ranked.length - 1] ?? null : null,
    low: values.length ? low : null, high: values.length ? high : null,
    // how much the choice of parameters matters, relative to the metric's size
    spread: values.length > 1 && Math.max(Math.abs(low), Math.abs(high)) > 0 ? (high - low) / Math.max(Math.abs(low), Math.abs(high)) : 0,
    importances, wins, regrets,
  };
};

// The best parameters of a batch on the first metric that tells which way is better, for a sentence on its results. null when
// that would mislead: runs that aren't finished, tests that differ between the sets, or a metric that hardly changes.
// - metrics: the project's, the most important first. goal_of(metric): 'min', 'max' or null
// - another: the next metric, when its best parameters are others and choosing is a trade-off
export const best_of = (analysis, metrics, goal_of) => {
  if (analysis.runs.pending > 0 || analysis.confounded) return null;
  const compared = varying_metrics(analysis, metrics).filter(m => metrics.includes(m) && goal_of(m))
    .map(m => compare(analysis, m, goal_of(m))).filter(c => c.best && c.ranked.length > 1 && c.spread >= 0.005);
  const [first, second] = compared;
  if (!first) return null;
  const value = first.best.metrics[first.metric];
  // of sets as good as each other, the best on the next metric
  const set = (second && second.ranked.find(s => s.metrics[first.metric] === value && first.ranked.includes(s))) ?? first.best;
  const another = second && second.best.metrics[second.metric] !== set.metrics[second.metric] ? second.metric : null;
  return { metric: first.metric, set, value, worst: first.worst.metrics[first.metric], wins: set === first.best ? first.wins : null, tests: first.coverage, another };
};

// The tests of the commit's CI that a tuning's batch didn't run on: the best parameters may be worse there.
// { untried, tests, batches }: how many, of how many, and the names of the batches they come from (`qa batch <name>`).
// null when it ran on all of them, or when we can't tell. Tests are inputs, whatever their configurations.
const is_test = output => !!output.test_input_path && output.test_input_path !== 'PIPELINE' && !['batch', 'pipeline', 'optim_iteration'].includes(output.output_type);
export const untried_ci_tests = (batch, commit) => {
  const ci = commit?.batches?.default;
  if (!batch || !ci || batch.label === ci.label) return null;
  // all its runs: a filter doesn't change what it tried
  const tried = new Set(Object.values(batch.outputs ?? {}).filter(is_test).map(o => o.test_input_path));
  const ci_runs = Object.values(ci.outputs ?? {}).filter(is_test);
  const tests = new Set(ci_runs.map(o => o.test_input_path));
  const runs = ci_runs.filter(o => !tried.has(o.test_input_path));
  if (tried.size === 0 || runs.length === 0) return null;
  return {
    untried: new Set(runs.map(o => o.test_input_path)).size,
    tests: tests.size,
    batches: [...new Set(runs.map(o => o.data?.batch).filter(Boolean))].sort(),
  };
};

// Two parameter sets, test by test: on how many `a` gets a better, a worse value than `b`
export const against = (a, b, metric, goal) => {
  const better = better_than(goal);
  let wins = 0, losses = 0;
  for (const [test, output] of a.tests) {
    const value = output.metrics?.[metric], other = b.tests.get(test)?.metrics?.[metric];
    if (!is_number(value) || !is_number(other)) continue;
    if (better(value, other)) wins += 1;
    else if (better(other, value)) losses += 1;
  }
  return { better: wins, worse: losses };
};

// What the comparison tells users, and what they could do next, most important first: [{kind, intent, ...details}].
// TuningReport.jsx writes the sentences.
// - second: the comparison on the metric of the trade-offs: what matters there matters, even when `comparison`'s metric doesn't move
// - untried: the CI's tests it didn't run on (untried_ci_tests)
export const insights = (analysis, comparison, second = null, untried = null) => {
  const found = [];
  const { best, ranked, importances } = comparison;
  if (analysis.runs.failed > 0)
    found.push({ kind: 'failed', intent: 'warning', runs: analysis.runs.failed, sets: analysis.sets.filter(s => s.failed > 0).length });
  if (analysis.runs.pending > 0)
    found.push({ kind: 'pending', intent: 'primary', runs: analysis.runs.pending });
  if (analysis.confounded)
    found.push({ kind: 'confounded', intent: 'warning' });
  if (analysis.relabeled > 0)
    found.push({ kind: 'relabeled', intent: 'warning', tests: analysis.relabeled });
  if (comparison.partial.length > 0 && analysis.runs.pending === 0)
    found.push({ kind: 'partial', intent: 'warning', sets: comparison.partial.length, coverage: comparison.coverage });
  if (!best || ranked.length < 2) return found;

  // nothing to choose: the metric is the same whatever the parameters
  if (comparison.spread < 0.005) {
    found.push({ kind: 'flat', intent: 'none', spread: comparison.spread });
    return found;
  }

  // the best value is the lowest or highest tried: better ones may be further
  for (const parameter of analysis.parameters) {
    if (parameter.type === 'categorical' || parameter.values.length < 3) continue;
    const value = best.params[parameter.name];
    if (!is_number(value)) continue;
    if ((importances[parameter.name] ?? 1) < 0.1) continue;
    if (value === parameter.low) found.push({ kind: 'edge', intent: 'warning', name: parameter.name, side: 'low', value, parameter });
    else if (value === parameter.high) found.push({ kind: 'edge', intent: 'warning', name: parameter.name, side: 'high', value, parameter });
  }

  // the best on average isn't the best everywhere
  if (comparison.wins !== null && comparison.coverage >= 3 && comparison.wins < comparison.coverage / 2)
    found.push({ kind: 'tests_disagree', intent: 'none', wins: comparison.wins, tests: comparison.coverage, worst: comparison.regrets[0] ?? null });

  // what we can't tell on the second metric (null: too few sets) doesn't count against the first
  const weak = Object.entries(importances).filter(([name, v]) => v < 0.05 && !(second?.importances[name] >= 0.05)).map(([name]) => name);
  if (ranked.length >= 8 && weak.length > 0 && weak.length < Object.keys(importances).length)
    found.push({ kind: 'unimportant', intent: 'none', names: weak, metrics: [comparison.metric, ...(second ? [second.metric] : [])] });

  // tuned on some of the CI's tests, or on one: the best parameters may only be the best there
  if (untried)
    found.push({ kind: 'untried_tests', intent: 'none', ...untried });
  else if (analysis.tests.length === 1)
    found.push({ kind: 'one_test', intent: 'none' });

  // a search would try more values than a grid, where it matters. Choices have nothing between them: only the combinations left
  const between = analysis.parameters.some(p => p.type !== 'categorical');
  const combinations = analysis.parameters.reduce((n, p) => n * (p.values.length + (p.has_default ? 1 : 0)), 1);
  if (between || analysis.sets.length < combinations)
    found.push({ kind: 'automate', intent: 'primary', sets: ranked.length, between });
  return found;
};

// The search space an automated tuning would start from: the ranges and values this batch tried, a bit wider when the
// best value is at an edge. As rows for optimize_config.js: [{kind, name, low, high, log} or {kind, name, categories}]
export const as_search_space = (analysis, comparison) => analysis.parameters.map(p => {
  if (p.type === 'categorical' || p.values.length < 2 || p.low === p.high)
    return { kind: 'Categorical', name: p.name, categories: p.values };
  let { low, high } = p;
  const best = comparison?.best?.params[p.name];
  const widen = (from, to) => p.log ? from * (from / to) ** 0.5 : from + (from - to) * 0.5;
  if (best === low && p.values.length >= 3) low = widen(low, high);
  if (best === high && p.values.length >= 3) high = widen(high, low);
  if (p.type === 'integer') return { kind: 'Integer', name: p.name, low: Math.floor(low), high: Math.ceil(high), log: false };
  return { kind: 'Real', name: p.name, low: Number(low.toPrecision(6)), high: Number(high.toPrecision(6)), log: p.log };
});

// A filter of the commit page that shows a parameter set's runs. The filter's words are regular expressions matched on
// the runs' parameters as JSON without quotes: `threshold:0.3` alone would also match 0.35.
const escape_regex = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
export const set_filter = set => Object.entries(set.params)
  .filter(([, value]) => ['number', 'boolean'].includes(typeof value) || (typeof value === 'string' && /^[^\s"]+$/.test(value)))
  .map(([name, value]) => `${escape_regex(name.split('.').pop())}:${escape_regex(String(value))}[,}]`)
  .join(' ');
