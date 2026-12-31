// The facts the sentence at the top of the page is made from: what a list of averages doesn't say. What moved on how many runs,
// what those that get worse share, runs that are gone, other settings. rules.js says them.
//
// `qa gate` has the same in Python: qaboard/point_of_view/facts.py, tested on the same cases (__tests__/parity.test.js). Change one,
// change the other. Here so that it follows filters: with everything in the page already, nothing to ask the server.
// It's computed each time the runs shown change, for thousands of runs: loop over them once per metric, no more.
import { key_metrics, automatic_metrics } from "../metrics/keyMetrics";
import { compared_values, misses_target, summary_outputs, summary_stats } from "../utils/compare";
import { has_tolerance, within_tolerance } from "../utils/tolerance";
import { previousAttempts } from "../utils/attempts";
import { metric_info } from "../metrics/metricDefinitions";
import { run_ref } from "../utils/runFilters";
import { small_change } from "../selectors/attention";
import { compared_run } from "../utils/annotationsChange";
import { INPUT_REGION, is_region, with_area } from "../utils/runArea";
import { is_object, is_number } from "../utils/types";

// Times measured once move by themselves: small up to this, when the project gives no tolerance
const small_time_change = 0.10;
const time_units = new Set(['s', 'ms', 'us', 'µs', 'μs', 'ns', 'min', 'fps', 'req/s']);
const time_name = /(^|_)(runtime|latency|duration|time|elapsed|throughput|goodput|fps)(_|$)/i;
// of all those the runs have, by importance: benchmarks can have thousands
const max_read = 50;
const max_metrics = 9;
const max_runs = 6;
const max_slices = 4;
const max_value = 30;

const by = value => (a, b) => value(a) - value(b);
const largest = (items, value) => items.reduce((max, item) => max === null || value(item) > value(max) ? item : max, null);
const compare_text = (a, b) => a < b ? -1 : a > b ? 1 : 0;


// ---------------------------------------------------------------- numbers, as text

const without_zeros = text => text.includes('.') ? text.replace(/\.?0+$/, '') : text;

// Python's %g: this many significant digits, 1.2e+06 for the very large and small
const general = (value, digits) => {
  if (value === 0) return '0';
  const [mantissa, exponent] = value.toExponential(digits - 1).split('e');
  const power = Number(exponent);
  if (power >= -4 && power < digits) return without_zeros(value.toFixed(digits - 1 - power));
  return `${without_zeros(mantissa)}e${power < 0 ? '-' : '+'}${String(Math.abs(power)).padStart(2, '0')}`;
};
const signed = (value, text) => value < 0 ? text : `+${text}`;
// three digits are enough for a change
const rounded = value => Number(value.toPrecision(3));

export const number_text = (value, { suffix = '', scale = 1 }) => {
  if (!is_number(value)) return '-';
  const shown = value * scale, size = Math.abs(shown);
  if (Number.isInteger(shown) && size < 1e6) return `${shown}${suffix}`;
  return `${size < 1 || size >= 1e6 ? general(shown, 4) : without_zeros(shown.toFixed(Math.max(0, 3 - Math.trunc(Math.log10(size)))))}${suffix}`;
};

// Whether changes read in the metric's unit: a relative change of a dB or of a percentage says little
const in_units = info => info.change === 'absolute' || ['dB', '%'].includes((info.suffix ?? '').trim());

// In the metric's unit where it's how people think (dB, percentages, counts), else relative
export const change_text = (value, ref, info) => {
  const { suffix = '', scale = 1 } = info;
  const delta = (value - ref) * scale;
  // counts, while they're small enough to picture: 24 fewer tests, but ×60 bytes
  if (!suffix && Number.isInteger(value * scale) && Number.isInteger(ref * scale) && Math.max(Math.abs(value), Math.abs(ref)) * scale < 10_000)
    return signed(delta, `${delta}`);
  if (in_units(info) || ref === 0) return `${signed(delta, general(rounded(delta), 6))}${suffix.trim() === '%' ? ' pts' : suffix}`;
  const relative = 100 * (value - ref) / Math.abs(ref);
  if (relative >= 900 && ref > 0) return `×${general(rounded(value / ref), 6)}`;
  return `${signed(relative, Math.abs(relative) >= 10 ? relative.toFixed(0) : general(relative, 2))}%`;
};

// null without both values. Infinite from 0
const relative_change = (value, ref) => !is_number(value) || !is_number(ref) ? null : ref === 0 ? (value === 0 ? 0 : Math.sign(value) * Infinity) : (value - ref) / Math.abs(ref);

