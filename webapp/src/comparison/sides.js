// @ts-check
// The results shown on the commit page ("sides"): the new results, then the references checked in the comparison
// header, in its order. One of them is the baseline (`is_base`, `base` in src/routing/selection.js): what the other results are
// compared to, the images and the metrics' changes alike.
// Computed once per page (shown_sides, in useComparison().sides); the header, the image viewers, the run cards' strip
// and matrices and the Metrics table all read it, and each side's run from side_runs(): nothing else decides who is
// shown, which is the baseline, or which run of a reference a new run is compared with.
import { change_direction, diff_cell } from "../utils/compare";
import { format_value, is_hidden } from "../configurations/tokens";
import { started_from_code } from "../viewers/runView";
import { annotations_change } from "../utils/annotationsChange";
import { area_change, area_label } from "../utils/runArea";
import { is_number } from "../utils/types";


/** @import { ComparedRun, FilteredBatch, Found, MetricInfo, Mismatch, NewBatch, Run, ShownSide, SideColor, SideRun, TogetherReference } from "../api/types" */
/** @typedef {"configurations" | "platform" | "test_input_path" | "extra_parameters" | "region" | "annotations"} DifferenceKind */
/** @typedef {{ total: number, same: number, differ: number, missing: number, differences: Record<DifferenceKind, number> }} MatchCounts */
/** The run of a side, or the Summary's numbers as if they were a run's @typedef {{ is_base: boolean, mismatch?: Mismatch | null, output?: { metrics?: Record<string, any>, data?: Run["data"] } }} HasMetrics */
/**
 * @typedef {{
 *   value: any, is_best: boolean, delta?: number, delta_relative?: number | null, tolerated?: boolean,
 *   change?: "better" | "worse" | "same" | "changed",
 * }} MetricCell
 */

// new_side, reference: { label, color } of the new results and of the reference compared (useComparison().compared),
// the reference's with its `id` and `index` among the references' rows, and
//   whether its runs are `loading`, or could not be loaded (`error`).
// together: the other references shown (useTogether in src/comparison/useComparison.js). base: 'new' | 'reference' (the one compared).
// => [{ key, id, index, label, color, is_new, is_compared, is_base, loading, error, find, batch }]
//    loading, error: we don't have its runs yet, or could not load them. Not the same as having none
//    id: theirs wherever their row goes ('new' for the new results), index: their row among the references'
//    find(output_new): the run of a reference shown together a new run is compared with, and how it differs
//    ({ output, mismatch }, see reference_matcher). batch: its runs, filtered. The one compared's are the page's ref_batch
/**
 * @param {{
 *   new_side: { label: string, color: SideColor },
 *   reference: { id?: string, index?: number, label: string, color: SideColor, loading?: boolean, error?: boolean },
 *   together?: TogetherReference[], base?: "new" | "reference",
 * }} shown
 * @returns {ShownSide[]}
 */
export const shown_sides = ({ new_side, reference, together = [], base = 'reference' }) => {
  const index = reference.index ?? 0;
  /** @type {ShownSide} */
  const compared = { key: 'reference', id: reference.id ?? 'reference', index, label: reference.label, color: reference.color, is_new: false, is_compared: true, is_base: base !== 'new', loading: !!reference.loading, error: !!reference.error };
  /** @type {(ShownSide & { index: number })[]} */
  const others = together.map(other => ({
    key: other.key, id: other.id ?? other.key, index: other.index, label: other.label, color: other.color, is_new: false, is_compared: false, is_base: false,
    loading: !!other.loading, error: !!other.error && !other.commit, find: other.find, batch: other.batch,
  }));
  return [
    { key: 'new', id: 'new', label: new_side.label, color: new_side.color, is_new: true, is_compared: false, is_base: base === 'new', loading: false, error: false },
    ...others.filter(other => other.index < index),
    compared,
    ...others.filter(other => other.index > index),
  ];
};

