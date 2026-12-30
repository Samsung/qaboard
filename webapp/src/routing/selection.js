// @ts-check
// What the user is looking at: the project, the commits compared, batches, filters, views...
//
// The URL is the only source of truth: we derive the selection from it, and we "select" by navigating.
// Links can be shared, reloads keep the state, and the browser's back/forward buttons just work.
// @ts-expect-error @types/qs isn't installed: qs is any
import qs from "qs";
import { replaceEqualDeep } from "@tanstack/react-query";

import { history, useRouter, matchRoutes } from "./router";
import { route_paths, app_paths, project_routes } from "./route_paths";
import { side_color_count } from "../design/sideColors";
import { track } from "../telemetry/analytics";
import { rules_from_query, rules_defaults } from "../matching/rules";
import { normalize_views } from "./views";
import { same_side } from "../comparison/references";
import { date_range_from_query, date_from_query, to_day } from "../utils/dateRange";
/** @import { Route, Selection, SelectionChanges, Side } from "../api/types" */
/** @typedef {{ path: string, params: Record<string, string | undefined> }} Match */

// Names in the URL's query string
/** @type {Record<string, string>} */
const url_keys = {
  ref_project: "ref_project",
  new_project: "new_project",
  ref_commit_id: "reference",
  selected_batch_new: "batch",
  selected_batch_ref: "batch_ref",
  filter_batch_new: "filter",
  filter_batch_ref: "filter_ref",
  // what users call the new and the reference results, instead of "new" and "reference"
  label_new: "label",
  label_ref: "label_ref",
  // the colors of the new results and of the reference shown, see side_colors
  color_new: "color_new",
  list_view: "view",
  color_ref: "color_ref",
  // the run people are on, by its public id. Only to write it: it's read from src/routing/currentRun.js
  current_run: "run",
  // the references that are not shown, see `references` below
  other_refs: "compare",
};

/** @type {Record<string, string>} */
const route_names = Object.fromEntries(Object.entries(route_paths).map(([name, path]) => [path, name]));
const page_routes = project_routes;

// What kind of page a route pattern is. `params`: what the pattern matched, for the pages that have sections
/** @type {(path: string, params?: Match["params"]) => Route} */
export const route_info = (path, params = {}) => {
  const name = route_names[path];
  const is_committer = name === 'committer';
  // /<project>, nothing after
  const is_home = name === 'project';
  const is_commits = ['project', 'commits', 'branch'].includes(name);
  const is_commit = ['commit', 'latest_commit'].includes(name);
  // the Trends page, by its names old and new
  const is_history = ['trends', 'trends_branch', 'history', 'history_branch', 'dashboard', 'dashboard_branch'].includes(name);
  const is_access = name === 'access';
  // a project's runs across commits (src/runs/)
  const is_runs = name === 'runs';
  // the project's Admin pages besides Access: `section` says which (gate, storage, secrets, audit)
  const is_project_admin = name === 'project_admin';
  const section = is_project_admin ? params.section ?? null : null;
  // the Inputs page, the collections, a collection's page and the sets of annotations
  const is_inputs = ['inputs', 'collection', 'collections', 'annotations'].includes(name);
  const is_collection = name === 'collection' || name === 'collections';
  const is_annotations = name === 'annotations';
  return { is_home, is_committer, is_commits, is_commit, is_history, is_access, is_runs, is_project_admin, section, is_inputs, is_collection, is_annotations, is_list: is_commits || is_committer };
};

/** @type {(value: string | null | undefined) => string | null | undefined} */
const decode = value => {
  if (value === undefined || value === null) return value;
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
};

// qs turns long lists into objects unless we raise its limit, and reads ?a=1 as a string
/** @type {(search: string) => Record<string, any>} */
export const parse_query = search => qs.parse(search.replace(/^\?/, ''), { arrayLimit: 10000 });
/** @type {(value: any) => any[] | undefined} */
const as_list = value => {
  if (value === undefined || value === null) return undefined;
  if (value === '') return [];
  return typeof value === 'object' && !Array.isArray(value) ? Object.values(value) : [].concat(value);
};

