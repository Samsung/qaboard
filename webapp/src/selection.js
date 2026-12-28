// What the user is looking at: the project, the commits compared, batches, filters, views...
//
// The URL is the only source of truth: we derive the selection from it, and we "select" by navigating.
// Links can be shared, reloads keep the state, and the browser's back/forward buttons just work.
import { useMemo } from "react";
import qs from "qs";
import { DateTime } from "luxon";
import { LOCALE } from "./utils/dates";

import { history, useRouter, matchRoutes } from "./router";
import { route_paths, app_paths, project_routes } from "./route_paths";
import { side_color_count } from "./sideColors";
import { track } from "./analytics";
import { rules_from_query, rules_defaults } from "./matching/rules";
import { normalize_views } from "./views";
import { parse_ref } from "./publicIds";


// Names in the URL's query string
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
  // the run people are on, by its public id: src/currentRun.js reads and writes it
  current_run: "run",
  // the references that are not shown, see `references` below
  other_refs: "compare",
};

const route_names = Object.fromEntries(Object.entries(route_paths).map(([name, path]) => [path, name]));
const page_routes = project_routes;

// What kind of page a route pattern is. `params`: what the pattern matched, for the pages that have sections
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
  // the Inputs page, the collections and a collection's page
  const is_inputs = ['inputs', 'collection', 'collections'].includes(name);
  const is_collection = name === 'collection' || name === 'collections';
  return { is_home, is_committer, is_commits, is_commit, is_history, is_access, is_runs, is_project_admin, section, is_inputs, is_collection, is_list: is_commits || is_committer };
};

const decode = value => {
  if (value === undefined || value === null) return value;
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
};

// qs turns long lists into objects unless we raise its limit, and reads ?a=1 as a string
export const parse_query = search => qs.parse(search.replace(/^\?/, ''), { arrayLimit: 10000 });
const as_list = value => {
  if (value === undefined || value === null) return undefined;
  if (value === '') return [];
  return typeof value === 'object' && !Array.isArray(value) ? Object.values(value) : [].concat(value);
};

// For paths: project ids and branches have slashes, but also e.g. '#'
export const path_segment = value => String(value).split('/').map(encodeURIComponent).join('/');


// A project's page. Projects named like a page of the app (e.g. "projects", "settings") don't get /<project>:
// the app's page wins (route_paths.js), their commits list is their page.
const app_routes = Object.values(app_paths).map(path => ({ path, exact: true }));
export const project_url = project => matchRoutes(app_routes, `/${project}`)
  ? `/${path_segment(project)}/commits`
  : `/${path_segment(project)}`;

const day = /^\d{4}-\d{2}-\d{2}$/;

// 30d, 6w, 3m, 1y: days, weeks, months or years ago, for links that people open much later: a README's, a dashboard's
const ago = /^(\d{1,4})([dwmy])$/;
const ago_units = { d: 'days', w: 'weeks', m: 'months', y: 'years' };
const date_from_query = value => {
  if (day.test(value ?? '')) return DateTime.fromISO(value);
  const [, count, unit] = String(value ?? '').match(ago) ?? [];
  return count ? DateTime.now().minus({ [ago_units[unit]]: Number(count) }) : null;
};

// The commits we show are in this date range: ?from=YYYY-MM-DD&to=YYYY-MM-DD, or ?from=6w. By default the last 3 days
export const date_range_from_query = query => {
  const from = date_from_query(query.from) ?? DateTime.now().minus({ days: 3 });
  const to = date_from_query(query.to) ?? DateTime.now();
  return [from.startOf('day').toJSDate(), to.endOf('day').toJSDate()];
};

const to_day = date => DateTime.fromJSDate(date).toISODate();

// The date pickers' dates: in English like the rest of the UI, with the month's name so that 5 Dec and May 12 can't be
// mixed up ("Dec 5, 2026"). Other locales for the tests of what people type: "5 déc. 2026", "2026年12月5日".
const date_format = { day: 'numeric', month: 'short', year: 'numeric' };
export const format_local_date = (date, locale = LOCALE) => date == null ? '' : date.toLocaleDateString(locale, date_format);