// With one reference shown, the page looks as it always did: new vs the reference, and no baseline to choose
/** @type {(sides: ShownSide[] | null | undefined) => boolean} */
export const several_shown = sides => (sides?.length ?? 0) > 2;
// The baseline, when there is one to speak of
/** @type {(sides: ShownSide[] | null | undefined) => ShownSide | undefined} */
export const baseline_of = sides => several_shown(sides) ? /** @type {ShownSide[]} */ (sides).find(side => side.is_base) : undefined;

// Each side with its run for a new run: [{ ...side, output, mismatch, from_code }]. Without a run: `output` is undefined.
// from_code: the new run was started from code.
// output_ref: the run of the reference compared (the page's ref_batch.outputs[output_new.reference_id])
/** @type {(sides: ShownSide[], output_new: ComparedRun | undefined, output_ref: Run | undefined) => SideRun[]} */
export const side_runs = (sides, output_new, output_ref) => sides.map(shown => {
  const side = { ...shown, from_code: started_from_code(output_new) };
  if (side.is_new) return { ...side, output: output_new, mismatch: null };
  /** @type {Found} */
  const found = side.is_compared ? { output: output_ref?.id === undefined ? undefined : output_ref, mismatch: output_new?.reference_mismatch ?? null } : side.find(output_new);
  return { ...side, ...found, annotations_changed: found.mismatch?.region ? null : annotations_change(output_new, found.output) };
});


// How the new runs shown found their run in a side: { total, same, differ, missing, differences: { configurations,
// platform, test_input_path, extra_parameters, region } (how many runs differ by each) }. The same runs as the cards compare.
/** @type {(side: ShownSide, new_batch: NewBatch, ref_batch: FilteredBatch) => MatchCounts} */
export const match_counts = (side, new_batch, ref_batch) => {
  const counts = { total: 0, same: 0, differ: 0, missing: 0, differences: { configurations: 0, platform: 0, test_input_path: 0, extra_parameters: 0, region: 0, annotations: 0 } };
  for (const id of new_batch?.filtered?.outputs ?? []) {
    const output = new_batch.outputs[id];
    if (!output || output.output_type === 'optim_iteration') continue;
    counts.total += 1;
    const [run] = side_runs([side], output, ref_batch?.outputs?.[/** @type {number} */ (output.reference_id)]);
    const kinds = warned_kinds(run);
    if (!run.output) counts.missing += 1;
    else if (kinds.length === 0) counts.same += 1;
    else {
      counts.differ += 1;
      for (const field of kinds) counts.differences[field] += 1;
    }
  }
  return counts;
};

// How a run differs from the new run, in a word: "config", or "settings" when several things differ
/** @type {Record<DifferenceKind, string>} */
export const difference_names = { configurations: 'config', platform: 'platform', test_input_path: 'input', extra_parameters: 'parameters', region: 'area', annotations: 'annotations' };
/** @type {(mismatch: Mismatch | null | undefined) => DifferenceKind[]} */
export const mismatch_kinds = mismatch => /** @type {DifferenceKind[]} */ (Object.keys(difference_names)).filter(field => field !== 'annotations' && mismatch?.[field] !== null && mismatch?.[field] !== undefined);
// ...of those, what deserves a warning: runs started from code try other settings, it's their point
/** @param {SideRun} run */
const warned_kinds = run => [
  ...mismatch_kinds(run.mismatch).filter(field => !run.from_code || !['configurations', 'extra_parameters'].includes(field)),
  .../** @type {DifferenceKind[]} */ (run.annotations_changed ? ['annotations'] : []),
];
// What a line says of a run whose reference run isn't the same test, null when it is
/** @type {(mismatch: Mismatch | null | undefined) => string | null} */
export const mismatch_words = mismatch => {
  const kinds = mismatch_kinds(mismatch);
  return kinds.length === 0 ? null : kinds.length === 1 && kinds[0] === 'region' ? area_change(mismatch) : 'other settings';
};
// What a card's line warns about for a side: "no run", "≠ config"... null when its run is the new run's match
/** @type {(run: SideRun) => string | null} */
export const side_warning = run => {
  if (run.is_new) return null;
  if (!run.output) return run.loading ? null : 'no run';
  const kinds = warned_kinds(run);
  if (kinds.length === 0) return null;
  if (kinds.length === 1 && kinds[0] === 'region') return area_change(run.mismatch);
  if (kinds.length === 1 && kinds[0] === 'annotations') return 'annotations changed';
  return `≠ ${kinds.length === 1 ? difference_names[kinds[0]] : 'settings'}`;
};


