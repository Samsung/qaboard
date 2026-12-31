// What the page has in memory, from the server's comparison of the recorded cases (tests/scripts/point_of_view/cases): both batches are
// made again from it, and runs matched like the page does.
import { normalize_metrics, normalize_output } from "../../api/normalize";
import { with_key_metrics } from "../../metrics/keyMetrics";
import { compute_batches } from "../../selectors/batches";

const values_of = (test, side) => Object.fromEntries(Object.entries(test.metrics).filter(([, cell]) => cell[side] !== null && cell[side] !== undefined).map(([key, cell]) => [key, cell[side]]));
const as_batch = (label, outputs) => ({ id: label, label, outputs: Object.fromEntries(outputs.map(o => [o.id, normalize_output(o)])) });

// the server only says how they changed
const used_annotations = (changed, side) => !changed || (changed.only && changed.only !== side) ? {} : { annotations_used: { version: 1, digest: side, count: 1000 } };

export const comparison_of = ({ compare, metrics: project, reference_outputs }, { filter } = {}) => {
  const { tests, commit, reference } = compare;
  const outputs = tests.map(({ metrics: _metrics, label, reference_id: _id, reference_mismatch: _mismatch, annotations_changed, ...test }) => ({ ...test, data: used_annotations(annotations_changed, 'run'), test_input_metadata: label ? { label } : {}, output_type: '' }));
  outputs.forEach((output, i) => { output.metrics = values_of(tests[i], 'new'); });
  for (let i = outputs.length; i < (commit.runs?.total ?? 0); i++) outputs.push({ id: 1e9 + i, test_input_path: `unfinished-${i}`, is_pending: true, configurations: [] });

  const refs = new Map();
  for (const test of tests) {
    if (!test.reference_id) continue;
    const { id, metrics } = refs.get(test.reference_id) ?? { id: test.reference_id, metrics: {} };
    const other = test.reference_mismatch ?? {};
    refs.set(id, {
      id, public_id: test.reference_public_id, test_input_path: test.test_input_path, test_input_database: test.test_input_database, test_input_metadata: test.label ? { label: test.label } : {},
      configurations: other.configurations ?? test.configurations, platform: other.platform ?? test.platform, extra_parameters: other.extra_parameters ?? test.extra_parameters,
      data: used_annotations(test.annotations_changed, 'reference'), metrics: { ...metrics, ...values_of(test, 'ref') }, missed: test.reference_missed, is_failed: !!reference_outputs?.[id]?.is_failed,
    });
  }
  for (let i = refs.size; i < (reference.runs?.total ?? 0); i++) refs.set(`gone-${i}`, { id: 2e9 + i, test_input_path: `gone-${i}`, test_input_metadata: {}, configurations: [], is_pending: i >= reference.runs.total - reference.runs.pending });

  const label = commit.batch ?? 'default', ref_label = reference.batch ?? label;
  const defined = with_key_metrics(normalize_metrics(project.qatools_metrics, project.metrics_definitions), project.metrics_settings);
  // the averages, or the medians of older recordings
  const available_metrics = Object.fromEntries(Object.entries(defined.available_metrics).map(([key, info]) => [key, { ...info, aggregation: compare.metrics[key]?.aggregation ?? info.aggregation }]));
  const metrics = { ...defined, available_metrics };
  const new_commit = { id: commit.id, is_loaded: true, batches: { [label]: as_batch(label, outputs) } };
  const ref_commit = { id: reference.id, is_loaded: true, batches: { [ref_label]: as_batch(ref_label, [...refs.values()]) } };
  const selected = { new_project: 'a/b', ref_project: 'a/b', selected_batch_new: label, selected_batch_ref: ref_label, filter_batch_new: filter };
  return { ...compute_batches({ new_commit, ref_commit, selected, metrics }), selected, new_commit, ref_commit, metrics, labels: { new: 'new', reference: 'ref' } };
};