// The month (1-12) whose name, short or long, in English or in the browser's language, is in `text`, e.g. "Dec",
// "déc." or "December"
const month_named = (text, locale) => {
  const lower = text.toLocaleLowerCase(locale);
  let found = null;
  for (const [names, month] of [LOCALE, locale].flatMap(l => [[l, 'short'], [l, 'long']])) {
    // as written in a date: some languages decline months ("5 июня")
    const format = new Intl.DateTimeFormat(names, { ...date_format, month });
    for (let index = 0; index < 12; index++) {
      const name = (format.formatToParts(new Date(2026, index, 15)).find(part => part.type === 'month')?.value ?? '')
        .toLocaleLowerCase(names).replace(/\.$/, '');
      // the longest name that matches: "juin" over "jui"
      if (name && lower.includes(name) && (!found || name.length > found.name.length)) found = { name, month: index + 1 };
    }
  }
  return found?.month ?? null;
};

// What users type in the date pickers, as format_local_date or toLocaleDateString() write it (Dec 5, 2026, 9/17/2026,
// 17/09/2026, 17.9.2026...), or YYYY-MM-DD: local midnight. `new Date(str)` only reads the US order, and reads
// 06/09/2026 as June 9 everywhere. null when it's not a date.
export const parse_local_date = (str, locale) => {
  const text = (str ?? '').trim();
  if (day.test(text)) {
    const date = DateTime.fromISO(text);
    return date.isValid ? date.toJSDate() : null;
  }
  const numbers = text.match(/\d+/g);
  try {
    // a month's name, a day and a year
    if (numbers?.length === 2) {
      const month = month_named(text, locale);
      if (!month) return null;
      const [first, second] = numbers;
      const [year, day_of_month] = first.length > 2 ? [first, second] : [second, first];
      const date = DateTime.fromObject({ year: Number(year), month, day: Number(day_of_month) });
      return date.isValid ? date.toJSDate() : null;
    }
    if (!numbers || numbers.length !== 3) return null;
    const order = new Intl.DateTimeFormat(locale).formatToParts(new Date(2026, 10, 24))
      .map(part => part.type).filter(type => type === 'day' || type === 'month' || type === 'year');
    if (order.length !== 3) return null;
    const parts = Object.fromEntries(order.map((type, index) => [type, Number(numbers[index])]));
    const date = DateTime.fromObject(parts);
    return date.isValid ? date.toJSDate() : null;
  } catch {
    return null;
  }
};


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
// without it what users last chose, see together_mode in src/hooks.js).
// Together, users untick those they don't want to see: `together`, true by default, is the reference's own
// (?compare[0][together]=0), it follows it when references move. The primary is always shown.
// Together, one of them is the base, for the images and the metrics alike: the primary, whichever it is, or the new
// results with ?base=new (see `base` below).
const color_from_query = value => {
  if (value === undefined || value === null || value === '') return undefined;
  const color = Number(value);
  return Number.isInteger(color) && color >= 0 && color < side_color_count ? color : undefined;
};

const side_from_query = (item, project) => {
  const value = typeof item === 'object' && item !== null ? item : { commit: item };
  return {
    project: value.project || project,
    commit_id: value.commit ?? null,
    batch: value.batch || 'default',
    filter: value.filter ?? '',
    label: value.label ?? '',
    color: color_from_query(value.color),
    together: value.together !== '0' && value.together !== 'false',
  };
};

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
export const other_refs_to_query = (sides, project) => {
  const items = sides.map(side => side_to_query(side, project));
  if (items.length === 0) return undefined;
  return items.every(item => typeof item === 'string') ? items : Object.fromEntries(items.map((item, index) => [index, item]));
};

// The same results: we don't add them twice (users can duplicate a reference to change its batch or filter)
export const same_side = (a, b) => !!a && !!b
  && (a.commit_id ?? null) === (b.commit_id ?? null)
  && a.project === b.project
  && (a.batch || 'default') === (b.batch || 'default')
  && (a.filter ?? '') === (b.filter ?? '');

const new_side = selected => ({
  project: selected.new_project,
  commit_id: selected.new_commit_id,
  batch: selected.selected_batch_new,
  filter: selected.filter_batch_new,
  label: selected.label_new,
  color: selected.color_new,
});

// Only what goes in the URL: references from useComparison() have more
// References from useComparison() have their color, from side_color (src/sideColors.js), with its number
const color_number = color => typeof color === 'object' ? color?.slot : color;
// ...and say in `ticked` if users ticked them: their `together` is if they are shown together, e.g. not one at a time
const is_ticked = side => (side.ticked ?? side.together) !== false;
const as_side = ({ project, commit_id, batch, filter, label, color, ...side }) => ({ project, commit_id, batch, filter, label, color: color_number(color), together: is_ticked(side) });