// A metric's cells, one per side: [{ value, is_best, delta, delta_relative, change }]
//   is_best: the best value, by the metric's direction. None when we don't know it, or when all values are the same.
//   delta, delta_relative, tolerated, change ('better' | 'worse' | 'same' | 'changed'): vs the base's value, undefined on the base
//   and without both numbers; delta_relative is null from a base of 0 with a change. Changes within the metric's tolerance, else under 1%, are 'same',
//   like the cards' tags; 'changed' without a known direction.
/** @type {(runs: HasMetrics[], metric: MetricInfo) => MetricCell[]} */
export const metric_cells = (runs, metric) => {
  const values = runs.map(run => run.output?.metrics?.[metric.key]);
  const base_index = runs.findIndex(run => run.is_base);
  const base_value = values[base_index];
  // those about another area, or with other annotations than the base, aren't compared with the others
  const others = runs.map(run => !!run.mismatch?.region || !!annotations_change(run.output, runs[base_index]?.output));
  const numbers = values.filter((value, i) => is_number(value) && !others[i]);
  const known = metric.smaller_is_better !== null && metric.smaller_is_better !== undefined;
  const best = known && numbers.length > 1 && new Set(numbers).size > 1
    ? (metric.smaller_is_better ? Math.min(...numbers) : Math.max(...numbers))
    : undefined;
  return values.map((value, index) => {
    const cell = { value, is_best: best !== undefined && value === best && !others[index] };
    if (index === base_index || others[index] !== others[base_index] || !is_number(value) || !is_number(base_value)) return cell;
    const change = diff_cell(value, base_value, metric);
    return { ...cell, ...change, change: change_direction(change, metric) };
  });
};

// What a reference's row says of match_counts, in the cards' words: "3 ≠ config · 1 no run". '' when all runs match.
/** @type {(counts: MatchCounts) => string} */
export const match_summary = counts => {
  const kinds = /** @type {DifferenceKind[]} */ (Object.keys(difference_names)).filter(field => counts.differences[field] > 0);
  return [
    counts.differ > 0 && `${counts.differ} ≠ ${kinds.length === 1 ? difference_names[kinds[0]] : 'settings'}`,
    counts.missing > 0 && `${counts.missing} no run`,
  ].filter(Boolean).join(' · ');
};

// A change in words, for tooltips: "v2.3 release is 3% lower than develop, the baseline"
/** @type {(label: string, delta_relative: number, baseline_label: string) => string} */
export const delta_words = (label, delta_relative, baseline_label) => {
  if (delta_relative === 0) return `${label} is the same as ${baseline_label}, the baseline`;
  const percent = Math.abs(100 * delta_relative);
  const size = percent < 0.5 ? 'less than 0.5' : percent < 10 ? Number(percent.toFixed(1)) : Math.round(percent);
  return `${label} is ${size}% ${delta_relative > 0 ? 'higher' : 'lower'} than ${baseline_label}, the baseline`;
};

// How far apart the sides' values of a metric are: max − min. Nothing with less than two numbers.
/** @type {(runs: HasMetrics[], key: string) => number | undefined} */
export const spread = (runs, key) => {
  const numbers = runs.filter(run => !run.mismatch?.region && !annotations_change(run.output, runs.find(r => r.is_base)?.output)).map(run => run.output?.metrics?.[key]).filter(is_number);
  return numbers.length < 2 ? undefined : Math.max(...numbers) - Math.min(...numbers);
};