// How big a change is, to compare metrics: relative, capped. 1 dB is about 12% of an amplitude, and five times faster is as big
// as five times slower: 80% less, and 400% more
const size_of = (value, ref, is_db) => Math.min(3, is_db ? Math.abs(value - ref) * 0.12
  : value > 0 && ref > 0 ? Math.abs(Math.log(value / ref)) : Math.abs(relative_change(value, ref)));

// What change_text() writes, to find the largest: 10 pts is more than 8 pts, whatever they were before
const shown_size = ({ value, ref }, absolute) => Math.abs(value - ref) / (absolute || ref === 0 ? 1 : Math.abs(ref));


// ---------------------------------------------------------------- runs

// Kept per run: they're the same objects when users filter or sort
const kept = compute => {
  const cache = new WeakMap();
  return output => {
    if (!cache.has(output)) cache.set(output, compute(output));
    return cache.get(output);
  };
};

// What a run can share with others: the folders of its input, the input, its configurations, and the words of its name:
// steady-high and bursty-high have "high" in common
const traits_of = kept(output => {
  const path = output.test_input_path ?? '';
  const parts = path.split('/');
  const file = parts.pop();
  const folders = parts.map((_, i) => `${parts.slice(0, i + 1).join('/')}/`);
  const stem = file.includes('.') ? file.slice(0, file.lastIndexOf('.')) : file;
  const words = stem.split(/[-_. ]+/).filter(word => word.length > 2 && !/^\d+$/.test(word));
  return new Set([...folders, ...named_configurations(output), path, ...words]);
});
const named_configurations = output => (output.configurations ?? []).filter(c => typeof c === 'string');

// {"p": 1}, with its keys in order: the same settings are the same text
const json_text = value => {
  if (Array.isArray(value)) return `[${value.map(json_text).join(', ')}]`;
  if (value === null || typeof value !== 'object') return JSON.stringify(value) ?? 'null';
  return `{${Object.keys(value).filter(k => value[k] !== undefined).sort().map(k => `${JSON.stringify(k)}: ${json_text(value[k])}`).join(', ')}}`;
};
const setting_text = value => typeof value === 'string' ? value : json_text(value);
const short_setting = value => {
  const text = setting_text(value).trim().replace(/\s+/g, ' ');
  return text.length <= max_value ? text : `${text.slice(0, max_value - 1)}…`;
};
// Without the links shown on the run's card, that runs send as settings: they don't change what runs. Nor the region of the input
// the run is about: it's in its name
const without_badges = settings => {
  if (settings === null || typeof settings !== 'object' || Array.isArray(settings)) return settings;
  return Object.fromEntries(Object.entries(settings).filter(([key, value]) => key !== 'badges' && !(key === INPUT_REGION && is_region(value))));
};
// One entry per setting, by name, like the tags of the runs' cards: {"isp": {"gain": 4}} => {"isp.gain": 4}. A list of values is one
// setting, a list of objects has theirs: "layers[0].type"
const add_leaves = (value, path, leaves) => {
  if (is_object(value) && (Object.keys(value).length > 0 || !path)) {
    for (const [key, v] of Object.entries(value)) if (v !== undefined) add_leaves(v, path ? `${path}.${key}` : key, leaves);
  } else if (Array.isArray(value) && value.some(v => is_object(v) && Object.keys(v).length > 0)) {
    value.forEach((v, i) => add_leaves(v, `${path}[${i}]`, leaves));
  } else leaves.set(path, value);
};
const leaf_settings = (...objects) => {
  const leaves = new Map();
  for (const settings of objects) add_leaves(without_badges(settings), '', leaves);
  return new Map([...leaves].sort(([a], [b]) => compare_text(a, b)));
};
// ["low-light", "isp.gain: 4", "strength=2"]
const settings_texts = output => [
  ...(output.configurations ?? []).flatMap(c => is_object(c) ? [...leaf_settings(c)].map(([key, value]) => `${key}: ${setting_text(value)}`) : [setting_text(c)]),
  ...[...leaf_settings(output.extra_parameters ?? {})].map(([key, value]) => `${key}=${setting_text(value)}`),
];

const input_of = output => with_area(output.test_input_metadata?.label || output.test_input_path, output);