// What we call the references: what users called them, else "ref", "ref 2", "ref 3"...
// The name is given when a reference is added and kept in the URL: moving or removing references doesn't rename the others.
// Without one (the first reference, links from before), the first is "ref", the others the next free "ref N".
export const ref_name = number => number === 1 ? 'ref' : `ref ${number}`;
// names we give, they stay with their place when the new and reference results are swapped
export const is_default_name = label => !label || /^ref( \d+)?$/.test(label);

export const reference_names = references => {
  const used = new Set(references.map(r => r.label).filter(Boolean));
  let next = 2;
  const free = () => {
    while (used.has(ref_name(next))) next += 1;
    used.add(ref_name(next));
    return ref_name(next);
  };
  let first = !used.has('ref');
  return references.map(r => {
    if (r.label) return r.label;
    if (first) {
      first = false;
      used.add('ref');
      return 'ref';
    }
    return free();
  });
};

// The references with the names we gave them written down, so that they keep them wherever they go.
// The one called "ref" doesn't need it: it's the first without a name.
const with_names = references => {
  const names = reference_names(references);
  return references.map((r, i) => ({ ...r, label: r.label || (names[i] === 'ref' ? '' : names[i]) }));
};

// The colors of what we compare: each keeps its own wherever it goes, so that users can tell which is which, e.g.
// when they drag a reference elsewhere, or swap it with the top results (the top results are then in its color).
// Changing the commit of a bar keeps its color. Those without one (by default, those we add, links from before) take the
// first free color, in order: the new results blue, the first reference purple... A color freed when a reference is
// removed is the next one we use. Past 5, they are gray (undefined).
// `color_new` is the new results' color, `references` sides with theirs. Returns their colors' numbers, for side_color
// (src/sideColors.js): [new, ...references].
export const side_colors = (color_new, references) => {
  const used = new Set();
  const colors = [color_new, ...references.map(r => r.color)].map(color => {
    color = color_number(color);
    if (color === undefined || used.has(color)) return undefined;
    used.add(color);
    return color;
  });
  let next = 0;
  return colors.map(color => {
    if (color !== undefined) return color;
    while (used.has(next)) next += 1;
    if (next >= side_color_count) return undefined;
    used.add(next);
    return next;
  });
};
// ...of the references only
export const reference_colors = (references, color_new) => side_colors(color_new, references).slice(1);

// The references with their colors written down, so that they keep them wherever they go
const with_colors = (references, color_new) => {
  const colors = reference_colors(references, color_new);
  return references.map((r, i) => ({ ...r, color: colors[i] }));
};

// The colors only where they're needed to get them back, so that URLs stay short: new is blue anyway, the first
// reference purple... Returns the color of the new results, and the references.
const needed_colors = (color_new, references) => {
  const colors = side_colors(color_new, references);
  let sides = [{ color: colors[0] }, ...references.map((r, i) => ({ ...r, color: colors[i + 1] }))];
  for (let i = 0; i < sides.length; i++) {
    const without = sides.map((r, j) => j === i ? { ...r, color: undefined } : r);
    if (side_colors(without[0].color, without.slice(1)).every((color, j) => color === colors[j])) sides = without;
  }
  return { color_new: sides[0].color, references: sides.slice(1) };
};

// The name of a reference we add: the next "ref N" (never "ref": it's the one users start with)
const next_ref_name = (references, names = reference_names(references)) => {
  let number = 2;
  while (names.includes(ref_name(number))) number += 1;
  return ref_name(number);
};

// The name of a copy: "ref 3" for one of our names, else "ISP v2 copy", "ISP v2 copy 2"...
const copy_name = (references, index) => {
  const names = reference_names(references);
  const name = names[index];
  if (is_default_name(name)) return next_ref_name(references, names);
  const base = `${name} copy`;
  let copy = base, number = 2;
  while (names.includes(copy)) copy = `${base} ${number++}`;
  return copy;
};

// Swapping the new results with a reference: names users gave follow their results, "new" and "ref N" stay in place.
// Returns the labels of the new results and of the reference's place.
const swapped_labels = (label_new, references, index) => {
  const label_ref = references[index].label ?? '';
  const new_label = is_default_name(label_ref) ? '' : label_ref;
  if (label_new) return { label_new: new_label, label_ref: label_new };
  if (is_default_name(label_ref)) return { label_new: new_label, label_ref };
  return { label_new: new_label, label_ref: next_ref_name(references.filter((_, i) => i !== index)) };
};

