// @ts-check
// The references people had on the last commit they compared with several: opening another commit from a list starts from the
// default reference, and we offer them (LastReferences.jsx). We never put them back ourselves: links must show the same to
// everyone, and people wouldn't know why a commit is compared with results they didn't choose there.
// In this tab only, until they're dismissed or replaced: what someone compared yesterday isn't what they do today.
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

import { reference_colors, references_changes, same_side } from "./references";

/** @import { Comparison, Reference, Selection, SelectionChanges, Side } from "../api/types" */
/** name: what the page called it. commit_id: null for the latest on the reference branch @typedef {Side & { name: string }} RememberedSide */
/** @typedef {Pick<Selection, "ref_index" | "base" | "color_new"> & { project: string, commit: string | null, references: RememberedSide[] }} Remembered */
/** @typedef {Pick<Comparison, "project" | "selected" | "references" | "new_commit">} Compared */

export const useLastReferences = create(persist(
  /** @type {() => { last: Remembered | null }} */
  () => ({ last: null }),
  { name: 'qaboard.last-references', storage: createJSONStorage(() => sessionStorage) },
));
export const forget = () => useLastReferences.setState({ last: null });

// The latest on the reference branch, that people didn't give a name to
/** @type {(reference: Reference, label: string) => boolean} */
const follows = (reference, label) => !!reference.is_default && reference.origin?.kind === 'latest' && !label;

// What to remember of what the page shows (useComparison()). null: a single reference, there's nothing to set up again
// Those that follow the reference branch still do: we remember no id. (The page writes the one it found in the URL.)
/** @type {(comparison: Compared) => Remembered | null} */
export const to_remember = ({ project, selected, references, new_commit }) => {
  if (selected.references.length < 2 || references.length !== selected.references.length) return null;
  const colors = reference_colors(selected.references, selected.color_new);
  return {
    project,
    commit: selected.new_commit_id || new_commit?.id || null,
    ref_index: selected.ref_index,
    base: selected.base,
    color_new: selected.color_new,
    references: selected.references
      .map(({ project: side_project, commit_id, batch, filter, label, together }, i) => ({ project: side_project, commit_id: follows(references[i], label) ? null : commit_id, batch, filter, label, together, color: colors[i], name: references[i].display_label }))
      // removed, but the page still has its row
      .filter(side => side.commit_id !== ''),
  };
};
/** @param {Remembered | null} last */
export const remember = last => {
  if (last && JSON.stringify(last) !== JSON.stringify(useLastReferences.getState().last)) useLastReferences.setState({ last });
};

// What to offer on the page shown, or null: { names, changes }. changes: for updateSelected
// Nothing when people already chose: several references, or one that they didn't have.
/** @type {(remembered: Remembered | null, comparison: Compared) => { names: string[], changes: SelectionChanges } | null} */
export const offer = (remembered, { project, selected, references, new_commit }) => {
  if (!remembered || remembered.project !== project || selected.references.length !== 1) return null;
  const id = selected.new_commit_id || new_commit?.id;
  if (!id || !references[0]) return null;
  const [chosen] = selected.references;
  // those that follow the reference branch: its latest commit, now
  const [{ is_default, commit_id: latest }] = references;
  const last = { ...remembered, references: remembered.references.map(side => side.commit_id === null && side.project === project && is_default ? { ...side, commit_id: latest } : side) };
  // its id may be the one of the latest commit on the reference branch, or not known yet
  /** @param {RememberedSide} side */
  const is_shown = side => same_side(side, chosen) || same_side(side, references[0]);
  if (chosen.commit_id !== null && !last.references.some(is_shown)) return null;
  // the results of this page may be one of those they were compared with
  /** @param {RememberedSide} side */
  const is_new = side => same_side(side, { project: selected.new_project, commit_id: id, batch: selected.selected_batch_new, filter: selected.filter_batch_new });
  const kept = last.references.filter(side => !is_new(side));
  if (!kept.some(side => !is_shown(side))) return null;
  const compared = Math.max(0, kept.indexOf(last.references[last.ref_index]));
  return {
    names: kept.map(side => side.name),
    changes: { ...references_changes(kept.map(({ name: _name, ...side }) => side), compared, last.color_new), base: last.base },
  };
};