// Its input, with its named configurations when they're enough to tell it from the other runs of this input, else the settings they
// don't all have
const run_name = (output, by_input) => {
  const input = input_of(output) || `run ${run_ref(output)}`;
  const same = by_input.get(input_of(output)) ?? [];
  if (same.length <= 1) return input;
  const names = named_configurations(output).join(', ');
  if (same.filter(o => named_configurations(o).join(', ') === names).length === 1) return `${input} (${names || 'no configuration'})`;
  const others = same.map(o => new Set(settings_texts(o)));
  const details = [
    ...(output.platform && same.some(o => o.platform !== output.platform) ? [output.platform] : []),
    ...settings_texts(output).filter(text => !others.every(settings => settings.has(text))),
  ];
  return details.length > 0 ? `${input} (${details.join(', ')})` : input;
};

// How a run's settings differ from its reference run's: Map(prompt => "prompt v3 instead of v2"). Empty when they're the same
const settings_change = kept(output => {
  const other = output.reference_mismatch, found = new Map();
  if (!other || output.reference_id === undefined) return found;
  const is_other = key => other[key] !== null && other[key] !== undefined;
  if (is_other('platform')) found.set('the platform', `${short_setting(output.platform)} instead of ${short_setting(other.platform)}`);
  // settings with a name, by their name: not the JSON of the configuration they're in
  const named = [];
  if (is_other('configurations')) {
    const both = [output.configurations ?? [], other.configurations];
    const [now, before] = both.map(configurations => configurations.filter(c => !is_object(c)).map(setting_text));
    const added = now.filter(c => !before.includes(c)).map(short_setting), gone = before.filter(c => !now.includes(c)).map(short_setting);
    if (added.length > 0 && gone.length > 0) found.set('the configurations', `${added.join(', ')} instead of ${gone.join(', ')}`);
    else if (added.length + gone.length > 0) found.set('the configurations', `${added.length > 0 ? 'with' : 'without'} ${[...added, ...gone].join(', ')}`);
    named.push(both.map(configurations => leaf_settings(...configurations.filter(is_object))));
  }
  if (is_other('extra_parameters')) named.push([output.extra_parameters ?? {}, other.extra_parameters].map(params => leaf_settings(params)));
  for (const [now, before] of named) {
    for (const key of [...new Set([...now.keys(), ...before.keys()])].sort(compare_text)) {
      if (!before.has(key)) found.set(key, `${key} ${short_setting(now.get(key))}`);
      else if (!now.has(key)) found.set(key, `without ${key}`);
      else if (json_text(now.get(key)) !== json_text(before.get(key))) found.set(key, `${key} ${short_setting(now.get(key))} instead of ${short_setting(before.get(key))}`);
    }
  }
  return found;
});

const counted = names => {
  const counts = new Map();
  for (const name of names) counts.set(name, (counts.get(name) ?? 0) + 1);
  return counts;
};

// What changed in the settings of most runs: with the values when they all have the same
const common_change = changes => {
  if (changes.length === 0) return null;
  const names = [...counted(changes.flatMap(change => [...change.keys()]))].sort((a, b) => b[1] - a[1]).slice(0, 3)
    .filter(([, count]) => count * 2 >= changes.length).map(([name]) => name);
  const texts = names.map(name => [...new Set(changes.filter(change => change.has(name)).map(change => change.get(name)))]);
  if (names.length > 0 && names.length <= 2 && texts.every(t => t.length === 1)) return texts.map(([t]) => t).join(' and ');
  return names.join(', ') || null;
};


// ---------------------------------------------------------------- metrics

const is_time = (key, info) => time_units.has((info.suffix ?? '').trim().toLowerCase()) || time_name.test(key);

// The names that at least two of these runs share, as numbers: { names, of_run: [[number]], runs: [how many have it] }. Metrics are
// all counted with them, without looking at texts again
const shared_traits = outputs => {
  const numbers = new Map(), names = [], runs = [];
  const all = outputs.map(output => [...traits_of(output)].map(name => {
    let number = numbers.get(name);
    if (number === undefined) {
      numbers.set(name, number = names.length);
      names.push(name);
      runs.push(0);
    }
    runs[number] += 1;
    return number;
  }));
  return { names, runs, of_run: all.map(traits => traits.filter(number => runs[number] > 1)) };
};