// Sorting runs "by the change of a metric" when the new results are the baseline of several references: there is no
// single change, runs are sorted by how much the results shown disagree. Else undefined: the change vs the reference.
/** @type {(sides: ShownSide[] | null | undefined) => boolean} */
export const sorts_by_spread = sides => several_shown(sides) && /** @type {ShownSide[]} */ (sides)[0].is_base;
/** @type {(sides: ShownSide[]) => ((output: ComparedRun, output_ref: Run | undefined, key: string) => number | undefined) | undefined} */
export const spread_sorter = sides => sorts_by_spread(sides)
  ? (output, output_ref, key) => spread(side_runs(sides, output, output_ref), key)
  : undefined;


// The metrics matrix: 'results' (a row per result) or 'metrics' (a row per metric). 'auto': the longer list goes down
// the rows.
export const matrix_layouts = ['auto', 'results', 'metrics'];
/** @type {(layout: string, nb_sides: number, nb_metrics: number) => "results" | "metrics"} */
export const matrix_rows = (layout, nb_sides, nb_metrics) => layout === 'results' || layout === 'metrics'
  ? layout
  : nb_metrics > nb_sides ? 'metrics' : 'results';


// The settings matrix: what each side's run ran, only where they differ.
// => { columns: [{ key, label }], rows: [{ ...run, cells: [{ text, differs }] | null }] }
//    columns: the input, the configuration, each tuning parameter, the platform: those whose value isn't the same
//    for all the runs. `differs`: not the base's value. `cells` is null without a run.
/** @param {Run["configurations"] | null | undefined} configurations */
const configuration_text = configurations => (configurations ?? []).map(item => typeof item === 'string'
  ? item
  : Object.entries(item ?? {}).filter(([key, value]) => !is_hidden(key, value)).map(([key, value]) => `${key}: ${format_value(value)}`).join(', ')
).filter(Boolean).join(' · ');
/** @param {Run} output */
const run_settings = output => {
  const settings = new Map([
    ['input', output.test_input_path ?? ''],
    ['area', area_label(output) ?? ''],
    ['configuration', configuration_text(output.configurations)],
  ]);
  for (const [key, value] of Object.entries(output.extra_parameters ?? {}))
    if (!is_hidden(key, value)) settings.set(`parameter:${key}`, format_value(value));
  settings.set('platform', output.platform ?? '');
  return settings;
};
/** @param {string} key */
const setting_label = key => key.startsWith('parameter:') ? key.slice('parameter:'.length) : key;
/**
 * @param {SideRun[]} runs
 * @returns {{ columns: Array<{ key: string, label: string }>, rows: Array<SideRun & { cells: Array<{ text: string, differs: boolean }> | null }> }}
 */
export const settings_matrix = runs => {
  const settings = runs.map(run => run.output ? run_settings(run.output) : null);
  const with_runs = /** @type {Array<Map<string, string>>} */ (settings.filter(Boolean));
  const keys = [...new Set(with_runs.flatMap(s => [...s.keys()]))]
    // the platform comes last
    .sort((a, b) => /** @type {any} */ ((a === 'platform')) - /** @type {any} */ ((b === 'platform')))
    .filter(key => new Set(with_runs.map(s => s.get(key) ?? '')).size > 1);
  const base = settings[runs.findIndex(run => run.is_base)];
  return {
    columns: keys.map(key => ({ key, label: setting_label(key) })),
    rows: runs.map((run, index) => ({
      ...run,
      cells: settings[index] && keys.map(key => {
        const text = /** @type {Map<string, string>} */ (settings[index]).get(key) ?? '';
        return { text, differs: !!base && base !== settings[index] && (base.get(key) ?? '') !== text };
      }),
    })),
  };
};
