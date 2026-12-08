// The series of many runs on the same plots (SeriesComparison.jsx): which runs, how they are named and colored, and
// the traces to draw. Pure functions, tested in __tests__/seriesComparison.test.js.
import { smooth } from './series';

// One color per run, or per value of a parameter. Readable on the light and dark themes; runs past the last color
// start again from the first with dotted lines.
export const RUN_COLORS = [
  '#2d72d2', '#d1980b', '#238551', '#cd4246', '#9752fe', '#00a396',
  '#d33d17', '#db2c6f', '#147eb3', '#946638', '#7961db', '#738091',
];
const DASHES = ['solid', 'dot', 'dashdot', 'longdash'];
export const run_style = index => ({ color: RUN_COLORS[index % RUN_COLORS.length], dash: DASHES[Math.floor(index / RUN_COLORS.length) % DASHES.length] });

const is_object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
// what the web app doesn't show as configuration: view hints, regions of interest
const HIDDEN_PARAMS = new Set(['view', 'roi']);

// A run's parameters: the mappings of its configurations, its tuning parameters, then what it reported itself
export const run_params = output => {
  const params = {};
  for (const source of [...(output?.configurations ?? []), output?.extra_parameters, output?.data?.params])
    if (is_object(source))
      for (const [key, value] of Object.entries(source))
        if (!HIDDEN_PARAMS.has(key)) params[key] = value;
  return params;
};

const text = value => typeof value === 'string' ? value : JSON.stringify(value);

// The parameters that tell the runs apart: those that don't have the same value for every run, sorted by name
export const varying_params = outputs => {
  const values = new Map();
  for (const output of outputs)
    for (const [key, value] of Object.entries(run_params(output)))
      values.set(key, (values.get(key) ?? new Set()).add(text(value)));
  const all = outputs.map(run_params);
  return [...values.keys()]
    .filter(key => values.get(key).size > 1 || all.some(params => !(key in params)))
    .sort((a, b) => a.localeCompare(b));
};

// A short name for each run, with only what tells it apart from the others: its input when runs have several, the
// names of its configurations that not all share, and its varying parameters. { [id]: label }
export const run_labels = outputs => {
  const inputs = new Set(outputs.map(output => output.test_input_path));
  const names = outputs.map(output => (output.configurations ?? []).filter(c => typeof c === 'string'));
  const shared = new Set((names[0] ?? []).filter(name => names.every(list => list.includes(name))));
  const varying = varying_params(outputs);
  const labels = {};
  const seen = new Map();
  outputs.forEach((output, index) => {
    const params = run_params(output);
    const parts = [
      ...(inputs.size > 1 ? [output.test_input_path] : []),
      ...names[index].filter(name => !shared.has(name)),
      ...varying.filter(key => key in params).map(key => `${key}=${text(params[key])}`),
      ...(output.platform && outputs.some(o => o.platform !== output.platform) ? [`@${output.platform}`] : []),
    ];
    let label = parts.join(' · ') || output.test_input_path || `run ${output.id}`;
    // runs that only differ by something we don't show
    if (seen.has(label)) label = `${label} · #${output.id}`;
    seen.set(label, true);
    labels[output.id] = label;
  });
  return labels;
};

// The color of each run: its own, or with `color_by` (a parameter) the color of its value, so that the runs that
// share it look alike. { styles: { [id]: {color, dash} }, groups: [{ value, style, ids }] } (groups only with color_by)
export const run_styles = (outputs, color_by) => {
  const styles = {};
  if (!color_by) {
    outputs.forEach((output, index) => { styles[output.id] = run_style(index); });
    return { styles, groups: [] };
  }
  const groups = new Map();
  for (const output of outputs) {
    const params = run_params(output);
    const value = color_by in params ? text(params[color_by]) : '—';
    if (!groups.has(value)) groups.set(value, { value, style: { ...run_style(groups.size), dash: 'solid' }, ids: [] });
    groups.get(value).ids.push(output.id);
    styles[output.id] = groups.get(value).style;
  }
  return { styles, groups: [...groups.values()] };
};

