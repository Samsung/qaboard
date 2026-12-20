// Changes what the page shows, then says so with an Undo.
// What's selected is in the URL (src/selection.js): changing it changes nothing on the server, and the browser's Back
// undoes it too. The toast is for those who don't know that, or fear the header's menus edit their results.
import { history } from "./router";
import { toaster } from "./toaster";

const here = () => `${window.location.pathname}${window.location.search}${window.location.hash}`;

// change: changes the selection (it may return a promise, e.g. to look up a branch's latest commit first)
// message: what changed, e.g. "The reference shows v1.2 now". Nothing changed (the same URL): no toast.
// key: one toast at a time for the same kind of change
export const changeWithUndo = (change, message, { key = 'selection-undo', icon = 'eye-open' } = {}) => {
  const before = here();
  return Promise.resolve(change()).then(() => {
    if (here() === before) return;
    toaster.show({
      message,
      icon,
      action: { text: 'Undo', icon: 'undo', onClick: () => history.push(before) },
    }, key);
  });
};