// For paths: project ids and branches have slashes, but also e.g. '#'
/** @param {string | number} value */
export const path_segment = value => String(value).split('/').map(encodeURIComponent).join('/');

// A project's page. Projects named like a page of the app (e.g. "projects", "settings") don't get /<project>:
// the app's page wins (routing/route_paths.js), their commits list is their page.
const app_routes = Object.values(app_paths).map(path => ({ path, exact: true }));
/** @param {string} project */
export const project_url = project => matchRoutes(app_routes, `/${project}`)
  ? `/${path_segment(project)}/commits`
  : `/${path_segment(project)}`;

// Users can select several references, and compare the new commit with one of them at a time.
// The one shown is in ?reference=&batch_ref=&filter_ref=&ref_project= as before, so that existing links and code
// keep working. The others are in ?compare=: commit ids, or {commit, batch, filter, project, label, color, together}
// when not the defaults.
// ?ref_index= is where the shown one is in the list: switching references keeps their order.
// A "side" of the comparison: { project, commit_id, batch, filter, label, color }, project defaults to the page's,
// label is what users call it ('' by default: "new", or "ref", see reference_names). Milestones keep their own name.
// color is its color's number, see side_colors (undefined by default).
// Users see several references together: the one shown (the primary: the reference's bar, the metrics and most viewers
// compare with it) and the others, next to each other in the image viewer. Or one at a time: ?together=0 (1: together,
// without it what users last chose, see together_mode in src/comparison/useComparison.js).
// Together, users untick those they don't want to see: `together`, true by default, is the reference's own
// (?compare[0][together]=0), it follows it when references move. The primary is always shown.
// Together, one of them is the base, for the images and the metrics alike: the primary, whichever it is, or the new
// results with ?base=new (see `base` below).
/** @type {(value: any) => number | undefined} */
const color_from_query = value => {
  if (value === undefined || value === null || value === '') return undefined;
  const color = Number(value);
  return Number.isInteger(color) && color >= 0 && color < side_color_count ? color : undefined;
};

// ?batch=a&batch=b is a list: where there can be only one, the first. Anything else (?batch[x]=a) is nothing
/** @type {(value: any) => string | undefined} */
const one = value => typeof value === 'string' ? value : Array.isArray(value) ? value.find(item => typeof item === 'string') : undefined;

/** @type {(item: any, project: string | null) => Side} */
const side_from_query = (item, project) => {
  const value = typeof item === 'object' && item !== null ? item : { commit: item };
  return {
    project: one(value.project) || project,
    commit_id: one(value.commit) ?? null,
    batch: one(value.batch) || 'default',
    filter: one(value.filter) ?? '',
    label: one(value.label) ?? '',
    color: color_from_query(value.color),
    together: value.together !== '0' && value.together !== 'false',
  };
};

/** @type {(side: Partial<Side>, project: string | null | undefined) => string | Record<string, string | number | undefined> | undefined} */
const side_to_query = (side, project) => {
  const value = {
    commit: side.commit_id ?? undefined,
    batch: side.batch && side.batch !== 'default' ? side.batch : undefined,
    filter: side.filter || undefined,
    project: side.project && side.project !== project ? side.project : undefined,
    label: side.label || undefined,
    color: side.color ?? undefined,
    together: side.together === false ? '0' : undefined,
  };
  const fields = Object.entries(value).filter(([, v]) => v !== undefined);
  return fields.length === 1 && fields[0][0] === 'commit' ? value.commit : Object.fromEntries(fields);
};

