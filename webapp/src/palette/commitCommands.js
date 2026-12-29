// The commit page's commands in the palette (pageCommands.js): its views, the runs that need a look, how runs show.
// Pure: commitPage/CiCommitResults.jsx gives what the page shows and what changes it.
import { attention_kinds } from "../selectors/attention";
import { VIEWS, results_views } from "../routing/views";
import { only_failed_filter, shows_only_failed, without_failed_filter } from "../utils/runFilters";
import { ref } from "../publicIds";
import { plural } from "../utils/plural";


// The kinds of runs people go through, one after the other. `suggested`: the first of them that has runs
const steps = {
  failed: { title: 'Next failed run', icon: 'error', keywords: 'crashed errors go to', suggested: true },
  missed: { title: 'Next run that misses its targets', icon: 'warning-sign', keywords: 'missed target go to', suggested: true },
  regressed: { title: 'Next regressed run', icon: 'trending-down', keywords: 'regression worse go to', suggested: true },
  improved: { title: 'Next improved run', icon: 'trending-up', keywords: 'improvement better go to' },
};

export const layout_commands = {
  cards: { title: 'Show the runs as cards', icon: 'list-detail-view', keywords: 'layout viewers' },
  sheet: { title: 'Show the runs as a contact sheet', icon: 'grid-view', keywords: 'layout images row' },
  tiles: { title: 'Show the runs as tiles', icon: 'layout-grid', keywords: 'layout thumbnails covers' },
  rows: { title: 'Show the runs as rows', icon: 'list', keywords: 'layout lines compact' },
};

// The runs in the page's order: that of its sections, folded ones too, then their kind
const runs_by_kind = ({ new_batch, sections, attention }) => {
  const outputs = new_batch?.outputs ?? {};
  const ids = sections ? sections.flatMap(section => section.ids) : new_batch?.filtered?.outputs ?? [];
  const kinds = {};
  ids.forEach((id, position) => {
    const kind = attention?.[id]?.kind;
    if (kind && outputs[id]) (kinds[kind] ??= []).push({ run: ref(outputs[id]), position });
  });
  // where the current run is, whatever its kind
  return { kinds, position_of: run => ids.findIndex(id => outputs[id] && ref(outputs[id]) === run) };
};
// after the current run, then from the start again
export const next_of_kind = (runs, position) => (runs.find(run => run.position > position) ?? runs[0])?.run ?? null;

/**
 * - selected_views, has_results, has_local_changes: the views shown, and those there are
 * - new_batch, sections, attention, current_run: useComparison()'s and src/routing/currentRun.js's
 * - filter: the runs' filter. layouts, layout: those offered, the one shown ([] where runs have none)
 * - view_url(view), goToView(view), goToRun(run) or null where the view shows no runs, setFilter(filter), setLayout(layout)
 * - toggleOptions: opens or closes the View options, undefined without them
 */
export const commit_commands = ({
  selected_views, has_results, has_local_changes, new_batch, sections, attention, current_run, filter, layouts = [], layout,
  view_url, goToView, goToRun, setFilter, setLayout, toggleOptions,
}) => {
  const { kinds, position_of } = runs_by_kind({ new_batch, sections, attention });
  const position = position_of(current_run);
  const next = !goToRun ? [] : Object.entries(steps).filter(([kind]) => kinds[kind]).map(([kind, step]) => ({
    ...step,
    key: `next-${kind}`,
    subtitle: plural(kinds[kind].length, 'run'),
    keywords: `${step.keywords} ${attention_kinds[kind].label}`,
    run: () => goToRun(next_of_kind(kinds[kind], position)),
  }));
  const only_failed = shows_only_failed(filter);
  return [
    ...next,
    has_results && (only_failed
      ? { key: 'failed-filter', title: 'Show all the runs', icon: 'filter-remove', keywords: 'failed filter clear', suggested: true, run: () => setFilter(without_failed_filter(filter)) }
      : kinds.failed && { key: 'failed-filter', title: 'Show only the failed runs', icon: 'filter', keywords: 'filter errors crashed', run: () => setFilter(only_failed_filter(filter)) }),
    has_results && !!filter && !only_failed && { key: 'clear-filter', title: "Clear the runs' filter", subtitle: filter, icon: 'filter-remove', keywords: 'show all reset', suggested: true, run: () => setFilter('') },
    ...layouts.filter(name => name !== layout).map(name => ({
      ...layout_commands[name], key: `layout-${name}`, suggested: name === 'tiles', run: () => setLayout(name),
    })),
    toggleOptions && { key: 'view-options', title: 'Show or hide the view options', icon: 'panel-stats', shortcut: 'o', keywords: 'visualizations viewers panel', run: toggleOptions },
    ...Object.keys(VIEWS)
      .filter(view => !(selected_views.length === 1 && selected_views[0] === view))
      .filter(view => has_results || !results_views.includes(view))
      .filter(view => view !== 'local-changes' || has_local_changes)
      .map(view => ({
        key: `view-${view}`, title: VIEWS[view].label, icon: VIEWS[view].icon, keywords: 'view open go to',
        url: view_url(view), run: () => goToView(view),
      })),
  ].filter(Boolean);
};
