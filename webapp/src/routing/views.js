// @ts-check
// The commit page's views: the one place for their id (in ?selected_views=), name, icon and hint (the sidebar, the
// page's title, the tab's title), and whether the header shows the references' rows above them.
// Ids are named like the views. Older ids (links, bookmarks, qaboard.yaml's `outputs.default_tab_details`, links
// built by a `qa` or a server of another version) keep working: `normalize_view` reads them, the app writes new ids.

// label: the view's name, in sentence case. short: its name where the context says the rest (the Metrics view's switch).
// reference_bar: false when the view is about the new commit only (the header hides the references' rows).
// heading: the title above the view, when its name in the sidebar doesn't say enough.
// destination: people open it in its own tab, so the tab's title says it (routing/pageTitle.js).
// The sidebar lists them all but `artifacts`, rarely opened: it's in the Code menu.
// results: a view of the runs' results: hidden while the commit has none, and the View options apply to it.
/** @import { IconName } from "@blueprintjs/core" */
/**
 * @type {Record<string, { label: string, short?: string, heading?: string, icon: IconName, hint: string, title?: string,
 *   metrics?: boolean, results?: boolean, options?: boolean, destination?: boolean, reference_bar?: boolean }>}
 */
export const VIEWS = {
  'summary': {
    label: 'Summary', icon: 'dashboard', metrics: true, results: true,
    hint: "The batch's metrics, aggregated over all its runs, compared with the reference.",
    title: "The batch's metrics, aggregated over its runs, vs the reference",
  },
  'metrics-table': {
    label: 'Metrics table', short: 'Table', icon: 'locate', metrics: true, results: true,
    hint: "Each run's metrics, colored by how they compare to their targets.",
    title: "Each run's metrics, against their targets",
  },
  'metrics-diff': {
    label: 'Metrics diff', short: 'Diff', icon: 'heat-grid', metrics: true, results: true,
    hint: 'For each run, how its metrics changed versus its reference run: find regressions.',
    title: 'How each run changed vs its reference run',
  },
  'visualizations': {
    label: 'Visualizations', icon: 'media', results: true,
    hint: 'Images, videos, plots, point clouds... of each run, side by side with the reference, as configured in qaboard.yaml.',
  },
  'output-files': {
    label: 'Output files', icon: 'folder-open', results: true,
    hint: 'All the files each run created, and which differ from the reference (bit-accuracy).',
  },
  'logs': {
    label: 'Logs', icon: 'console', results: true, destination: true,
    hint: "The logs of each run, next to its reference's, and of the batch's submission: why runs failed.",
  },
  'artifacts': {
    label: 'Artifacts', icon: 'box',
    hint: "The files QA-Board needs to run this commit again (build, models, scripts), and what changed since the reference.",
  },
  'local-changes': {
    label: 'Local changes', icon: 'git-new-branch', destination: true,
    hint: "The code changes the local runs had, which weren't committed or pushed: see them, and how to get that code back.",
  },
  'test-lists': {
    label: 'Test lists', icon: 'layout-group-by', reference_bar: false, destination: true,
    hint: 'The lists of tests you can run with qa batch: see and edit their definitions.',
  },
  'tuning': {
    label: 'Run tests / tuning', heading: 'Run tests on this commit', icon: 'play', reference_bar: false, destination: true,
    hint: 'Run this commit on more tests, or with other parameters, from the web app.',
  },
  // one run (?simulation=): opened from its card's Simulation button, not from the sidebar
  'simulation': {
    label: 'Simulation', icon: 'wrench', results: true, options: false, reference_bar: false, destination: true,
    hint: "One run's blocks in order, their parameters and images: change values and run it again.",
  },
  'tuning-analysis': {
    label: 'Tuning analysis', icon: 'predictive-analysis', results: true, destination: true,
    hint: 'Compares runs that tried different parameters: the best values, the parameters that matter.',
  },
};

// The ids views had before they were named like the views, and other names people write by hand
/** @type {Record<string, string>} */
export const VIEW_ALIASES = {
  'metrics': 'metrics-table',
  'table-kpi': 'metrics-table',
  'table-compare': 'metrics-diff',
  'output-list': 'visualizations',
  'bit-accuracy': 'output-files',
  'parameters': 'artifacts',
  'groups': 'test-lists',
  'optimization': 'tuning-analysis',
};

// A view's id as the app uses it, from any id people or older versions wrote: `bit_accuracy`, `output-list`...
/** @type {<T>(view: T) => T | string} */
export const normalize_view = view => {
  if (typeof view !== 'string') return view;
  const id = view.trim().replace(/_/g, '-');
  return VIEW_ALIASES[id] ?? id;
};

// The views to show, from what a link or qaboard.yaml lists: ids that name no view are left out. undefined when none is
// left, so that the page opens on its default view, not on an empty page.
/** @type {(views: unknown) => string[] | undefined} */
export const normalize_views = views => {
  const known = /** @type {any[]} */ ([]).concat(views ?? []).map(normalize_view).filter(view => Object.hasOwn(VIEWS, view));
  return known.length > 0 ? known : undefined;
};

/** @type {(view: string) => string} */
export const view_label = view => VIEWS[normalize_view(view)]?.label ?? view;

// The views of the metrics: one entry in the sidebar, switched from the page
export const metrics_views = Object.keys(VIEWS).filter(id => VIEWS[id].metrics);
/** @param {string} view */
export const is_metrics_view = view => metrics_views.includes(view);

// The views of the runs' results
export const results_views = Object.keys(VIEWS).filter(id => VIEWS[id].results);
// ...and those the page's view options change
/** @param {string} view */
export const has_view_options = view => results_views.includes(view) && VIEWS[view].options !== false;

// Whether the commit's header shows the references' rows: not in views about the new commit only
/** @param {string[]} selected_views */
export const shows_reference_bar = selected_views => !selected_views.some(view => VIEWS[view]?.reference_bar === false);
