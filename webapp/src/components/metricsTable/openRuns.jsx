// The metrics tables' runs open in the run pane: click a row, or use the arrows and Enter. Which run is open, and the
// next one: src/currentRun.js. In places without a pane (OpensRunsContext), e.g. Trends, rows don't open.
import { useContext, useEffect, useEffectEvent, useMemo, useRef } from "react";
import { Icon } from "@blueprintjs/core";

import {
  OpensRunsContext, enterRun, moveCursor, openRun, run_element, useCurrentRunStore, useIsCurrentRun, useIsCursor, useShownRuns,
} from "../../currentRun";
import { ref } from "../../publicIds";
import { runName } from "../../utils/runName";

// What people do something else with in a row: tags and their menus, links, buttons. A run's name opens its menu on
// hover only: clicking it opens the run.
const others = 'a, button, input, label, summary, [role="button"], .bp6-tag, .bp6-popover-target:not(.run-name-target)';
const selects_text = row => {
  const selection = window.getSelection?.();
  return !!selection && !selection.isCollapsed && selection.toString().trim() !== '' && selection.containsNode(row, true);
};

// Brings a run's row between the table's header, that stays at the top, and the bottom of the window, with a row of
// margin, so that people see what's next
const show_row = (row, top) => {
  const header = [...row.closest('table').querySelectorAll('thead tr.stick')].reduce((height, tr) => height + tr.offsetHeight, 0);
  const rect = row.getBoundingClientRect();
  const above = rect.top - rect.height - (top + header);
  const below = rect.bottom + rect.height - (window.innerHeight - 16);
  if (above < 0) window.scrollBy(0, above);
  else if (below > 0) window.scrollBy(0, below);
};

// A row that isn't rendered is once the page scrolled near it, a few frames later
const bring_row = (run, scroll_near, top, tries = 10) => {
  const row = run_element(run);
  if (row) return show_row(row, top);
  if (tries === 0) return undefined;
  scroll_near();
  return requestAnimationFrame(() => bring_row(run, scroll_near, top, tries - 1));
};

const no_props = {};

// outputs: the table's rows, [[id, output]], in their order. stickyTop: like TableScroller's.
// => { opens, table_props, reach }: whether rows open, the <table>'s handlers, and VirtualTbody's `reach`
export const useOpenRuns = ({ outputs, stickyTop, enabled = true }) => {
  const opens = useContext(OpensRunsContext) !== null && enabled;
  const runs = useMemo(() => opens ? outputs.map(([, output]) => ref(output)) : null, [opens, outputs]);
  useShownRuns(runs);

  const reach = useRef(null);
  const show = useEffectEvent(run => {
    const index = runs?.indexOf(run) ?? -1;
    if (index >= 0) bring_row(run, () => reach.current?.(index), stickyTop ?? 0);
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
    const row = target.closest('tr[data-run]');
    if (!row || !event.currentTarget.contains(row)) return;
    const run = runs.find(run => String(run) === row.dataset.run);
    if (run === undefined) return;
    if (target.closest('[data-open-run]')) return enterRun(run);
    if (target.closest(others) || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || selects_text(row)) return;
    openRun(run);
    // not the box the table scrolls in, that a click focuses: the arrows and screen readers go on from this run
    row.querySelector('[data-open-run]')?.focus({ preventScroll: true, focusVisible: false });
  };
  // On a run's button, before the pane is open, the arrows go from row to row. Then they are the pane's (runPane/keys.js)
  const onKeyDown = event => {
    const by = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!by || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey || useCurrentRunStore.getState().run !== null) return;
    if (!(event.target instanceof Element) || !event.target.matches('[data-open-run]')) return;
    event.preventDefault();
    moveCursor(by);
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
