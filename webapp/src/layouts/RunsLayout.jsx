// The runs of Visualizations as tiles or rows, in the page's order and sections: OutputCardsList gives them instead of
// cards. They open in the run pane, with the pointer or the keyboard (metricsTable/openRuns.jsx).
import { createContext, useContext, useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from "react";

import { useOpenRuns } from "../metrics/metricsTable/openRuns";
import { distinctSummary } from "../configurations/tokens";
import { useSharedConfiguration } from "../configurations/ConfigurationsTags";
import { moveCursor, openRun, run_element, shown_now, useCurrentRunStore } from "../routing/currentRun";
import { is_named } from "../publicIds";
import { useVisualizationsOrder } from "../stores/prefs";
import { has_covers } from "./cover";
import { fitting_metrics, grid_step, narrow_below, two_lines_below } from "./grid";
import { list_metrics, metric_width } from "./metrics";
import { usePeekKey } from "./peek";
import { Tile } from "./Tile";
import { Row, RowsHeader } from "./Row";
import { useCoverFacts } from "./useCoverFacts";
import styles from "./layouts.module.css";

// what all the runs of the list share
const ListContext = createContext(null);

// The list's width. Narrower, rows take two lines, once the browser has told the new width: the run people are at stays
// where it was
const place_of_run = list => {
  const { run } = useCurrentRunStore.getState();
  const element = run !== null ? run_element(run) : document.activeElement?.closest('[data-run]');
  return element && list.contains(element) ? { element, top: element.getBoundingClientRect().top } : null;
};
const useWidth = () => {
  const ref = useRef(null);
  const placeRef = useRef(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const element = ref.current;
    setWidth(element.clientWidth);
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(entries => {
      placeRef.current = place_of_run(element);
      setWidth(Math.round(entries[0].contentRect.width));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const place = placeRef.current;
    placeRef.current = null;
    const moved = place?.element.isConnected ? place.element.getBoundingClientRect().top - place.top : 0;
    if (Math.abs(moved) > 1) window.scrollBy({ top: moved, behavior: 'instant' });
  }, [width]);
  // jsdom has no layout
  return [ref, width || 1000];
};

const header_of = item => item.closest('.qa-runs-section')?.querySelector('.qa-runs-section-header')?.offsetHeight ?? 0;
// Tiles: the arrows go in the four directions. Once the pane is open, ↑ and ↓ are the pane's (runPane/keys.js): the
// previous and next run, like ← and → here
const tiles_view = {
  item: 'li[data-run]',
  button_covers: true,
  covered: header_of,
  step: ({ key }, item, run) => {
    if (run !== null) return { ArrowLeft: -1, ArrowRight: 1 }[key] ?? 0;
    const grids = [...item.closest('[data-runs-layout]').querySelectorAll('[data-runs]')];
    const columns = getComputedStyle(item.parentElement).gridTemplateColumns.split(' ').length;
    const items = grids.flatMap(grid => [...grid.children]);
    return grid_step({ key, index: items.indexOf(item), counts: grids.map(grid => grid.children.length), columns });
  },
};
const rows_view = {
  item: 'li[data-run]',
  covered: item => header_of(item) + (item.closest('[data-runs-layout]').querySelector('[data-metrics-header]')?.offsetHeight ?? 0),
  step: ({ key }, _item, run) => run !== null ? 0 : { ArrowUp: -1, ArrowDown: 1 }[key] ?? 0,
};

// From a section's header, where Shift+j goes: j goes to its first run, k to the one before
const step_from_header = event => {
  const by = { j: 1, k: -1 }[event.key];
  const toggle = event.target.closest?.('.qa-runs-section-toggle');
  if (!by || !toggle || event.ctrlKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  const sections = [...event.currentTarget.querySelectorAll('.qa-runs-section')];
  const at = sections.indexOf(toggle.closest('.qa-runs-section'));
  const runs_of = section => [...section.querySelectorAll('li[data-run]')].map(item => item.dataset.run);
  // folded: Enter unfolds it
  const name = by > 0 ? runs_of(sections[at])[0] : sections.slice(0, at).flatMap(runs_of).at(-1);
  const shown = shown_now();
  const target = shown.findIndex(run => String(run) === name);
  if (target < 0) return;
  const { run, cursor } = useCurrentRunStore.getState();
  if (run !== null) openRun(shown[target]);
  else moveCursor(target - shown.indexOf(cursor));
};

/**
 * layout: 'tiles' or 'rows'. runs: all the runs people can go through, [[id, output]], in their order: not those of
 * folded sections. batch_id: theirs. onReveal(id): shows a run that isn't, e.g. in a folded section. children: the sections, each with
 * a <RunsList/>. sorting, onSort: like the metrics tables'. The rest is OutputCardsList's.
 */
export const RunsLayout = ({ layout, project, batch_id, runs, all_runs, onReveal, top, ref_batch, attention, metrics, config, controls, onRegisterOutputOptions, labels, sorting, onSort, children }) => {
  const [ref, width] = useWidth();
  const { table_props: { onKeyDown, ...list_props }, reach: reachRef } = useOpenRuns({ outputs: runs, stickyTop: top, view: layout === 'tiles' ? tiles_view : rows_view });
  usePeekKey(layout === 'tiles');

  const reveal = useEffectEvent(run => {
    const id = all_runs.find(([, output]) => is_named(output, run))?.[0];
    if (id !== undefined) onReveal(id);
  });
  useEffect(() => {
    reachRef.current = index => reveal(shown_now()[index]);
    // a link to a run, or a step to one that isn't rendered yet
    const { run } = useCurrentRunStore.getState();
    if (run !== null) reveal(run);
    return useCurrentRunStore.subscribe((state, previous) => { if (state.run !== null && state.run !== previous.run) reveal(state.run); });
  }, [reachRef]);

  // the same columns whatever is folded
  const outputs = useMemo(() => all_runs.map(([, output]) => output), [all_runs]);
  const all_metrics = useMemo(() => list_metrics({ metrics, outputs }), [metrics, outputs]);
  const widths = useMemo(() => layout === 'rows' ? all_metrics.map(metric => metric_width(metric, outputs)) : [], [layout, all_metrics, outputs]);
  // without images in the project, no room for them. Runs started from code show theirs without any declared
  const has_images = has_covers(config);
  const nb_metrics = layout === 'rows' ? fitting_metrics({ width, widths, thumbnail: has_images }) : 0;
  const shared = useSharedConfiguration();
  // on tiles, the settings that tell runs apart, on one line that all tiles have or none
  const has_settings = useMemo(() => layout === 'tiles' && outputs.some(output => distinctSummary(output, shared) !== ''), [layout, outputs, shared]);

  const facts = useCoverFacts({ batch: batch_id, outputs, ref_batch, attention, config, controls });
  const views_order = useVisualizationsOrder(project);
  const metrics_shown = useMemo(() => layout === 'rows' ? all_metrics.slice(0, nb_metrics) : all_metrics, [layout, all_metrics, nb_metrics]);
  const list = useMemo(() => ({
    layout, project, cover_facts: facts, ref_batch, attention, available_metrics: metrics?.available_metrics, config, controls, views_order, onRegisterOutputOptions, labels,
    has_images, has_settings, shared,
    metrics: metrics_shown,
    // what the rows' columns say, their reason doesn't repeat
    shown_metrics: new Set(metrics_shown.map(({ key }) => key)),
  }), [layout, project, facts, ref_batch, attention, metrics, config, controls, views_order, onRegisterOutputOptions, labels, has_images, has_settings, shared, metrics_shown]);

  const two_lines = layout === 'rows' && width < two_lines_below;
  // there even when no metric fits: opening the pane doesn't move the rows up
  const has_header = layout === 'rows' && all_metrics.length > 0 && !two_lines;
  return <ListContext value={list}>
    {/* each run has a button: this hears them all */}
    {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions */}
    <div
      ref={ref}
      role="group"
      aria-label={layout === 'tiles' ? 'Runs, as tiles' : 'Runs, as rows'}
      className={layout === 'tiles' ? styles.tilesLayout : styles.rowsLayout}
      data-runs-layout={layout}
      data-two-lines={two_lines || undefined}
      data-narrow={(layout === 'rows' && !two_lines && width < narrow_below) || undefined}
      data-thumbnails={has_images || undefined}
      style={{ '--metrics': widths.slice(0, nb_metrics).map(size => `${size}px`).join(' ') || undefined }}
      {...list_props}
      onKeyDown={event => { step_from_header(event); if (!event.defaultPrevented) onKeyDown?.(event); }}
    >
      {has_header && <RowsHeader metrics={list.metrics} {...{ sorting, onSort }}/>}
      <div className={has_header ? styles.underHeader : undefined}>{children}</div>
    </div>
  </ListContext>;
};

// The runs of a section, or all of them. runs: [[id, output]]. in_kind: they're there for what changed in them
export const RunsList = ({ runs, in_kind = false, label }) => {
  const list = useContext(ListContext);
  const Item = list.layout === 'tiles' ? Tile : Row;
  // role: Safari forgets that lists without bullets are lists
  // oxlint-disable-next-line jsx-a11y/no-redundant-roles
  return <ul role="list" className={list.layout === 'tiles' ? styles.tiles : styles.rows} aria-label={label} data-runs>
    {runs.map(([id, output]) => <Item
      key={id}
      list={list}
      output={output}
      output_ref={list.ref_batch?.outputs?.[output.reference_id]}
      attention={list.attention[id]}
      in_kind={in_kind}
    />)}
  </ul>;
};
