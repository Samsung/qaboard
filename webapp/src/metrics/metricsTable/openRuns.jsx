// The runs of the metrics tables, and of the layouts of Visualizations (src/layouts/), open in the run pane: click a row,
// or use the arrows and Enter. Which run is open, and the next one: src/routing/currentRun.js. In places without a pane
// (OpensRunsContext), e.g. Trends, rows don't open.
import { useContext, useEffect, useEffectEvent, useMemo, useRef } from "react";
import { Icon } from "@blueprintjs/core";

import {
  OpensRunsContext, enterRun, moveCursor, openRun, run_element, stepRun, useCurrentRunStore, useIsCurrentRun, useIsCursor, useShownRuns,
} from "../../routing/currentRun";
import { ref } from "../../publicIds";
import { runName } from "../../utils/runName";
import { grow_from_tile } from "../../components/runPane/transition";

// What people do something else with in a row: tags and their menus, links, buttons. A run's name opens its menu on
// hover only: clicking it opens the run.
const others = 'a, button, input, label, summary, [role="button"], .bp6-tag, .bp6-popover-target:not(.run-name-target)';
const selects_text = row => {
  const selection = window.getSelection?.();
  return !!selection && !selection.isCollapsed && selection.toString().trim() !== '' && selection.containsNode(row, true);
};

// How a view shows its runs. Tables: a row each.
// - item: the elements of the runs. covered(item): the height of what stays above them when the page scrolls
// - step(event, item): how many runs further an arrow goes, 0 when it isn't for us. `run`: the one that is open, if any
// - button_covers: the run's button is as large as it: clicking it is like clicking the row
const table_rows = {
  item: 'tr[data-run]',
  // no table: people went to another view, that shows the run as a card, while the page still scrolled to its row
  covered: row => [...row.closest('table')?.querySelectorAll('thead tr.stick') ?? []].reduce((height, tr) => height + tr.offsetHeight, 0),
  step: ({ key }, _row, run) => run !== null ? 0 : { ArrowUp: -1, ArrowDown: 1 }[key] ?? 0,
};

// Brings a run's row between the table's header, that stays at the top, and the bottom of the window, with a margin
// (a row), so that people see that there is more
const show_row = (row, top, covered) => {
  const rect = row.getBoundingClientRect();
  const margin = Math.min(rect.height, 40);
  const above = rect.top - margin - (top + covered(row));
  const below = rect.bottom + margin - (window.innerHeight - 16);
  if (above < 0) window.scrollBy(0, above);
  else if (below > 0) window.scrollBy(0, below);
  return above < 0 || below > 0;
};
// The rows far from the screen have a height the browser guessed (content-visibility): once they're on it, they and those
// above get their own. Not when people went to another run meanwhile.
const settle_row = (run, top, covered, tries = 5) => {
  const { run: current, cursor } = useCurrentRunStore.getState();
  const row = (current ?? cursor) === run ? run_element(run) : null;
  if (row && show_row(row, top, covered) && tries > 0) requestAnimationFrame(() => requestAnimationFrame(() => settle_row(run, top, covered, tries - 1)));
};

// A row that isn't rendered is once the page scrolled near it, a few frames later
const bring_row = (run, scroll_near, top, covered, tries = 10) => {
  if (run_element(run)) return settle_row(run, top, covered);
  if (tries === 0) return undefined;
  scroll_near();
  return requestAnimationFrame(() => bring_row(run, scroll_near, top, covered, tries - 1));
};

const no_props = {};

// outputs: the table's rows, [[id, output]], in their order. stickyTop: like TableScroller's. view: see table_rows.
// => { opens, table_props, reach }: whether rows open, the <table>'s handlers, and VirtualTbody's `reach`
export const useOpenRuns = ({ outputs, stickyTop, enabled = true, view = table_rows }) => {
  const opens = useContext(OpensRunsContext) !== null && enabled;
  const runs = useMemo(() => opens ? outputs.map(([, output]) => ref(output)) : null, [opens, outputs]);
  useShownRuns(runs);

  const reach = useRef(null);
  const show = useEffectEvent(run => {
    const index = runs?.indexOf(run) ?? -1;
    if (index >= 0) bring_row(run, () => reach.current?.(index), stickyTop ?? 0, view.covered);
  });
  // The current run's row stays in view as people step through them, from here or from the pane
  useEffect(() => {
    if (!opens) return undefined;
    return useCurrentRunStore.subscribe((state, previous) => {
      const run = state.run !== previous.run ? state.run : state.run === null && state.cursor !== previous.cursor ? state.cursor : null;
      // once the page made room for the pane
      if (run !== null) requestAnimationFrame(() => show(run));
    });
  }, [opens]);
  // ...and links open the page at that run
  const has_rows = opens && outputs.length > 0;
  useEffect(() => {
    const { run } = useCurrentRunStore.getState();
    if (has_rows && run !== null) requestAnimationFrame(() => show(run));
  }, [has_rows]);

  if (!opens) return { opens, table_props: no_props, reach };
  const onClick = event => {
    const { target } = event;
    if (event.defaultPrevented || event.button !== 0 || !(target instanceof Element)) return;
    // not from the menus of the row, that React bubbles through their portals
    const row = target.closest(view.item);
    if (!row || !event.currentTarget.contains(row)) return;
    const run = runs.find(run => String(run) === row.dataset.run);
    if (run === undefined) return;
    const button = target.closest('[data-open-run]');
    // the keyboard's Enter is a click without a pointer
    if (button && !(view.button_covers && event.detail > 0)) return grow_from_tile(run, () => enterRun(run));
    if ((!button && target.closest(others)) || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || selects_text(row)) return;
    grow_from_tile(run, () => openRun(run));
    // not the box the table scrolls in, that a click focuses: the arrows and screen readers go on from this run
    row.querySelector('[data-open-run]')?.focus({ preventScroll: true, focusVisible: false });
  };
  // On a run's button, before the pane is open, the arrows go from row to row. Then they are the pane's (runPane/keys.js)
  const onKeyDown = event => {
    if (!event.key?.startsWith('Arrow') || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    if (!(event.target instanceof Element) || !event.target.matches('[data-open-run]')) return;
    const { run } = useCurrentRunStore.getState();
    const by = view.step(event, event.target.closest(view.item), run);
    if (!by) return;
    event.preventDefault();
    if (run === null) moveCursor(by);
    else stepRun(by);
  };
  return { opens, table_props: { onClick, onKeyDown, 'data-opens-runs': '' }, reach };
};

// The attributes of a run's <tr>
export const useRunRow = (output, opens) => {
  const run = ref(output);
  const is_current = useIsCurrentRun(run);
  return opens ? { 'data-run': run, 'aria-current': is_current || undefined } : no_props;
};

// At the end of the run's name, on hover, focus, or when it's open: says that the row opens, and is what keyboards and
// screen readers use. One per table is a stop of the Tab key: the arrows go to the others.
export const OpenRunButton = ({ output }) => {
  const run = ref(output);
  const is_current = useIsCurrentRun(run);
  const is_cursor = useIsCursor(run);
  return <button
    type="button"
    className="open-run"
    data-open-run
    tabIndex={is_cursor ? 0 : -1}
    aria-label={`Open the outputs of ${runName(output)}`}
    aria-expanded={is_current}
    aria-controls={is_current ? 'run-pane' : undefined}
    title="Open its outputs (or click the row)"
  >
    <Icon icon="drawer-right" size={14} aria-hidden/>
  </button>;
};
