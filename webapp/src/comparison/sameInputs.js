// @ts-check
// Batches that ran the same inputs: what to compare results with when the reference has none of their inputs. The server
// ranks them (backend/backend/inputs/same_inputs.py): the most inputs first, then the same experiment's, the reference branch's...
//   - nobody chose the reference: the page takes one (defaultReference.js)
//   - people did, or the link did: it offers one (matching/UnrelatedReference.jsx)
//   - the pickers of references list them first (commitPage/HeaderPickers.jsx)
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

import { experiment_of } from "../runs/tree";
import { started_from_code } from "../viewers/runView";

/** @import { AnyBatch, SimilarBatch } from "../api/types" */
/** @typedef {SimilarBatch["same_inputs"]} SameInputs */
/** @typedef {{ commit_id: string | undefined, batch: string }} BatchOfCommit */

// Enough of the inputs to be about the same thing. With fewer, changes would be about a small part of the results
/** @param {Pick<SimilarBatch, "same_inputs">} batch */
export const is_close = ({ same_inputs: { shared, total } }) => 2 * shared >= total;

/** @param {number} n */
export const nb_inputs = n => `${n} input${n === 1 ? '' : 's'}`;
// "same 8 inputs", "5 of the 8 inputs"
/** @param {SameInputs} same_inputs */
export const same_inputs_text = ({ shared, total }) => shared >= total
  ? `same ${total === 1 ? 'input' : nb_inputs(total)}`
  : `${shared} of the ${nb_inputs(total)}`;

// Runs of qaboard.start_run(): trainings, evaluations... Each name an experiment, and often all work on the same dataset
/** @type {(batch: Pick<AnyBatch, "outputs"> | null | undefined) => boolean} */
export const is_from_code = batch => {
  const outputs = Object.values(batch?.outputs ?? {});
  return outputs.length > 0 && outputs.every(started_from_code);
};

// The batch to compare with when nobody chose, or null. Runs started from code often share their only input with every other
// experiment of the project: that says nothing, so only with the same experiment
/** @type {(batches: SimilarBatch[], page: { label: string, from_code: boolean }) => SimilarBatch | null} */
export const related_batch = (batches, { label, from_code }) => {
  const experiment = experiment_of(label);
  return batches.find(batch => is_close(batch) && (!from_code || experiment_of(batch.label) === experiment)) ?? null;
};

// The references the page took, to say why they're there: links only have which batch it is. In this tab only: for others,
// it's the reference of the link they were given
const max_picked = 50;
export const usePickedReferences = create(persist(
/** @type {() => { picked: Array<{ key: string, same_inputs: SameInputs }> }} */
  () => ({ picked: [] }),
  { name: 'qaboard.picked-references', storage: createJSONStorage(() => sessionStorage) },
));
// new_, ref: { commit_id, batch }
/** @type {(new_: BatchOfCommit, ref: BatchOfCommit) => string} */
const pick_key = (new_, ref) => JSON.stringify([new_.commit_id, new_.batch, ref.commit_id, ref.batch]);
/** @type {(new_: BatchOfCommit, ref: BatchOfCommit, same_inputs: SameInputs) => void} */
export const remember_picked = (new_, ref, same_inputs) => {
  const key = pick_key(new_, ref);
  usePickedReferences.setState(({ picked }) => ({ picked: [...picked.filter(one => one.key !== key), { key, same_inputs }].slice(-max_picked) }));
};
// => { shared, total }, undefined when the page didn't take it
/** @type {(new_: BatchOfCommit, ref: BatchOfCommit) => SameInputs | undefined} */
export const usePickedReference = (new_, ref) => {
  const key = pick_key(new_, ref);
  return usePickedReferences(state => state.picked.find(one => one.key === key)?.same_inputs);
};