// What the runs that get worse have in common, that the others don't: { score, slice }, or null.
// compared: the positions of the runs compared on this metric
const find_slice = (compared, worse, traits, label) => {
  if (worse.length < 2 || worse.length === compared.length) return null;
  const count = positions => {
    const counts = new Int32Array(traits.names.length);
    for (const position of positions) for (const number of traits.of_run[position]) counts[number] += 1;
    return counts;
  };
  const bad = count(worse.map(c => c.position)), runs = compared.length === traits.of_run.length ? traits.runs : count(compared);
  let best = null;
  for (let number = 0; number < bad.length; number++) {
    const inside = runs[number], outside = compared.length - inside, inside_worse = bad[number], outside_worse = worse.length - inside_worse;
    if (inside_worse < 2 || outside === 0) continue;
    // fewer of them are enough when no other run gets worse, the more so when there are many
    const enough = outside_worse > 0 ? 0.75 : inside_worse < 4 ? 0.5 : 0.25;
    if (inside_worse / inside < enough || outside_worse / outside > 0.25) continue;
    const ordered = worse.filter(({ position }) => traits.of_run[position].includes(number)).sort(by(c => c.gain));
    const typical = ordered[(ordered.length - 1) >> 1];
    // what has all the bad runs says more than what has only the worst of them
    const score = (inside_worse / worse.length) ** 2 * (inside_worse / inside - outside_worse / outside) * (1 + typical.size);
    if (best === null || score > best.score) best = { score, slice: { name: traits.names[number], metric: label, worse_runs: inside_worse, runs: inside, elsewhere_worse: outside_worse, elsewhere_runs: outside } };
  }
  return best;
};

// Where a metric gets much worse than on the other runs it gets worse on: an input, or a folder
const concentrated = (worse, worst, by_input) => {
  if (worse.length < 3) return null;
  const most = worse.filter(c => c.size * 3 >= worst.size);
  if (most.length === worse.length) return null;
  if (most.length === 1) return run_name(worst.output, by_input);
  const others = worse.filter(c => c.size * 3 < worst.size);
  // the most precise thing they share, that the others don't
  const only = [...traits_of(worst.output)].filter(name => most.every(c => traits_of(c.output).has(name)) && !others.some(c => traits_of(c.output).has(name)));
  return largest(only, name => name.length);
};

// The project's key metrics, else none: we don't guess, as key_metrics() would
export const main_metrics_of = metrics => [metrics?.summary_metrics, metrics?.main_metrics, [metrics?.default_metric]]
  .map(keys => (Array.isArray(keys) ? keys : []).filter(key => typeof key === 'string' && !automatic_metrics.has(key))).find(keys => keys.length > 0) ?? [];

// Those to read, the most important first: that say which way is better, and that runs have numbers of
const metrics_to_read = (metrics, used, outputs) => {
  const { available_metrics } = metrics;
  const ordered = new Set([...main_metrics_of(metrics), ...key_metrics(metrics, { used }), ...key_metrics({ available_metrics }, { used })]);
  const read = [];
  for (const key of ordered) {
    if (read.length === max_read) break;
    const { smaller_is_better } = metric_info(available_metrics, key);
    if (typeof smaller_is_better === 'boolean' && !automatic_metrics.has(key) && outputs.some(o => is_number(o.metrics?.[key]))) read.push(key);
  }
  return read;
};

const missed_reason = (reason, available_metrics) => {
  if (!('metric' in reason)) return String(reason.reason);
  const info = metric_info(available_metrics, reason.metric);
  // "Failed 3 (target 0)": nothing is under it
  const sign = !reason.smaller_is_better ? '≥ ' : reason.target === 0 ? '' : '≤ ';
  return `${info.short_label ?? info.label} ${number_text(reason.value, info)} (target ${sign}${number_text(reason.target, info)})`;
};


/**
 * What there is to say of the runs shown, compared with their reference runs.
 * - new_batch, ref_batch, attention, metrics: as useComparison() has them (compute_batches, compute_config)
 * - reference: what the page calls it, in a sentence: "8 runs of <the reference> are gone"
 * - filtered: these aren't all the runs: none of the reference's is "gone"
 * - same_label: both batches are the same `qa --label`: `qa --label smoke` runs fewer tests than the CI on purpose
 */
