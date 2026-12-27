// The options a visualization gives its viewer, and which visualization a file is of: the Output files open a file like
// the run's card shows it, with the viewer and the options qaboard.yaml chose.
import { matches } from "./addedViews";

// A visualization's keys are its viewer's options. React keeps `key` for itself: viewers get it as `row_key` (CSV's `key: peak`)
export const view_options_of = ({ key, ...view }) => key === undefined ? view : { ...view, row_key: key };

// The first visualization whose path matches the file, hidden or not. Not those whose viewer takes the pattern itself
// (display: viewer): they show a set of files, not this one.
export const view_of_file = (views, path) => (views ?? []).find(view =>
  typeof view.path === 'string' && view.display !== 'viewer' && matches(view.path, path));

// What visualizations say about where they show, not how: a file opens the same with or without these
const NOT_OPTIONS = new Set(['name', 'label', 'path', 'display', 'default_hidden', 'cover', 'automatic', 'added']);
export const has_viewer_options = view => Object.keys(view).some(key => !NOT_OPTIONS.has(key));

// Files people may want to read, or diff line by line, though a visualization draws them: the Output files are also for
// checking what changed exactly
export const is_readable = path => /\.(json|jsonl|ndjson|txt|log|md|csv|tsv|xvg|xml|html?|svg|ya?ml|toml|ini|cfg|hex|folded|collapsed|trx|tap)$/i.test(path ?? '');