// The selection changes to show `references` (a list of sides), with the one at `index` compared with the new commit.
// Those without a color get one: give them theirs with with_colors before moving or removing references.
// `color_new`: the color of the new results, from the selection
export const references_changes = (references, index, color_new) => {
  const needed = needed_colors(color_new, references);
  references = needed.references;
  const shown = references[index];
  return {
    color_new: needed.color_new,
    ref_project: shown.project,
    ref_commit_id: shown.commit_id ?? undefined,
    selected_batch_ref: shown.batch || 'default',
    filter_batch_ref: shown.filter ?? '',
    label_ref: shown.label ?? '',
    color_ref: shown.color,
    other_refs: references.filter((_, i) => i !== index).map(as_side),
    ref_index: index,
  };
};

// What to change in the selection to... (pure: they take the selection, and return the changes for updateSelected)
// ...compare the new commit with another of the references. As many stay shown together: the one it replaces takes its
// tick (shown if it was), so that cycling through the references (r) doesn't end up showing, and loading, them all.
// `keep_shown`: the one it replaces stays as it was shown, e.g. when users pick a hidden reference as the baseline
export const show_reference = (selected, index, { keep_shown = false } = {}) => {
  const { references, ref_index, color_new } = selected;
  if (!references[index]) return {};
  const swapped = references.map((r, i) => i === ref_index ? { ...as_side(r), together: keep_shown || is_ticked(references[index]) } : r);
  return references_changes(swapped, index, color_new);
};

// ...show a reference together with the primary, or not anymore. The primary is always shown while it's the base.
// When the new results are the base, unticking the primary hides it: the next reference shown (else the one before)
// becomes the one compared. The last reference shown stays: there's always one.
export const toggle_together = (selected, index) => {
  const { references, ref_index, color_new } = selected;
  if (!references[index]) return {};
  if (index === ref_index) {
    const next = handover_of(selected);
    if (next === null) return {};
    return references_changes(references.map((r, i) => i === ref_index ? { ...as_side(r), together: false } : r), next, color_new);
  }
  return references_changes(references.map((r, i) => i === index ? { ...as_side(r), together: !is_ticked(r) } : r), ref_index, color_new);
};

// The reference that becomes the one compared if the primary is hidden, or null when it can't be: it's the base, or
// no other reference is shown
export const handover_of = ({ references, ref_index, base }) => {
  if (base !== 'new') return null;
  const ticked = references.map((r, i) => i !== ref_index && is_ticked(r) ? i : null).filter(i => i !== null);
  return ticked.find(i => i > ref_index) ?? ticked.at(-1) ?? null;
};

// ...make the new results ('new') or a reference (its index) the base: what the image viewers compare the other images
// with, and what the metrics' changes are relative to. A reference that is the base is the one compared; `r` moves
// both. The base is always shown (the reference compared is, see toggle_together): picking a hidden reference shows
// it, and what was the base stays shown. The UI calls it the baseline.
export const set_base = (selected, index) => index === 'new'
  ? { base: 'new' }
  : { ...show_reference(selected, index, { keep_shown: true }), base: 'reference' };

// The selection the functions above need, with what the page knows: the references with the commits' ids found
// (e.g. the default reference's), and the new commit's (useComparison())
export const resolved_selection = ({ selected, references, new_commit }) => ({
  ...selected,
  references,
  new_commit_id: selected.new_commit_id || new_commit?.id || null,
});

// The same, now: the URL changes at once, the page shows it a moment later. People add two references, or press r twice, faster
// than that: the second change starts from the first one's, else it would undo it.
// `rendered`: the selection the page shows (resolved_selection)
export const latest_selection = rendered => {
  const { pathname, search } = window.location;
  const matched = matchRoutes(page_routes, pathname);
  if (!rendered.query || !matched) return rendered;
  const current = selection_from_url(matched.match, search);
  if (current.project !== rendered.project) return rendered;
  if (stringify_query(current.query) === stringify_query(rendered.query) && (!current.new_commit_id || current.new_commit_id === rendered.new_commit_id)) return rendered;
  // the default reference: its id isn't in the URL, the page found it. Not another project's, or another batch's
  const id_of = side => rendered.references.find(other => same_side({ ...other, commit_id: null }, side))?.commit_id ?? null;
  return {
    ...current,
    new_commit_id: current.new_commit_id || rendered.new_commit_id,
    references: current.references.map(side => side.commit_id === null ? { ...side, commit_id: id_of(side) } : side),
  };
};