export const facts_of = ({ new_batch, ref_batch, attention, metrics, reference = 'the reference', filtered = false, same_label = true }) => {
  const is_run = output => output.output_type !== 'optim_iteration';
  // in the order they were sent: how users sort them doesn't change what we say
  const ids = new Set(new_batch.filtered.outputs);
  const shown = Object.entries(new_batch.outputs).filter(([id, output]) => ids.has(id) && is_run(output)).map(([, output]) => output);
  const ref_runs = Object.values(ref_batch.outputs ?? {}).filter(is_run);
  const outputs = shown.filter(o => !o.is_pending);
  const reference_of = output => ref_batch.outputs?.[output.reference_id];
  const status = !ref_runs.some(o => o.is_pending || !o.is_failed) ? 'missing' : shown.length > outputs.length || ref_runs.some(o => o.is_pending) ? 'running' : 'complete';

  const by_input = Map.groupBy(outputs, input_of);
  const shared = counted(outputs.map(o => o.reference_id));
  const differences = outputs.filter(o => settings_change(o).size > 0);
  // compared with a run that others are compared with too: a tuning's, or a new configuration's. Not the same test
  const unlike = new Set(differences.filter(o => shared.get(o.reference_id) > 1));
  const failed = outputs.filter(o => o.is_failed);
  const new_failures = failed.filter(o => reference_of(o) && !reference_of(o).is_failed);
  const new_misses = outputs.filter(o => attention[o.id]?.kind === 'missed' && reference_of(o) && compared_run(o, reference_of(o)) && !attention[o.id].like_reference);
  // both worked, but they're about another area, or got other annotations
  const matched = outputs.filter(o => !o.is_failed && !unlike.has(o) && reference_of(o) && !reference_of(o).is_failed);
  const compared = matched.filter(o => compared_run(o, reference_of(o)));
  const { available_metrics } = metrics;
  const reason_of = output => attention[output.id].reasons.map(reason => missed_reason(reason, available_metrics)).join(', ');

  const facts = {
    status, reference, runs: shown.length, failed: failed.length, new_failures: new_failures.length,
    known_failures: failed.filter(o => reference_of(o)?.is_failed).length,
    new_misses: new_misses.length, new_miss_reasons: [...new Set(new_misses.map(reason_of))].slice(0, 3),
    added: outputs.filter(o => !reference_of(o)).length,
    removed: status === 'complete' && same_label && !filtered ? ref_runs.length - new Set(outputs.map(o => o.reference_id).filter(id => id !== undefined)).size : 0,
    other_settings: differences.length, unlike: unlike.size, not_compared: matched.length - compared.length, settings_change: common_change(differences.filter(o => !unlike.has(o)).map(settings_change)),
    passed_after_retry: outputs.filter(o => !o.is_failed && previousAttempts(o).some(a => a.status === 'failed' || a.status === 'unfinished')).length,
    metrics: [], others_worse: 0, slices: [], first: [],
  };

  const pairs = compared.map(output => [output.metrics ?? {}, reference_of(output).metrics ?? {}]);
  const traits = shared_traits(compared);
  const summary = summary_outputs(new_batch, ref_batch, { count_failed: metrics.count_failed_runs });
  const main = new Set(main_metrics_of(metrics));
  const worst_runs = new Map(), slices = [];
  for (const key of metrics_to_read(metrics, new_batch.used_metrics, outputs)) {
    const info = metric_info(available_metrics, key);
    const label = info.short_label || info.label || key;
    // with a tolerance, the project said which changes of this time matter
    const tolerated = has_tolerance(info), time = is_time(key, info) && !tolerated;
    const threshold = time ? small_time_change : small_change;
    const is_small = (value, ref, change) => tolerated ? within_tolerance(value, ref, info) : Math.abs(change) <= threshold;
    const absolute = in_units(info), is_db = (info.suffix ?? '').trim() === 'dB';
    const positions = [], worse = [], better = [];
    for (let position = 0; position < pairs.length; position++) {
      const value = pairs[position][0][key], ref = pairs[position][1][key];
      const relative = relative_change(value, ref);
      if (relative === null) continue;
      positions.push(position);
      if (relative === 0 || is_small(value, ref, relative)) continue;
      const gain = info.smaller_is_better ? -relative : relative;
      (gain < 0 ? worse : better).push({ output: compared[position], position, value, ref, gain, size: size_of(value, ref, is_db) });
    }
    const nb_compared = positions.length;
    if (nb_compared === 0) continue;
    worse.sort(by(c => -c.size));
    const worst = worse[0], best = largest(better, c => c.size);
    // by more than the tolerance: a value next to its target crosses it by chance
    const newly_missed = worse.filter(c => misses_target(c.value, info) && !misses_target(c.ref, info)).length;
    const newly_met = better.filter(c => misses_target(c.ref, info) && !misses_target(c.value, info)).length;
    const { new_values, ref_values } = compared_values(summary, { ...info, key });
    const { new_value, ref_value, aggregation } = summary_stats(new_values, ref_values, info);
    const change = relative_change(new_value, ref_value);
    const text_of = c => c && change_text(c.value, c.ref, info);
    const is_main = main.has(key);
    const weight = (is_main ? 1 : 0.3) * (time ? 0.5 : 1);
    const share = some => Math.sqrt(some.length / nb_compared);
    facts.metrics.push({
      key, label, name: info.label || key, better: info.smaller_is_better ? 'lower' : 'higher', main: is_main, time,
      target: is_number(info.target) ? `${info.smaller_is_better ? '≤' : '≥'} ${number_text(info.target, info)}` : null,
      ref: number_text(ref_value, info), new: number_text(new_value, info), change: change === null ? '-' : change_text(new_value, ref_value, info),
      summary: change === null || is_small(new_value, ref_value, change) ? 'same' : (change < 0) === info.smaller_is_better ? 'better' : 'worse',
      aggregation, compared: nb_compared, better_runs: better.length, worse_runs: worse.length,
      worst_change: text_of(largest(worse, c => shown_size(c, absolute))), best_change: text_of(largest(better, c => shown_size(c, absolute))),
      newly_missed, newly_met,
      // the run, or the folder, where it's at least 3 times worse than on the others
      mostly: concentrated(worse, worst, by_input),
      worst_size: worst?.size ?? 0,
      // how much it matters, to order them
      severity: worst ? weight * (worst.size * share(worse) + (newly_missed > 0 ? 1 : 0)) : 0,
      gain: best ? weight * (best.size * share(better) + (newly_met > 0 ? 0.5 : 0)) : 0,
    });
    for (const change of worse) {
      const size = weight * change.size;
      let run = worst_runs.get(change.output);
      if (!run) worst_runs.set(change.output, run = { size, found: [] });
      run.size = Math.max(run.size, size);
      run.found.push({ size, change, info, label });
    }
    const found = find_slice(positions, worse, traits, label);
    if (found) slices.push({ ...found, score: found.score * weight });
  }

  // what moves nowhere and isn't main says nothing. Of the others, what moved most, either way
  const ordered = facts.metrics.filter(m => m.main || m.worse_runs > 0 || m.better_runs > 0)
    .sort((a, b) => b.main - a.main || Math.max(b.severity, b.gain) - Math.max(a.severity, a.gain));
  facts.metrics = ordered.slice(0, max_metrics);
  facts.others_worse = ordered.slice(max_metrics).filter(m => m.worse_runs > 0).length;
  const labels = new Set(facts.metrics.map(m => m.label));
  facts.slices = slices.sort(by(s => -s.score)).map(s => s.slice).filter(s => labels.has(s.metric)).slice(0, max_slices);
  facts.first = first_runs({ failed, new_failures, new_misses, worst_runs, reference_of, reason_of, by_input });
  for (const m of facts.metrics)
    m.worst_run = m.worst_change ? facts.first.find(r => r.what.includes(`${m.label} `) && r.what.includes(`(${m.worst_change})`)) ?? null : null;
  return facts;
};

