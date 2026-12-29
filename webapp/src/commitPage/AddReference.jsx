// Removing references (the comparison header, commitPage/ComparisonHeader.jsx), and loading the references around the one
// compared, so that "r" shows them at once. Adding some: "+ Reference", in HeaderPickers.jsx.
import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { commitQuery, nb_outputs } from "../api/queries";
import { latest_index, latest_selection, updateSelected } from "../routing/selection";
import { remove_reference } from "../comparison/references";
import { changeWithUndo } from "../routing/selectionUndo";


// Bigger commits take long to download and much memory: we load them only when users want to see them
const prefetch_max_outputs = 5000;

// Once the reference shown is loaded and the page idle, the references around it, with their outputs
export function usePrefetchNeighbors(references, ref_index, ready) {
  const queryClient = useQueryClient();
  const n = references.length;
  const neighbors = [...new Set([(ref_index + 1) % n, (ref_index - 1 + n) % n])]
    .filter(index => index !== ref_index)
    .map(index => references[index])
    // we know how big they are once we have them without their outputs
    .filter(r => !!r.commit_id && !!r.commit?.batches && nb_outputs(r.commit) <= prefetch_max_outputs);
  const key = neighbors.map(r => `${r.project}/${r.commit_id}`).join(' ');
  useEffect(() => {
    if (!ready || !key || navigator.connection?.saveData) return;
    const idle = window.requestIdleCallback ?? (callback => setTimeout(callback, 200));
    const cancel = window.cancelIdleCallback ?? clearTimeout;
    const handle = idle(() => {
      for (const id of key.split(' ')) {
        const slash = id.lastIndexOf('/');
        queryClient.prefetchQuery(commitQuery({ project: id.slice(0, slash), id: id.slice(slash + 1) }));
      }
    }, { timeout: 5000 });
    return () => cancel(handle);
  }, [queryClient, ready, key]);
}

// Removes a reference, and says so with a way to undo it (the browser's back button does it too)
export const removeReference = (rendered, rendered_index, name, options) => {
  const selected = latest_selection(rendered), index = latest_index(selected, rendered, rendered_index);
  if (index < 0) return;
  const changes = remove_reference(selected, index);
  if (Object.keys(changes).length === 0) return;
  // the one compared (the baseline): the changes on the page are vs another one now
  const next = index === selected.ref_index ? selected.references[index + 1] ?? selected.references[index - 1] : null;
  changeWithUndo(() => updateSelected(changes), `Removed ${name ?? 'the reference'} from the comparison${next?.display_label ? `: compared with ${next.display_label} now` : ''}`, { key: 'remove-reference', icon: 'cross', ...options });
};
