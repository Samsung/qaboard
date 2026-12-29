/**
 * The page says what `qa gate` says of the same runs: the recorded cases, and Python's answers (tests/fixtures/point-of-view.json,
 * written by tests/scripts/point_of_view/evaluate.py --write).
 * Run with: cd webapp && npm test -- parity
 */
import answers from "../../../../tests/fixtures/point-of-view.json";
import { facts_of } from "../facts";
import { view_of } from "../rules";
import { comparison_of } from "./cases";

const cases = import.meta.glob('../../../../tests/scripts/point_of_view/cases/*.json', { eager: true, import: 'default' });

test.each(Object.entries(answers))('%s', (name, expected) => {
  const recorded = cases[`../../../../tests/scripts/point_of_view/cases/${name}.json`];
  const { new_batch, ref_batch, attention, metrics, selected_batch_new, selected_batch_ref } = comparison_of(recorded);
  const reference = recorded.compare.reference.requested;
  const view = view_of(facts_of({ new_batch, ref_batch, attention, metrics, reference, same_label: selected_batch_new === selected_batch_ref }));
  expect({ ...view, start: view.start && { name: view.start.name, what: view.start.what } }).toEqual(expected);
});
