// The run people are on, on a commit's page: which one it is, the runs shown around it, in order, and how to go from
// one to the next. The same for every view and layout: the metrics tables, the run pane (components/runPane/)...
// Design: docs/design/exploring-runs.md
//
// Runs are named by their public id (`ref` in publicIds.js), as in the URL: ?run=.
// The URL is where it's kept (links, reloads), but it isn't written at each step: people hold an arrow down, browsers
// limit how often pages change their URL, and each change renders the whole page. The store has the current run at
// once, the URL gets it when people pause.
//
// A view that shows runs:
// - says which, in their order: useShownRuns(runs)
// - marks each run's element with data-run={run}, and the button that opens it, if any, with data-open-run: people keep
//   their place and the focus with them
// - asks which is the current one: useIsCurrentRun(run) in each row or tile (only those that change render again), or
//   useCurrentRun() where all of it is needed.
import { createContext, useLayoutEffect, useState } from "react";
import { create } from "zustand";
import { useShallow } from "zustand/react/shallow";

import { history } from "./router";
import { parse_query, updateSelected } from "./selection";
import { parse_ref } from "../publicIds";
import { resetAfterEachTest } from "../testState";

const run_in_url = () => parse_ref(parse_query(window.location.search).run);

const no_runs = [];
export const useCurrentRunStore = create(() => ({
  // the current run, or null
  run: run_in_url(),
  // the runs the view shows, in its order, or null when it doesn't say; `batch`: the batch's, for those views
  shown: null,
  batch: no_runs,
  // where the keyboard is: the current run, else the last one, else the first one shown
  cursor: null,
}));

const shown_runs = state => state.shown ?? state.batch;
// the runs shown, in their order, for handlers
export const shown_now = () => shown_runs(useCurrentRunStore.getState());
const update = changes => useCurrentRunStore.setState(state => {
  const next = { ...state, ...changes };
  const shown = shown_runs(next);
  const cursor = [next.run, next.cursor].find(run => run !== null && shown.includes(run)) ?? shown[0] ?? null;
  return { ...changes, cursor };
});


// The URL
export const write_delay = 200;
let writing = null;
resetAfterEachTest(() => {
  clearTimeout(writing);
  writing = null;
});
const write = () => {
  writing = null;
  updateSelected({ current_run: useCurrentRunStore.getState().run }, { replace: true });
};
const setRun = run => {
  if (run === useCurrentRunStore.getState().run) return;
  update({ run });
  clearTimeout(writing);
  writing = setTimeout(write, write_delay);
};

// Links, and the back button: the URL says. Until we wrote where people are, other changes to the page's URL (a filter
// typed...) have the previous run.
let { pathname } = history.location;
history.listen(({ location }) => {
  const same_page = location.pathname === pathname;
  pathname = location.pathname;
  if (writing !== null && same_page) return;
  clearTimeout(writing);
  writing = null;
  const run = run_in_url();
  if (run !== useCurrentRunStore.getState().run) update({ run });
});


// The run `by` places after `run` in the runs shown. null at the ends. From a run that isn't shown, e.g. filtered out
// since: the first one, or the last one.
export const run_after = (shown, run, by) => {
  const index = shown.indexOf(run);
  if (index < 0) return (by > 0 ? shown[0] : shown.at(-1)) ?? null;
  return shown[index + by] ?? null;
};

// The element that shows a run, if it's on the page
export const run_element = run => run === null || run === undefined ? null : document.querySelector(`[data-run="${CSS.escape(String(run))}"]`);
// by_keys: people went there with the arrows, j, k... They see where they are, also when they used the mouse before: Firefox
// only knows when it's told
const focus_run = (run, { by_keys } = {}) => {
  const element = run_element(run);
  (element?.querySelector('[data-open-run]') ?? element)?.focus({ preventScroll: true, ...by_keys && { focusVisible: true } });
};