// Plain commit ids are repeated: ?compare=a&compare=b, else qs's indices: ?compare[0][commit]=a&compare[0][batch]=b
/** @type {(sides: Array<Partial<Side>>, project: string | null | undefined) => string[] | Record<string, any> | undefined} */
export const other_refs_to_query = (sides, project) => {
  const items = sides.map(side => side_to_query(side, project));
  if (items.length === 0) return undefined;
  return items.every(item => typeof item === 'string') ? items : Object.fromEntries(items.map((item, index) => [index, item]));
};

// The same, now: the URL changes at once, the page shows it a moment later. People add two references, or press r twice, faster
// than that: the second change starts from the first one's, else it would undo it.
// `rendered`: the selection the page shows (resolved_selection)
/**
 * @typedef {Pick<Selection, "query" | "project" | "new_commit_id"> & { references: Array<Pick<Side, "project" | "commit_id" | "batch" | "filter">> }} Rendered
 * @type {<S extends Rendered>(rendered: S) => S | Selection}
 */
export const latest_selection = rendered => {
  const { pathname, search } = window.location;
  const matched = matchRoutes(page_routes, pathname);
  if (!rendered.query || !matched) return rendered;
  const current = selection_from_url(matched.match, search);
  if (current.project !== rendered.project) return rendered;
  if (stringify_query(current.query) === stringify_query(rendered.query) && (!current.new_commit_id || current.new_commit_id === rendered.new_commit_id)) return rendered;
  // the default reference: its id isn't in the URL, the page found it. Not another project's, or another batch's
  /** @param {Side} side */
  const id_of = side => rendered.references.find(other => same_side({ ...other, commit_id: null }, side))?.commit_id ?? null;
  return {
    ...current,
    new_commit_id: current.new_commit_id || rendered.new_commit_id,
    references: current.references.map(side => side.commit_id === null ? { ...side, commit_id: id_of(side) } : side),
  };
};

// Where the reference the page shows at `index` is in the latest selection, -1 if it's gone: people act on what they see
/** @type {(latest: Pick<Rendered, "references">, rendered: Pick<Rendered, "references">, index: number) => number} */
export const latest_index = (latest, rendered, index) => {
  if (latest === rendered) return index;
  /** @type {(other: Rendered["references"][number]) => (side: Rendered["references"][number]) => boolean} */
  const is = other => side => side.project === other.project && (side.batch || 'default') === (other.batch || 'default') && (side.filter ?? '') === (other.filter ?? '')
    // the page writes full ids back
    && (side.commit_id === other.commit_id || (!!side.commit_id && !!other.commit_id && (side.commit_id.startsWith(other.commit_id) || other.commit_id.startsWith(side.commit_id))));
  const same = is(rendered.references[index]);
  // copies: the first, the second...
  const nth = rendered.references.slice(0, index).filter(same).length;
  const found = latest.references.map((side, i) => same(side) ? i : null).filter(i => i !== null)[nth];
  // its batch or filter just changed
  return found ?? (latest.references.length === rendered.references.length ? index : -1);
};

// ?search=a&search=b is a list: we search for both
/** @type {(value: any) => string} */
const text_param = value => (value == null ? "" : typeof value === 'string' ? value : [].concat(value).filter(v => typeof v === 'string').join(' '));

