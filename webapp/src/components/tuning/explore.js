// "By parameters": the runs of a tuning batch, one card per test, where people choose the parameters' values with
// sliders and see that run (ParameterCards.jsx). Pure functions. The parameter sets and the tests are analysis.js's.
//
// Grids are often incomplete (a sampling, runs that failed, values tried by hand): when no run of a test has the
// values chosen, we show the closest one, and say so.
import { analyze } from "./analysis";

const MISSING = '\u0000';
const value_key = v => v === undefined ? MISSING : JSON.stringify(v);

// The values each parameter can take, in order: the code's default first when some runs don't set it.
// [{...parameter, choices: [value | undefined]}]
const with_choices = parameters => parameters.map(p => ({
  ...p,
  choices: [...(p.has_default ? [undefined] : []), ...p.values],
}));

// The batch's tests, each with its runs by parameter set, in the order the page shows the runs.
// null when the runs don't differ by their parameters.
// - parameters: [{name, type, choices, ...}] (analysis.js's, the most varied first)
// - tests: [{test, name, runs: [{set, params, output}]}]
export const explore = outputs => {
  const analysis = analyze(outputs);
  if (analysis.parameters.length === 0 || analysis.sets.length < 2) return null;
  // where each run is on the page, to show the tests in the same order
  const position = new Map((outputs ?? []).map((o, i) => [o?.id, i]));
  const tests = analysis.tests.map(test => {
    const runs = analysis.sets
      .filter(set => set.tests.has(test))
      .map(set => ({ set, params: set.params, output: set.tests.get(test) }));
    const first = Math.min(...runs.map(r => position.get(r.output.id) ?? Infinity));
    return { test, name: analysis.names[test], runs, first };
  }).filter(t => t.runs.length > 0).sort((a, b) => a.first - b.first);
  // Only the parameters a test ran with several values of: a slider for a value that changes with the test, not on
  // it (e.g. each input has its own exposure), would only ever show "the closest run"
  const varies = name => tests.some(t => new Set(t.runs.map(r => value_key(r.params[name]))).size > 1);
  const parameters = with_choices(analysis.parameters.filter(p => varies(p.name)));
  if (parameters.length === 0) return null;
  const coverage = tests.length ? tests.reduce((n, t) => n + t.runs.length, 0) / (tests.length * analysis.sets.length) : 0;
  return { parameters, tests, sets: analysis.sets, coverage, metrics: analysis.metrics };
};

// Whether a batch's Visualizations can show its runs by parameters: for the switch and the banner, once per batch
const explorable_batches = new WeakMap();
export const explorable = batch => {
  const outputs = batch?.outputs;
  if (!outputs || batch.data?.optimization) return false;
  if (!explorable_batches.has(outputs))
    explorable_batches.set(outputs, explore(Object.values(outputs).filter(o => o?.output_type !== 'optim_iteration')) !== null);
  return explorable_batches.get(outputs);
};

const index_of = (parameter, value) => parameter.choices.findIndex(c => value_key(c) === value_key(value));

// How far a run is from the values wanted. The parameter users just moved (`moved`) matters most: they want to see
// that value, even if the others have to change.
const distance = (params, wanted, parameters, moved) => {
  let d = 0;
  for (const p of parameters) {
    const have = index_of(p, params[p.name]);
    const want = index_of(p, wanted[p.name]);
    if (have === want) continue;
    const weight = p.name === moved ? 1000 : 1;
    // numbers: the closest value; categories: any other is as far
    const steps = p.type === 'categorical' || have < 0 || want < 0 ? 1 : Math.abs(have - want) / Math.max(1, p.choices.length - 1);
    d += weight * (1 + steps);
  }
  return d;
};

// The run of a test to show for the values wanted: {run, exact}. `exact`: it has all of them.
// wanted: {name: value}, a parameter without a value wanted is the code's default (undefined).
export const resolve = (test, parameters, wanted, moved) => {
  let best = null, best_d = Infinity;
  for (const run of test.runs) {
    const d = distance(run.params, wanted, parameters, moved);
    if (d < best_d) {
      best = run;
      best_d = d;
    }
  }
  return best && { run: best, exact: best_d === 0 };
};

// The values to start from: those of the parameter set that ran on the most tests, the first tried among them
export const initial_values = ({ sets, tests }) => {
  const count = set => tests.filter(t => t.runs.some(r => r.set === set)).length;
  const set = [...sets].sort((a, b) => count(b) - count(a) || a.id - b.id)[0];
  return { ...set?.params };
};

// Values read from the URL keep only the parameters of the batch, with values it tried
export const valid_values = (values, parameters) => {
  if (!values || typeof values !== 'object' || Array.isArray(values)) return null;
  const valid = {};
  for (const p of parameters)
    if (p.name in values && index_of(p, values[p.name]) >= 0) valid[p.name] = values[p.name];
  return valid;
};

// Choosing another value of a parameter: the others stay what users wanted, even if the run shown had other values
export const with_value = (wanted, name, value) => {
  const next = { ...wanted };
  if (value === undefined) delete next[name];
  else next[name] = value;
  return next;
};

// The runs worth loading ahead: one step away along each parameter, so that moving a slider shows them at once
export const neighbours = (test, parameters, wanted) => {
  const runs = new Set();
  for (const p of parameters) {
    const i = index_of(p, wanted[p.name]);
    for (const j of [i - 1, i + 1]) {
      if (j < 0 || j >= p.choices.length) continue;
      const found = resolve(test, parameters, with_value(wanted, p.name, p.choices[j]), p.name);
      if (found) runs.add(found.run);
    }
  }
  return [...runs];
};

// How a metric changes along one parameter, the others at the values wanted: [{value, metric | undefined, current}].
// Only runs with exactly those values: a curve mixing other runs would mislead.
export const profile = (test, parameters, wanted, parameter, metric) => parameter.choices.map(value => {
  const values = with_value(wanted, parameter.name, value);
  const found = resolve(test, parameters, values);
  const m = found?.exact ? found.run.output.metrics?.[metric] : undefined;
  return { value, metric: typeof m === 'number' && Number.isFinite(m) ? m : undefined, current: value_key(value) === value_key(wanted[parameter.name]) };
});

// The parameters where the run shown differs from the values wanted: [{name, wanted, shown}]
export const differences = (run, parameters, wanted) => parameters
  .filter(p => value_key(run.params[p.name]) !== value_key(wanted[p.name]))
  .map(p => ({ name: p.name, parameter: p, wanted: wanted[p.name], shown: run.params[p.name] }));
