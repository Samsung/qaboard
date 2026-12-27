// What a commit's page compares with when nobody chose: the latest commit of the reference branch, with its CI's results.
// Where no CI runs, that commit has nothing to do with the experiment on the page, or is the page's own commit: then it's
// the experiment's previous runs, on another commit, whoever ran them. Without any, no reference: not another experiment.
import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { previousBatchesQuery } from "../api/queries";
import { experiment_of } from "../runs/tree";
import { available_batch } from "../selectors/batches";
import { updateSelected } from "../selection";

// null: compare with ref_commit, the default. { batch }: with this batch of it, else { experiment, before }: with its previous runs
// same_label: links to a batch ask for the same batch of the reference (?batch_ref=), e.g. nightly tests with nightly tests.
// When there is none, the page falls back on the CI's results, but on the reference commit itself it would be the page's own batch.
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
export const previous_runs = (batches, { new_commit, new_label, ref_commit }) => {
  const previous = batches.find(batch => batch.commit?.id && batch.commit.id !== new_commit.id);
  if (previous) return { ref_commit_id: previous.commit.id, selected_batch_ref: previous.label };
  // the runs of the page themselves: it says that there is nothing to compare yet
  if (ref_commit?.id === new_commit.id && available_batch(ref_commit, 'default') === available_batch(new_commit, new_label)) return null;
  // '': no reference
  return { ref_commit_id: '' };
};

const waiting = { batches: {}, is_loaded: false };

// => the reference's commit, still loading while we don't know which it is
export function useDefaultReference({ selected, new_commit, ref_commit, enabled }) {
  const { references, new_project, ref_project, selected_batch_new, selected_batch_ref } = selected;
  const is_default = enabled && selected.ref_commit_id === null && references.length === 1
    && (selected_batch_ref === 'default' || selected_batch_ref === selected_batch_new) && !selected.filter_batch_ref && ref_project === new_project;
  // (we could not load one of them: the page says so)
  const failed = !!new_commit?.error || !!ref_commit?.error;
  const known = !!new_commit?.is_loaded && !!ref_commit?.is_loaded;
  const other = useMemo(
    () => is_default && known && !failed ? other_reference({ new_commit, new_label: selected_batch_new, ref_commit, same_label: selected_batch_ref !== 'default' }) : null,
    [is_default, known, failed, new_commit, selected_batch_new, selected_batch_ref, ref_commit],
  );
  const { data: batches, isError } = useQuery({
    ...previousBatchesQuery({ project: new_project, experiment: other?.experiment, before: other?.before }),
    enabled: !!other?.experiment,
  });
  // undefined: we don't know yet
  const changes = useMemo(() => {
    if (!other || isError) return null;
    if (other.batch) return { ref_commit_id: ref_commit.id, selected_batch_ref: other.batch };
    return batches && previous_runs(batches, { new_commit, new_label: selected_batch_new, ref_commit });
  }, [other, isError, batches, ref_commit, new_commit, selected_batch_new]);
  // in the URL, like the default reference's id: people share what they see
  useEffect(() => {
    if (changes) updateSelected(changes, { replace: true });
  }, [changes]);
  const is_waiting = is_default && !failed && (!known || changes !== null);
  return is_waiting ? waiting : ref_commit;
}
