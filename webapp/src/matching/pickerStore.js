// @ts-check
// Which run's reference picker is open (src/matching/ReferenceMatchTag.jsx): from its tag on the run card, or the
// run's menu ("Compare with another reference run…"). One at a time.
import { create } from "zustand";

/** @typedef {{ open_for: string | null, open: (id: number | string) => void, close: () => void }} ReferencePicker */
export const useReferencePicker = create(/** @type {import("zustand").StateCreator<ReferencePicker>} */ (set => ({
  open_for: null,
  open: id => set({ open_for: String(id) }),
  close: () => set({ open_for: null }),
})));