// Opening and closing the pane changes the page's width: what's above the run wraps differently. People keep the run
// where it was on the screen: its place before the change, that restore_place() gives it back after.
let place = null;
const save_place = run => {
  const element = run_element(run);
  place = element ? { run, top: element.getBoundingClientRect().top } : null;
};
export const restore_place = ({ done = false } = {}) => {
  const element = place && run_element(place.run);
  const delta = element ? element.getBoundingClientRect().top - place.top : 0;
  if (done) place = null;
  if (Math.abs(delta) >= 1) window.scrollBy(0, delta);
};

// For views that show the runs themselves (the run cards): nothing opens. null: none
export const goToRun = setRun;

export const openRun = run => {
  if (useCurrentRunStore.getState().run === null) save_place(run);
  setRun(run);
};
// From the button of a run's row: opens it, or when it's open already, the focus goes to its outputs
export const enterRun = run => {
  if (run === useCurrentRunStore.getState().run) document.querySelector('[data-run-pane-title]')?.focus({ preventScroll: true });
  else openRun(run);
};
// the focus goes back to the run's row, unless people went on to something else
export const closeRun = ({ focus = true } = {}) => {
  const { run } = useCurrentRunStore.getState();
  if (run === null) return;
  save_place(run);
  setRun(null);
  if (focus) requestAnimationFrame(() => focus_run(run));
};
// by: 1 for the next run, -1 for the previous one. The focus follows when it's on a run
export const stepRun = by => {
  const state = useCurrentRunStore.getState();
  const next = run_after(shown_runs(state), state.run, by);
  if (next === null) return;
  const follows = !!document.activeElement?.closest('[data-run]');
  setRun(next);
  if (follows) requestAnimationFrame(() => focus_run(next, { by_keys: true }));
};
// The focus goes to where the keyboard is in the runs, from elsewhere on the page
export const focusCursor = () => {
  const { cursor } = useCurrentRunStore.getState();
  run_element(cursor)?.scrollIntoView?.({ block: 'nearest' });
  focus_run(cursor, { by_keys: true });
};
// The same without opening a run: the arrows on the rows, before the pane is open
export const moveCursor = by => {
  const state = useCurrentRunStore.getState();
  const next = run_after(shown_runs(state), state.cursor, by);
  if (next === null) return;
  update({ cursor: next });
  requestAnimationFrame(() => focus_run(next, { by_keys: true }));
};


const same_runs = (a, b) => a === b || (a?.length === b?.length && !!a?.every((run, index) => run === b[index]));

// The runs a view shows, in its order. null: it doesn't say (the batch's are used).
// `batch`: from the page, for the views that don't say
export const useShownRuns = (shown, { batch = false } = {}) => {
  // a new list of the same runs isn't a change
  const [runs, setRuns] = useState(shown);
  if (!same_runs(runs, shown)) setRuns(shown);
  useLayoutEffect(() => {
    if (!runs) return undefined;
    const key = batch ? 'batch' : 'shown';
    update({ [key]: runs });
    return () => {
      if (useCurrentRunStore.getState()[key] === runs) update({ [key]: batch ? no_runs : null });
    };
  }, [runs, batch]);
};

export const useIsCurrentRun = run => useCurrentRunStore(state => state.run === run);
// whether it's the one run the Tab key stops at
export const useIsCursor = run => useCurrentRunStore(state => state.cursor === run);

// { run, shown, index, previous, next }: index is -1 when the run isn't among those shown, previous and next are null
// at the ends
export const useCurrentRun = () => useCurrentRunStore(useShallow(state => {
  const shown = shown_runs(state);
  const { run } = state;
  return { run, shown, index: shown.indexOf(run), previous: run_after(shown, run, -1), next: run_after(shown, run, 1) };
}));

// Whether a run can open in the pane, where we are on the page: (output) => boolean, or null where there is no pane
export const OpensRunsContext = createContext(null);