// The names of all the series the runs logged, with how many runs logged each
export const series_counts = models => {
  const counts = {};
  for (const model of models)
    for (const key of Object.keys(model?.series ?? {}))
      counts[key] = (counts[key] ?? 0) + 1;
  return counts;
};

// The traces of one series: a line per run that logged it, in the run's color; its reference run's dashed and
// thinner, in the same color. Hidden runs are left out.
// runs: [{ id, label, style, model, ref_model? }]
export const comparison_traces = (key, { runs, hidden, options, reference_name = 'reference' }) => {
  const traces = [];
  for (const run of runs) {
    if (hidden?.has(run.id)) continue;
    for (const [side, model] of [['ref', run.ref_model], ['new', run.model]]) {
      const series = model?.series?.[key];
      if (!series) continue;
      const is_ref = side === 'ref';
      const name = is_ref ? `${run.label} (${reference_name})` : run.label;
      traces.push({
        x: options.x === 'time' ? series.time : series.step,
        y: smooth(series.value, options.smoothing),
        type: 'scatter',
        mode: series.step.length > 1 ? 'lines' : 'markers',
        name,
        // ours, for highlight_update
        run: run.id,
        is_ref,
        opacity: is_ref ? REF_OPACITY : 1,
        line: { color: run.style.color, width: is_ref ? REF_WIDTH : WIDTH, dash: is_ref ? 'dash' : run.style.dash },
        marker: { color: run.style.color, size: 6 },
        hovertemplate: `%{y:.5g}<extra>${name}</extra>`,
      });
    }
  }
  return traces;
};

const WIDTH = 2;
const REF_WIDTH = 1.5;
const REF_OPACITY = 0.7;

// What changes in a plot's traces when a run is highlighted: its lines are thicker, the others fade. null: as drawn.
// For Plotly.restyle: a plot isn't drawn again when the pointer moves over the runs' list.
export const highlight_update = (traces, highlighted) => {
  const none = highlighted === null || highlighted === undefined;
  return {
    opacity: traces.map(trace => !none && trace.run !== highlighted ? 0.12 : (trace.is_ref ? REF_OPACITY : 1)),
    'line.width': traces.map(trace => trace.is_ref ? REF_WIDTH : (!none && trace.run === highlighted ? 3 : WIDTH)),
  };
};

// What people chose in the comparison, kept in the page's address (controls.series_comparison) so that a reload or a
// shared link shows the same: the runs hidden, { hidden: [ids] }, or those shown, { only: [ids] } (then runs that show
// up later, e.g. while the batch goes on, stay hidden); color_by: a parameter; with_reference: true.
// From the address: anything, what isn't of the expected type is dropped.
export const clean_comparison_choice = choice => {
  if (!choice || typeof choice !== 'object' || Array.isArray(choice)) return {};
  const ids = value => Array.isArray(value) ? value.filter(id => typeof id === 'number' || typeof id === 'string') : undefined;
  const clean = {};
  if (ids(choice.only)) clean.only = ids(choice.only);
  else if (ids(choice.hidden)?.length) clean.hidden = ids(choice.hidden);
  if (typeof choice.color_by === 'string' && choice.color_by) clean.color_by = choice.color_by;
  if (choice.with_reference === true) clean.with_reference = true;
  return clean;
};

const same_id = id => other => String(other) === String(id);

// The runs of `run_ids` the choice hides: a Set
export const hidden_runs = (choice, run_ids) => choice.only
  ? new Set(run_ids.filter(id => !choice.only.some(same_id(id))))
  : new Set(run_ids.filter(id => (choice.hidden ?? []).some(same_id(id))));

// The choice once a run is hidden, or shown again: the way people chose so far, the runs hidden or those shown
export const toggle_run = (choice, id) => {
  const { only, hidden = [], ...rest } = choice;
  const toggled = list => list.some(same_id(id)) ? list.filter(other => !same_id(id)(other)) : [...list, id];
  if (only) return { ...rest, only: toggled(only) };
  const next = toggled(hidden);
  return next.length > 0 ? { ...rest, hidden: next } : rest;
};
