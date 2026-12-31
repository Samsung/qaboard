// The metrics tables as tab-separated values, that paste into spreadsheets: the numbers in full, not rounded
import { compared_run } from "../../utils/annotationsChange";
import { diff_cell } from "../../utils/compare";
import { configurationSummary } from "../../configurations/tokens";
import { misses_targets } from "../missed";
import { clean_number, raw_value, to_tsv } from "./stats";
import { is_number } from "../../utils/types";


// e.g. "PSNR [dB]"
const column_name = metric => `${metric.label}${metric.suffix?.trim() ? ` [${metric.suffix.trim()}]` : ''}`;

// rows: [{ output, output_ref }], name(output): the run's name as the table shows it
const run_columns = rows => {
  const with_configurations = rows.some(({ output }) => configurationSummary(output));
  // a column more only when some runs miss their targets
  const with_missed = rows.some(({ output }) => misses_targets(output));
  return {
    header: ['Run', ...(with_configurations ? ['Configuration'] : []), 'Failed', ...(with_missed ? ['Misses its targets'] : [])],
    cells: (output, name) => [name(output), ...(with_configurations ? [configurationSummary(output)] : []), output.is_failed ? 'yes' : '', ...(with_missed ? [misses_targets(output) ? 'yes' : ''] : [])],
  };
};

// The Metrics table: each metric's value, and the reference run's when the table shows it.
// with_refs: the keys of metrics that have reference values, labels: [new, reference]
export const kpi_tsv = ({ rows, metrics, with_refs, labels, name }) => {
  const runs = run_columns(rows);
  const header = [...runs.header, ...metrics.flatMap(m => with_refs.has(m.key)
    ? [`${column_name(m)} ${labels[0]}`, `${column_name(m)} ${labels[1]}`]
    : [column_name(m)])];
  const lines = rows.map(({ output, output_ref }) => [
    ...runs.cells(output, name),
    ...metrics.flatMap(m => with_refs.has(m.key)
      ? [raw_value(output.metrics?.[m.key], m), raw_value(output_ref?.metrics?.[m.key], m)]
      : [raw_value(output.metrics?.[m.key], m)]),
  ]);
  return to_tsv([header, ...lines]);
};

// The Metrics table with several results shown: each metric's value for each of them
// rows: [{ output, runs }], runs: the sides' runs (side_runs in src/comparison/sides.js), sides: their names
export const sides_tsv = ({ rows, metrics, sides, name }) => {
  const runs = run_columns(rows);
  const header = [...runs.header, ...metrics.flatMap(m => sides.map(side => `${column_name(m)} ${side.label}`))];
  const lines = rows.map(({ output, runs: side_runs }) => [
    ...runs.cells(output, name),
    ...metrics.flatMap(m => side_runs.map(run => raw_value(run.output?.metrics?.[m.key], m))),
  ]);
  return to_tsv([header, ...lines]);
};

// The Metrics diff: each metric's values, their difference and relative change (in %)
export const diff_tsv = ({ rows, metrics, labels, name }) => {
  const runs = run_columns(rows);
  const header = [...runs.header, ...metrics.flatMap(m => [
    `${column_name(m)} ${labels[0]}`,
    `${column_name(m)} ${labels[1]}`,
    `${column_name(m)} change`,
    `${m.label} change (%)`,
  ])];
  const lines = rows.map(({ output, output_ref }) => [
    ...runs.cells(output, name),
    ...metrics.flatMap(m => {
      const value = output.metrics?.[m.key];
      // as the table: nothing to compare with when they aren't about the same area, or didn't get the same annotations
      const value_ref = compared_run(output, output_ref)?.metrics?.[m.key];
      if (!is_number(value) || !is_number(value_ref))
        return [raw_value(value, m), raw_value(value_ref, m), '', ''];
      const { delta, delta_relative } = diff_cell(value, value_ref);
      // none from 0, even without a change
      const relative = value_ref === 0 ? '' : clean_number(100 * delta_relative);
      return [raw_value(value, m), raw_value(value_ref, m), clean_number(delta * (m.scale ?? 1)), relative];
    }),
  ]);
  return to_tsv([header, ...lines]);
};