// Where the reference the page shows at `index` is in the latest selection, -1 if it's gone: people act on what they see
export const latest_index = (latest, rendered, index) => {
  if (latest === rendered) return index;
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

// ...show the references together ('all'), or one at a time ('one'): the link says it, whatever its readers last chose.
// Together with every other reference unticked would show nothing more: they are ticked again.
export const set_together_mode = (selected, mode) => {
  const { references, ref_index, color_new } = selected;
  const none_ticked = references.length > 1 && !references.some((r, i) => i !== ref_index && is_ticked(r));
  return {
    ...(mode === 'all' && none_ticked ? references_changes(references.map(r => ({ ...as_side(r), together: true })), ref_index, color_new) : {}),
    together_mode: mode,
  };
};

// ...add a reference, and show it. If we have it already, we show it. It's named "ref 2", "ref 3"... unless given a label,
// and gets the first free color. It's ticked, like the others by default: shown with them when they are together.
// `copy`: added even if it's a reference already
// `keep`: it's shown next to the others, and the one compared (the baseline) stays: when the page shows them together.
// Without a reference (users removed it), it takes its place.
export const add_reference = (selected, side, { copy = false, keep = false } = {}) => {
  const { color_new, ref_index } = selected;
  if (selected.references.length === 1 && selected.references[0].commit_id === '')
    return update_reference(selected, 0, { project: selected.project, batch: 'default', filter: '', ...side });
  const references = with_colors(selected.references, color_new);
  const side_ = { project: selected.project, batch: 'default', filter: '', ...side, color: undefined };
  const existing = references.findIndex(r => same_side(r, side_));
  if (existing >= 0 && !copy) return keep
    ? references_changes(references.map((r, i) => i === existing && i !== ref_index ? { ...as_side(r), together: true } : r), ref_index, color_new)
    : references_changes(references, existing, color_new);
  if (!side_.label) side_.label = next_ref_name(references);
  return references_changes([...references, side_], keep ? ref_index : references.length, color_new);
};

// ...remove a reference. Removing the one shown shows the next one. The last one can't be removed.
// The others keep their names: we write those we gave, e.g. the first "ref" when it's not first anymore.
// They keep their colors too: the one freed goes to the first gray reference, else to the next one added.
export const remove_reference = (selected, index) => {
  const { references, ref_index, color_new } = selected;
  if (references.length <= 1) return {};
  const remaining = with_colors(with_names(references), color_new).filter((_, i) => i !== index);
  const shown = index === ref_index ? Math.min(index, remaining.length - 1) : ref_index - (index < ref_index ? 1 : 0);
  return references_changes(remaining, shown, color_new);
};

// ...swap a reference with the top results: it goes in the top bar, and the top results take its place in the
// references, shown in the bottom bar. Both bars change, nothing else: the same comparison, reversed.
// Colors follow their results: the top bar takes the reference's color, and the reference's place the top's.
// `keep`: the reference compared (the baseline) stays the one compared, when it's not the one swapped
export const swap_with_top = (selected, index, { keep = false } = {}) => {
  const { references, ref_index } = selected;
  const side = references[index];
  if (!side?.commit_id || !selected.new_commit_id) return {};
  const [color_new, ...colors] = side_colors(selected.color_new, references);
  const named = with_names(references).map((r, i) => ({ ...r, color: colors[i] }));
  const labels = swapped_labels(selected.label_new, named, index);
  const swapped = named.map((r, i) => i === index ? { ...new_side(selected), label: labels.label_ref, color: color_new, together: is_ticked(r) } : r);
  return {
    ...references_changes(swapped, keep ? ref_index : index, colors[index]),
    new_project: side.project,
    new_commit_id: side.commit_id,
    selected_batch_new: side.batch || 'default',
    filter_batch_new: side.filter ?? '',
    label_new: labels.label_new,
  };
};

// ...move a reference elsewhere in the list, e.g. by dragging it. The one shown stays shown, they all keep their names
// and colors.
export const move_reference = (selected, from, to) => {
  const { references, ref_index, color_new } = selected;
  if (to < 0 || to >= references.length || from === to) return {};
  const named = with_colors(with_names(references), color_new);
  const moved = named.filter((_, i) => i !== from);
  moved.splice(to, 0, named[from]);
  return references_changes(moved, moved.indexOf(named[ref_index]), color_new);
};

// ...add a copy of a reference next to it, and show it: to change its batch or filter, and compare both.
// A name people gave makes "<name> copy". The names we give aren't written in links (comparison/names.js)
// `keep`: like for add_reference
export const duplicate_reference = (selected, index, { keep = false } = {}) => {
  const { references, ref_index, color_new } = selected;
  const named = with_colors(with_names(references.map(as_side)), color_new);
  const copy = { ...named[index], label: copy_name(references, index), color: undefined, together: true };
  const shown = !keep ? index + 1 : ref_index > index ? ref_index + 1 : ref_index;
  return references_changes([...named.slice(0, index + 1), copy, ...named.slice(index + 1)], shown, color_new);
};

// ...change a reference's batch or filter (`changes`: {batch, filter}), wherever it is: it stays where it is
export const update_reference = (selected, index, changes) => {
  const { references, ref_index, color_new } = selected;
  const named = with_colors(with_names(references.map(as_side)), color_new);
  return references_changes(named.map((r, i) => i === index ? { ...r, ...changes } : r), ref_index, color_new);
};

// ...call a reference something else, '' for its default name
export const rename_reference = (selected, index, label) => {
  const { references, ref_index, color_new } = selected;
  return references_changes(references.map((r, i) => i === index ? { ...r, label } : r), ref_index, color_new);
};

// ...swap the new results and the reference shown
// Their colors follow them too.
export const switch_new_and_reference = selected => {
  const { references, ref_index } = selected;
  const labels = swapped_labels(selected.label_new, with_names(references), ref_index);
  const [color_new, ...colors] = side_colors(selected.color_new, references);
  const swapped = references.map((r, i) => i === ref_index
    ? { ...new_side(selected), label: labels.label_ref, color: color_new }
    : { ...r, color: colors[i] });
  return {
    ...references_changes(swapped, ref_index, colors[ref_index]),
    new_project: selected.ref_project,
    ref_project: selected.new_project,
    new_commit_id: selected.ref_commit_id,
    ref_commit_id: selected.new_commit_id,
    selected_batch_new: selected.selected_batch_ref,
    selected_batch_ref: selected.selected_batch_new,
    filter_batch_new: selected.filter_batch_ref,
    filter_batch_ref: selected.filter_batch_new,
    ...labels,
  };
};


// ?search=a&search=b is a list: we search for both
const text_param = value => (value == null ? "" : typeof value === 'string' ? value : [].concat(value).filter(v => typeof v === 'string').join(' '));

// Pure, so it's easy to test: (route match, location.search) => selection
export const selection_from_url = (match, search) => {
  const { path, params } = match;
  const query = parse_query(search);
  const route = route_info(path, params);
  const project = decode(params.project_id) ?? query.project ?? null;

  // '' is a special value: nothing should be selected
  let new_commit_id;
  if (route.is_commit)
    new_commit_id = query.new_commit_id === '' ? '' : (decode(params.name) ?? null);
  else
    new_commit_id = query.commit ?? null;

  // older ids (?selected_views=bit-accuracy) read as the views' ids now. undefined: the default views
  const selected_views = normalize_views(as_list(query.selected_views));

  const ref_side = {
    project: query.ref_project || project,
    commit_id: query.reference ?? query.commit_ref_folder ?? null,
    batch: query.batch_ref || "default",
    filter: text_param(query.filter_ref),
    label: query.label_ref ?? "",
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
    // everything in the URL's query string, e.g. options of plots
    query,
    // the project page shows all the latest commits, or those from a branch or committer
    branch: ((route.is_commits || route.is_history) ? decode(params.name) : query.branch) || null,
    committer: decode(params.committer) || query.committer || null,

    // users can compare results from different projects
    new_project: query.new_project || project,
    ref_project: query.ref_project || project,

    new_commit_id,
    ref_commit_id: ref_side.commit_id,

    selected_batch_new: query.batch || query.batch_new || "default",
    selected_batch_ref: ref_side.batch,
    filter_batch_new: text_param(query.filter),
    filter_batch_ref: ref_side.filter,
    label_new: query.label ?? "",
    color_new: color_from_query(query.color_new),
    label_ref: ref_side.label,
    color_ref: ref_side.color,

    // the reference compared is references[ref_index], the same as ref_commit_id, selected_batch_ref...
    references,
    ref_index,

    // filter the list of commits
    search: text_param(query.search),
    // lists of commits: only mine ("mine") or everyone's ("all"), null for the default (see useListScope in hooks.js)
    scope: ['mine', 'all'].includes(query.scope) ? query.scope : null,
    // lists of commits: someone else's work, by user name (links from their page, /~alice), instead of "mine"
    user: text_param(query.user).trim() || null,
    // lists of commits leave out the CI's batches: true, false, or null for the default (see useListScope in hooks.js)
    hide_ci: query.hide_ci === '1' || query.hide_ci === 'true' ? true : query.hide_ci === '0' || query.hide_ci === 'false' ? false : null,
    // the project page lists batches or commits, null for the default
    list_view: ['batches', 'commits'].includes(query.view) ? query.view : null,
    // 1: ascending, -1: descending, undefined: the default for what runs are sorted by (see selectors/sorting.js)
    sort_order: [1, -1].includes(Number(query.sort_order)) ? Number(query.sort_order) : undefined,
    sort_by: query.sort_by || undefined, // undefined: what needs a look first, see default_sort_by
    group_by: query.group_by || undefined, // undefined: the default for what runs are sorted by (see selectors/groups.js)
    selected_views,
    selected_metrics: as_list(query.selected_metrics),
    // null without one, or when it's no id. Steps from run to run are there first, then here: useCurrentRun (src/currentRun.js)
    current_run: parse_ref(query.run),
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


export function useSelected() {
  const { match, location } = useRouter();
  return useMemo(() => selection_from_url(match, location.search), [match, location.search]);
}


// Values we don't need in the URL: URLs stay short and readable, and links follow the defaults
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
const same_value = (value, default_value) => Array.isArray(value) || Array.isArray(default_value)
  ? JSON.stringify([].concat(value)) === JSON.stringify([].concat(default_value))
  : String(value) === String(default_value);

// Where to go to apply changes to the selection.
// Pure as well, takes the current URL: (changes, {pathname, search}, defaults) => {pathname, search}
// Values equal to their default are removed from the URL. Callers give the defaults of their own options.
export const url_for_selection = (selected, { pathname, search }, defaults = {}) => {
  defaults = { ...selection_defaults, ...defaults };
  const query = parse_query(search);
  const matched = matchRoutes(page_routes, pathname);
  const route = route_info(matched?.route.path ?? '', matched?.match.params);
  const project = decode(matched?.match.params.project_id);
  const project_path = `/${path_segment(project)}`;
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
export const updateSelected = (selected = {}, { replace = false, defaults } = {}) => {
  const url = url_for_selection(selected, window.location, defaults);
  if (url.pathname === window.location.pathname && `?${url.search}` === (window.location.search || '?'))
    return;
  recordComparison(selected, replace);
  (replace ? history.replace : history.push)(url);
};

// Usage analytics: users chose another reference commit (the comparison header, milestones, the history's chart,
// switching new and reference). Not the default references, nor the full ids the page writes back (replace).
const recordComparison = (selected, replace) => {
  const chosen = selected.ref_commit_id;
  if (replace || typeof chosen !== 'string' || !chosen) return;
  const query = parse_query(window.location.search);
  if (chosen === query[url_keys.ref_commit_id]) return;
  const project = selected.ref_project ?? selected.new_project ?? project_of(window.location.pathname);
  track('commit_compare', {}, { project_id: project || undefined });
};

// The project of a project page's URL, or undefined (the app's own pages)
const project_of = pathname => {
  const matched = matchRoutes(project_routes, pathname);
  return matched && !matchRoutes(app_routes, pathname) ? decode(matched.match.params?.project_id) : undefined;
};

// qs reads ?compare[0]=a&compare[1][commit]=b as a list with objects: "repeat" would write it compare=a&compare[commit]=b,
// that reads back as other references. Those lists keep their indices.
const has_objects = value => Array.isArray(value) && value.some(item => typeof item === 'object' && item !== null);
export const stringify_query = query => qs.stringify(
  Object.fromEntries(Object.entries(query).map(([key, value]) => [key, has_objects(value) ? { ...value } : value])),
  { arrayFormat: 'repeat' },
);
