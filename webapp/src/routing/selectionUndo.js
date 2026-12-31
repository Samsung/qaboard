// @ts-check
// Changes what the page shows, then says so with an Undo.
// What's selected is in the URL (src/routing/selection.js): changing it changes nothing on the server, and the browser's Back
// undoes it too. The toast is for those who don't know that, or fear the header's menus edit their results.
import { history } from "./router";
import { toaster } from "../toaster";
import { is_typing } from "../utils/keyboard";

const here = () => `${window.location.pathname}${window.location.search}${window.location.hash}`;

// change: changes the selection (it may return a promise, e.g. to look up a branch's latest commit first)
// message: what changed, e.g. "The reference shows v1.2 now". Nothing changed (the same URL): no toast.
// key: one toast at a time for the same kind of change
// onUndo: before it's undone, e.g. to say where the focus goes
// Ctrl+Z undoes it too, while the toast is there: from the keyboard, the toast is far away. The last one: each kind of change
// has its toast.
/** @type {(() => void) | null} */
let undo_last = null;
if (typeof window !== 'undefined') window.addEventListener('keydown', event => {
  if (!undo_last || event.key?.toLowerCase() !== 'z' || !(event.ctrlKey || event.metaKey) || event.shiftKey || event.altKey || event.defaultPrevented || is_typing(event.target)) return;
  event.preventDefault();
  undo_last();
});

/**
 * @param {() => any} change
 * @param {string} message
 * @param {{ key?: string, icon?: import("@blueprintjs/icons").IconName, onUndo?: () => void }} [options]
 */
export const changeWithUndo = (change, message, { key = 'selection-undo', icon = 'eye-open', onUndo } = {}) => {
  const before = here();
  return Promise.resolve(change()).then(() => {
    if (here() === before) return;
    const undo = () => {
      if (undo_last === undo_by_key) undo_last = null;
      onUndo?.();
      history.push(before);
    };
    const undo_by_key = () => {
      undo();
      toaster.dismiss?.(key);
    };
    undo_last = undo_by_key;
    toaster.show({
      message,
      icon,
      // time to read what changed, and to go to Undo
      timeout: 10000,
      action: { text: 'Undo', icon: 'undo', onClick: undo },
      onDismiss: () => { if (undo_last === undo_by_key) undo_last = null; },
    }, key);
  });
};