// Pure, so it's easy to test: (route match, location.search) => selection
/** @type {(match: Match, search: string) => Selection} */
export const selection_from_url = (match, search) => {
  const { path, params } = match;
  // not the run people are on (src/routing/currentRun.js): it changes at each step, and the selection renders the page
  // nor the layers shown over the images (src/viewers/images/layerChoices.js): each viewer reads them
  const query = parse_query(search);
  delete query[url_keys.current_run];
  delete query.layers;
  const route = route_info(path, params);
  const project = decode(params.project_id) ?? one(query.project) ?? null;

  // '' is a special value: nothing should be selected
  let new_commit_id;
  if (route.is_commit)
    new_commit_id = query.new_commit_id === '' ? '' : (decode(params.name) ?? null);
  else
    new_commit_id = one(query.commit) ?? null;

  // older ids (?selected_views=bit-accuracy) read as the views' ids now. undefined: the default views
  const selected_views = normalize_views(as_list(query.selected_views));

  const ref_side = {
    project: one(query.ref_project) || project,
    commit_id: one(query.reference) ?? one(query.commit_ref_folder) ?? null,
    batch: one(query.batch_ref) || "default",
    filter: text_param(query.filter_ref),
    label: one(query.label_ref) ?? "",
    color: color_from_query(query.color_ref),
    // the reference shown is always shown
    together: true,
  };
  const other_refs = (as_list(query.compare) ?? []).filter(item => item !== '').map(item => side_from_query(item, project));
  const ref_index = Math.min(Math.max(0, Math.trunc(Number(query.ref_index)) || 0), other_refs.length);
  // All the references, in the order users picked them. The one at ref_index is compared with the new commit.
  const references = [...other_refs.slice(0, ref_index), ref_side, ...other_refs.slice(ref_index)];
  return {
    project,
    route,
    // everything else in the URL's query string, e.g. options of plots
    query,
    // the project page shows all the latest commits, or those from a branch or committer
    branch: ((route.is_commits || route.is_history) ? decode(params.name) : one(query.branch)) || null,
    committer: decode(params.committer) || one(query.committer) || null,

    // users can compare results from different projects
    new_project: one(query.new_project) || project,
    ref_project: one(query.ref_project) || project,

    new_commit_id,
    ref_commit_id: ref_side.commit_id,

    selected_batch_new: one(query.batch) || one(query.batch_new) || "default",
    selected_batch_ref: ref_side.batch,
    filter_batch_new: text_param(query.filter),
    filter_batch_ref: ref_side.filter,
    label_new: one(query.label) ?? "",
    color_new: color_from_query(query.color_new),
    label_ref: ref_side.label,
    color_ref: ref_side.color,

    // the reference compared is references[ref_index], the same as ref_commit_id, selected_batch_ref...
    references,
    ref_index,

    // filter the list of commits
    search: text_param(query.search),
    // lists of commits: only mine ("mine") or everyone's ("all"), null for the default (see useListScope in commitLists/commitsList.js)
    scope: ['mine', 'all'].includes(query.scope) ? query.scope : null,
    // lists of commits: someone else's work, by user name (links from their page, /~alice), instead of "mine"
    user: text_param(query.user).trim() || null,
    // lists of commits leave out the CI's batches: true, false, or null for the default (see useListScope in commitLists/commitsList.js)
    hide_ci: query.hide_ci === '1' || query.hide_ci === 'true' ? true : query.hide_ci === '0' || query.hide_ci === 'false' ? false : null,
    // the project page lists batches or commits, null for the default
    list_view: ['batches', 'commits'].includes(query.view) ? query.view : null,
    // 1: ascending, -1: descending, undefined: the default for what runs are sorted by (see selectors/sorting.js)
    sort_order: [1, -1].includes(Number(query.sort_order)) ? /** @type {1 | -1} */ (Number(query.sort_order)) : undefined,
    sort_by: one(query.sort_by) || undefined, // undefined: what needs a look first, see default_sort_by
    group_by: one(query.group_by) || undefined, // undefined: the default for what runs are sorted by (see selectors/groups.js)
    selected_views,
    selected_metrics: as_list(query.selected_metrics),
    date_range: date_range_from_query(query),
    // people picked them: the list of batches has no dates otherwise
    has_dates: !!(date_from_query(query.from) || date_from_query(query.to)),
    // several references together in the image viewer ('all'), or one at a time ('one'). null: what users last chose
    together_mode: query.together === '1' || query.together === 'true' ? 'all' : query.together === '0' || query.together === 'false' ? 'one' : null,
    // The base, with several references shown together: what the image viewers compare the other images with, and what
    // the metrics' changes are relative to. 'reference': the one compared (ref_index), or 'new' (?base=new).
    // Older links said ?anchor=reference, or nothing for the new results: they all read as the reference now.
    base: query.base === 'new' ? 'new' : 'reference',
    // how runs find their reference run, beyond the default: ?pair= ?prefer= ?pin= (src/matching/rules.js)
    reference_rules: rules_from_query(query),
  };
};