// { run_id, name, what, is_new, crashed }: crashes first, then missed targets, then what gets worse most
const first_runs = ({ failed, new_failures, new_misses, worst_runs, reference_of, reason_of, by_input }) => {
  const chosen = new Map();
  const what_of = output => (worst_runs.get(output)?.found ?? []).toSorted(by(w => -w.size)).slice(0, 3)
    .map(({ change: { value, ref }, info, label }) => `${label} ${number_text(ref, info)} -> ${number_text(value, info)} (${change_text(value, ref, info)})`).join('; ');
  const add = (output, what, rest) => {
    if (chosen.size < max_runs && !chosen.has(output)) chosen.set(output, { run_id: run_ref(output), name: run_name(output, by_input), what, is_new: false, crashed: false, ...rest });
  };
  const unmatched = failed.filter(o => !reference_of(o));
  for (const output of [...new_failures, ...unmatched].slice(0, 2))
    add(output, reference_of(output) ? 'crashed' : 'crashed, no reference run', { crashed: true, is_new: !!reference_of(output) });
  for (const output of new_misses.slice(0, 2))
    add(output, [`now misses its target: ${reason_of(output)}`, what_of(output)].filter(Boolean).join('; '), { is_new: true });
  const worst = [...worst_runs].sort(by(([, run]) => -run.size)).slice(0, max_runs);
  for (const [output] of worst) add(output, what_of(output));
  return [...chosen.values()];
};
