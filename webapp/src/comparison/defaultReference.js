// @ts-check
// What a commit's page compares with when nobody chose: the latest commit of the reference branch, with its CI's results.
// Where no CI runs, that commit has nothing to do with the experiment on the page, or is the page's own commit: then it's
// the experiment's previous runs, on another commit, whoever ran them. When the reference would have none of the inputs, it's an
// earlier batch that ran them (sameInputs.js). Without any, no reference: every run would say that it has none.
import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { previousBatchesQuery, sameInputsQuery } from "../api/queries";
import { isStarting } from "../components/logs/submissions";
import { ref } from "../publicIds";
import { experiment_of } from "../runs/tree";
import { available_batch, is_unrelated, likely_rename, ran_other_areas } from "../selectors/batches";
import { updateSelected } from "../routing/selection";
import { is_from_code, related_batch, remember_picked } from "./sameInputs";

/** @import { BatchWithCommit } from "../api/schema" */
/** @import { Batch, Commit, LoadingCommit, ProjectSelection } from "../api/types" */
/** @typedef {{ ref_commit_id: string, selected_batch_ref?: string }} ReferenceInUrl */

// null: compare with ref_commit, the default. { batch }: with this batch of it, else { experiment, before }: with its previous runs
// same_label: links to a batch ask for the same batch of the reference (?batch_ref=), e.g. nightly tests with nightly tests.
// When there is none, the page falls back on the CI's results, but on the reference commit itself it would be the page's own batch.
/**
 * @param {{ new_commit: LoadingCommit, new_label: string, ref_commit: LoadingCommit, same_label?: boolean }} page
 * @returns {{ batch: string, experiment?: undefined, before?: undefined } | { experiment: string, before?: string, batch?: undefined } | null}
 */
export const other_reference = ({ new_commit, new_label, ref_commit, same_label = false }) => {
  const label = available_batch(new_commit, new_label);
  const batch = new_commit?.batches?.[label];
  // the CI's results are compared with the reference's, a batch with the CI's
  if (!batch || label === 'default') return null;
  if (same_label && ref_commit?.id !== new_commit.id && ref_commit?.batches?.[label]) return null;
  if (ref_commit?.batches?.default) return same_label ? { batch: 'default' } : null;
  const experiment = experiment_of(label);
  if (ref_commit?.id !== new_commit.id) {
    const labels = Object.keys(ref_commit?.batches ?? {});
    const same = labels.includes(label) ? label : labels.find(other => experiment_of(other) === experiment);
    if (same) return { batch: same };
  }
  return { experiment, before: batch.latest_output_datetime ?? undefined };
};

// batches: the experiment's, the latest first => the reference in the URL, null for the default
/** @type {(batches: BatchWithCommit[], page: { new_commit: LoadingCommit, new_label: string, ref_commit: LoadingCommit }) => ReferenceInUrl | null} */
export const previous_runs = (batches, { new_commit, new_label, ref_commit }) => {
  const previous = batches.find(batch => batch.commit?.id && batch.commit.id !== new_commit.id);
  if (previous) return { ref_commit_id: /** @type {{ id: string }} */ (previous.commit).id, selected_batch_ref: previous.label };
  // the runs of the page themselves: it says that there is nothing to compare yet
  if (ref_commit?.id === new_commit.id && available_batch(ref_commit, 'default') === available_batch(new_commit, new_label)) return null;
  // '': no reference
  return { ref_commit_id: '' };
};

/** @type {LoadingCommit} */
const waiting = { batches: {}, is_loaded: false };
const no_reference = { ref_commit_id: '' };
/** @param {Batch} batch */
const is_running = batch => batch.pending_outputs > 0 || isStarting(batch) || Object.values(batch.outputs ?? {}).some(output => output.is_pending);

// => the reference's commit, still loading while we don't know which it is
/**
 * @param {{ selected: ProjectSelection, new_commit: LoadingCommit | null | undefined, ref_commit: LoadingCommit | null | undefined, enabled: boolean }} page
 * @returns {LoadingCommit | null | undefined}
 */