// The selection, read once for all the components that ask. What the URL didn't change keeps the same objects
// (references, views, dates...). Going to the next run only changes ?run=: it's the same selection.
/** @type {{ match: Match, search: string, selected: Selection } | null} */
let last_read = null;
/** @type {(match: Match, search: string) => Selection} */
export const shared_selection = (match, search) => {
  if (last_read?.match !== match || last_read.search !== search) {
    const selected = selection_from_url(match, search);
    const previous = last_read?.selected;
    // TanStack Query's sharing compares plain data only: dates are always new to it
    if (previous && selected.date_range.every((date, i) => +date === +previous.date_range[i])) selected.date_range = previous.date_range;
    last_read = { match, search, selected: replaceEqualDeep(previous, selected) };
  }
  return last_read.selected;
};

export function useSelected() {
  const { match, location } = useRouter();
  return shared_selection(match, location.search);
}

// Values we don't need in the URL: URLs stay short and readable, and links follow the defaults
/** @type {Record<string, any>} */
const selection_defaults = {
  selected_batch_new: 'default',
  selected_batch_ref: 'default',
  filter_batch_new: '',
  filter_batch_ref: '',
  search: '',
  ref_index: 0,
  label_new: '',
  label_ref: '',
  base: 'reference',
  ...rules_defaults,
};
/** @type {(value: any, default_value: any) => boolean} */
const same_value = (value, default_value) => Array.isArray(value) || Array.isArray(default_value)
  ? JSON.stringify([].concat(value)) === JSON.stringify([].concat(default_value))
  : String(value) === String(default_value);

// Where to go to apply changes to the selection.
// Pure as well, takes the current URL: (changes, {pathname, search}, defaults) => {pathname, search}
// Values equal to their default are removed from the URL. Callers give the defaults of their own options.
/** @type {(selected: SelectionChanges, url: { pathname: string, search: string }, defaults?: Record<string, any>) => { pathname: string, search: string }} */
export const url_for_selection = (selected, { pathname, search }, defaults = {}) => {
  defaults = { ...selection_defaults, ...defaults };
  const query = parse_query(search);
  const matched = matchRoutes(page_routes, pathname);
  const route = route_info(matched?.route.path ?? '', matched?.match.params);
  const project = decode(matched?.match.params.project_id);
  const project_path = `/${path_segment(/** @type {string} */ (project))}`;
  const on_commit_page = route.is_commit;
  // the project page lists commits, but selecting one opens it
  const on_list_page = route.is_history || (route.is_list && !route.is_home);

  // Branches and committers have their own pages
  if ('branch' in selected || 'committer' in selected) {
    const { branch, committer, ...rest } = selected;
    delete query.branch;
    delete query.committer;
    if (committer)
      pathname = `${project_path}/committer/${path_segment(committer)}`;
    else if (branch)
      pathname = `${project_path}/commits/${path_segment(branch)}`;
    else
      // not the project's page: it may open on its runs
      pathname = `${project_path}/commits`;
    selected = rest;
  }

  if ('new_commit_id' in selected) {
    const { new_commit_id } = selected;
    delete query.commit;
    delete query.new_commit_id;
    if (new_commit_id === '') {
      if (on_commit_page) {
        pathname = `${project_path}/commit`;
        query.new_commit_id = '';
      }
    } else if (new_commit_id) {
      // On lists of commits we stay there: e.g. hovering commits in plots selects them
      if (on_list_page && !on_commit_page)
        query.commit = new_commit_id;
      else
        pathname = `${project_path}/commit/${path_segment(new_commit_id)}`;
    }
    // the run people were on is the other commit's
    if (new_commit_id !== decode(matched?.match.params.name)) delete query[url_keys.current_run];
  }

  if ('other_refs' in selected) {
    const { other_refs, ...rest } = selected;
    const value = other_refs_to_query(other_refs ?? [], project);
    if (value === undefined) delete query.compare;
    else query.compare = value;
    selected = rest;
  }

  if ('together_mode' in selected) {
    const { together_mode, ...rest } = selected;
    if (together_mode === 'all') query.together = '1';
    else if (together_mode === 'one') query.together = '0';
    else delete query.together;
    selected = rest;
  }

  for (const [key, value] of Object.entries(selected)) {
    if (key === 'new_commit_id') continue;
    const url_key = url_keys[key] ?? key;
    if (key === 'selected_batch_new') delete query.batch_new; // legacy name
    if (key === 'base') delete query.anchor; // legacy name
    if (value === undefined || value === null || (key in defaults && same_value(value, defaults[key])))
      delete query[url_key];
    else if (Array.isArray(value))
      query[url_key] = value.length === 0 ? '' : value;
    else if (value instanceof Date)
      query[url_key] = to_day(value);
    else
      query[url_key] = value;
  }
  // the page's project is implicit
  if (query.new_project === project) delete query.new_project;
  if (query.ref_project === project) delete query.ref_project;
  // without other references, the reference shown is the only one
  if (!query.compare) delete query.ref_index;
  return { pathname, search: stringify_query(query) };
};

