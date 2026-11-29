// The results shown on the commit page ("sides"): the new results, then the references checked in the comparison
// header, in its order. One of them is the base: what the image viewers compare the other images with, and what the
// metrics' changes are relative to (`base` in src/selection.js).
// Computed once per page (shown_sides, in useComparison().sides); the run cards' strip and matrices, the Metrics Table
// and the settings matrix all read each side's run from side_runs(): nothing else decides who is shown or the base.
import { diff_cell, is_number } from "../utils/compare";
import { format_value, is_hidden } from "../configurations/tokens";


// new_side, reference: { label, color } of the new results and of the reference compared (useComparison().compared)
// together: the other references shown (useTogether in src/hooks.js), ref_index: where the reference compared is
// among the references' rows. base: 'new' | 'reference' (the one compared).
// => [{ key, label, color, is_new, is_compared, is_base, loading, find }], `find(output_new)`: the run of a reference
//    shown together a new run is compared with, and how it differs ({ output, mismatch }, see reference_matcher)
export const shown_sides = ({ new_side, reference, ref_index = 0, together = [], base = 'reference' }) => {
  const compared = { key: 'reference', label: reference.label, color: reference.color, is_new: false, is_compared: true, is_base: base !== 'new', loading: false };
  const others = together.map(other => ({
    key: other.key, label: other.label, color: other.color, is_new: false, is_compared: false, is_base: false,
    loading: !!other.loading, find: other.find, index: other.index,
  }));
  return [
    { key: 'new', label: new_side.label, color: new_side.color, is_new: true, is_compared: false, is_base: base === 'new', loading: false },
    ...others.filter(other => other.index < ref_index),
    compared,
    ...others.filter(other => other.index > ref_index),
  ];
};

// With one reference shown, the page looks as it always did: new vs the reference
export const several_shown = sides => (sides?.length ?? 0) > 2;

// Each side with its run for a new run: [{ ...side, output, mismatch }]. Without a run: `output` is undefined.
// output_ref: the run of the reference compared (the page's ref_batch.outputs[output_new.reference_id])
export const side_runs = (sides, output_new, output_ref) => sides.map(side => {
  if (side.is_new) return { ...side, output: output_new, mismatch: null };
  if (side.is_compared) return { ...side, output: output_ref?.id === undefined ? undefined : output_ref, mismatch: output_new?.reference_mismatch ?? null };
  return { ...side, ...side.find(output_new) };
});


// How a run differs from the new run, in a word: "config", or "settings" when several things differ
export const difference_names = { configurations: 'config', platform: 'platform', test_input_path: 'input', extra_parameters: 'parameters' };
export const mismatch_kinds = mismatch => Object.keys(difference_names).filter(field => mismatch?.[field] !== null && mismatch?.[field] !== undefined);
// What a card's line warns about for a side: "no run", "≠ config"... null when its run is the new run's match
export const side_warning = run => {
  if (run.is_new) return null;
  if (!run.output) return run.loading ? null : 'no run';
  const kinds = mismatch_kinds(run.mismatch);
  if (kinds.length === 0) return null;
  return `≠ ${kinds.length === 1 ? difference_names[kinds[0]] : 'settings'}`;
};


// A metric's cells, one per side: [{ value, is_best, delta_relative, change }]
//   is_best: the best value, by the metric's direction. None when we don't know it, or when all values are the same.
//   delta_relative, change ('better' | 'worse' | 'same' | 'changed'): vs the base's value, undefined on the base
//   and without both numbers. Changes under 1% are 'same', like the cards' tags; 'changed' without a known direction.
export const metric_cells = (runs, metric) => {
  const values = runs.map(run => run.output?.metrics?.[metric.key]);
  const numbers = values.filter(is_number);
  const known = metric.smaller_is_better !== null && metric.smaller_is_better !== undefined;
  const best = known && numbers.length > 1 && new Set(numbers).size > 1
    ? (metric.smaller_is_better ? Math.min(...numbers) : Math.max(...numbers))
    : undefined;
  const base_index = runs.findIndex(run => run.is_base);
  const base_value = values[base_index];
  const threshold = metric.target_passfail ? 0 : 0.01;
  return values.map((value, index) => {
    const cell = { value, is_best: best !== undefined && value === best };
    if (index === base_index || !is_number(value) || !is_number(base_value)) return cell;
    const { delta_relative } = diff_cell(value, base_value);
    const improved = metric.smaller_is_better ? delta_relative < -threshold : delta_relative > threshold;
    const change = Math.abs(delta_relative) <= threshold ? 'same' : !known ? 'changed' : improved ? 'better' : 'worse';
    return { ...cell, delta_relative, change };
  });
};

// How far apart the sides' values of a metric are: max − min. Nothing with less than two numbers.
export const spread = (runs, key) => {
  const numbers = runs.map(run => run.output?.metrics?.[key]).filter(is_number);
  return numbers.length < 2 ? undefined : Math.max(...numbers) - Math.min(...numbers);
};

// Sorting runs "by the change of a metric" when the new results are the base of several references: there is no
// single change, runs are sorted by how much the results shown disagree. Else undefined: the change vs the reference.
export const spread_sorter = sides => several_shown(sides) && sides[0].is_base
  ? (output, output_ref, key) => spread(side_runs(sides, output, output_ref), key)
  : undefined;


// The metrics matrix: 'results' (a row per result) or 'metrics' (a row per metric). 'auto': the longer list goes down
// the rows.
export const matrix_layouts = ['auto', 'results', 'metrics'];
export const matrix_rows = (layout, nb_sides, nb_metrics) => layout === 'results' || layout === 'metrics'
  ? layout
  : nb_metrics > nb_sides ? 'metrics' : 'results';


// The settings matrix: what each side's run ran, only where they differ.
// => { columns: [{ key, label }], rows: [{ ...run, cells: [{ text, differs }] | null }] }
//    columns: the input, the configuration, each tuning parameter, the platform: those whose value isn't the same
//    for all the runs. `differs`: not the base's value. `cells` is null without a run.
const configuration_text = configurations => (configurations ?? []).map(item => typeof item === 'string'
  ? item
  : Object.entries(item ?? {}).filter(([key, value]) => !is_hidden(key, value)).map(([key, value]) => `${key}: ${format_value(value)}`).join(', ')
).filter(Boolean).join(' · ');
const run_settings = output => {
  const settings = new Map([
    ['input', output.test_input_path ?? ''],
    ['configuration', configuration_text(output.configurations)],
  ]);
  for (const [key, value] of Object.entries(output.extra_parameters ?? {}))
    if (!is_hidden(key, value)) settings.set(`parameter:${key}`, format_value(value));
  settings.set('platform', output.platform ?? '');
  return settings;
};
const setting_label = key => key.startsWith('parameter:') ? key.slice('parameter:'.length) : key;
export const settings_matrix = runs => {
  const settings = runs.map(run => run.output ? run_settings(run.output) : null);
  const with_runs = settings.filter(Boolean);
  const keys = [...new Set(with_runs.flatMap(s => [...s.keys()]))]
    // the platform comes last
    .sort((a, b) => (a === 'platform') - (b === 'platform'))
    .filter(key => new Set(with_runs.map(s => s.get(key) ?? '')).size > 1);
  const base = settings[runs.findIndex(run => run.is_base)];
  return {
    columns: keys.map(key => ({ key, label: setting_label(key) })),
    rows: runs.map((run, index) => ({
      ...run,
      cells: settings[index] && keys.map(key => {
        const text = settings[index].get(key) ?? '';
        return { text, differs: !!base && base !== settings[index] && (base.get(key) ?? '') !== text };
      }),
    })),
  };
};