export function useDefaultReference({ selected, new_commit, ref_commit, enabled }) {
  const { references, new_project, ref_project, selected_batch_new, selected_batch_ref } = selected;
  const is_default = enabled && selected.ref_commit_id === null && references.length === 1
    && (selected_batch_ref === 'default' || selected_batch_ref === selected_batch_new) && !selected.filter_batch_ref && !selected.reference_rules?.custom && ref_project === new_project;
  // (we could not load one of them: the page says so)
  const failed = !!new_commit?.error || !!ref_commit?.error;
  const known = is_default && !failed && !!new_commit?.is_loaded && !!ref_commit?.is_loaded;
  const label = available_batch(new_commit, selected_batch_new);
  const batch = known ? new_commit.batches?.[label] : undefined;
  const other = useMemo(
    () => known ? other_reference({ new_commit, new_label: selected_batch_new, ref_commit, same_label: selected_batch_ref !== 'default' }) : null,
    [known, new_commit, selected_batch_new, selected_batch_ref, ref_commit],
  );
  const { data: previous_batches, isError: previous_failed } = useQuery({
    ...previousBatchesQuery({ project: new_project, experiment: other?.experiment, before: other?.before }),
    enabled: !!other?.experiment,
  });
  // the default, unless its results are about other inputs. undefined: we don't know yet
  const usual = useMemo(() => {
    if (!other || previous_failed) return null;
    if (other.batch) return { ref_commit_id: /** @type {Commit} */ (ref_commit).id, selected_batch_ref: other.batch };
    return previous_batches && previous_runs(previous_batches, /** @type {Parameters<typeof previous_runs>[1]} */ ({ new_commit, new_label: selected_batch_new, ref_commit }));
  }, [other, previous_failed, previous_batches, ref_commit, new_commit, selected_batch_new]);

  // Then: the batch that ran the same inputs. More of its runs may come while it runs, on the reference's inputs: the page
  // only offers one then (matching/UnrelatedReference.jsx). Runs started from code are each what they'll be
  const from_code = is_from_code(batch);
  /** @type {Batch | undefined} */
  const usual_batch = known && !other?.experiment ? ref_commit.batches?.[other?.batch ?? available_batch(ref_commit, selected_batch_ref)] : undefined;
  const has_other_inputs = !!batch && is_unrelated(batch, usual_batch);
  const asks_related = !!ref(batch) && (has_other_inputs || usual?.ref_commit_id === '') && (from_code || !is_running(/** @type {Batch} */ (batch)));
  const { data: related, isError: related_failed } = useQuery({
    ...sameInputsQuery({ project: new_project, batch_id: ref(batch) }),
    enabled: asks_related,
  });
  const picked = useMemo(() => related && asks_related ? related_batch(related, { label, from_code }) : null, [related, asks_related, label, from_code]);
  const changes = useMemo(() => {
    // (null: the server doesn't know)
    if (!asks_related || related_failed || related === null) return usual;
    if (related === undefined) return undefined;
    if (picked) return { ref_commit_id: picked.commit.id, selected_batch_ref: picked.label };
    if (!has_other_inputs) return no_reference;
    // the page offers to pair their names, or says that the reference ran other areas of these inputs
    const [ours, theirs] = [/** @type {Batch} */ (batch), /** @type {Batch} */ (usual_batch)];
    return likely_rename(ours, theirs) || ran_other_areas(ours, theirs) ? usual : no_reference;
  }, [asks_related, related_failed, related, usual, picked, has_other_inputs, batch, usual_batch]);
  // in the URL, like the default reference's id: people share what they see
  const new_id = new_commit?.id;
  useEffect(() => {
    if (!changes) return;
    if (picked) remember_picked({ commit_id: new_id, batch: label }, { commit_id: picked.commit.id, batch: picked.label }, picked.same_inputs);
    updateSelected(changes, { replace: true });
  }, [changes, picked, new_id, label]);
  const is_waiting = is_default && !failed && (!known || changes !== null);
  return is_waiting ? waiting : ref_commit;
}