// Changes the selection, by navigating to a new URL.
// By default it adds a browser history entry, use {replace: true} for changes users don't want to "go back" to.
// {defaults}: values that don't need to be in the URL, e.g. {show_all_files: false}
/** @type {(selected?: SelectionChanges, options?: { replace?: boolean, defaults?: Record<string, any> }) => void} */
export const updateSelected = (selected = {}, { replace = false, defaults } = {}) => {
  const url = url_for_selection(selected, window.location, defaults);
  if (url.pathname === window.location.pathname && `?${url.search}` === (window.location.search || '?'))
    return;
  recordComparison(selected, replace);
  (replace ? history.replace : history.push)(url);
};

// Usage analytics: users chose another reference commit (the comparison header, milestones, the history's chart,
// switching new and reference). Not the default references, nor the full ids the page writes back (replace).
/** @type {(selected: SelectionChanges, replace: boolean) => void} */
const recordComparison = (selected, replace) => {
  const chosen = selected.ref_commit_id;
  if (replace || typeof chosen !== 'string' || !chosen) return;
  const query = parse_query(window.location.search);
  if (chosen === query[url_keys.ref_commit_id]) return;
  const project = selected.ref_project ?? selected.new_project ?? project_of(window.location.pathname);
  track('commit_compare', {}, { project_id: project || undefined });
};

// The project of a project page's URL, or undefined (the app's own pages)
/** @param {string} pathname */
const project_of = pathname => {
  const matched = matchRoutes(project_routes, pathname);
  return matched && !matchRoutes(app_routes, pathname) ? decode(matched.match.params?.project_id) : undefined;
};

// qs reads ?compare[0]=a&compare[1][commit]=b as a list with objects: "repeat" would write it compare=a&compare[commit]=b,
// that reads back as other references. Those lists keep their indices.
/** @param {any} value */
const has_objects = value => Array.isArray(value) && value.some(item => typeof item === 'object' && item !== null);
/** @param {Record<string, any>} query */
export const stringify_query = query => readable_paths(qs.stringify(
  Object.fromEntries(Object.entries(query).map(([key, value]) => [key, has_objects(value) ? { ...value } : value])),
  { arrayFormat: 'repeat' },
));
// The opened input's path stays readable (src/inputs/address.js): "/", ":" and "," mean nothing in a query string
/** @type {(search: string) => string} */
const readable_paths = search => search.replace(/(^|&)(input|in|region)=([^&]*)/g, pair => pair.replace(/%2F/g, '/').replace(/%3A/g, ':').replace(/%2C/g, ','));
