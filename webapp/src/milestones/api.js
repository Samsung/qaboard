// Milestones: results (a commit's batch, maybe filtered) saved to compare with later.
// They are saved in the user's account: personal ones are listed only for them, shared ones for everyone on the project.
// Anyone who can see the project can open a milestone from its link: /<project>/milestone/<number>-<label>
// The API is backend/backend/api/milestones.py
import { queryOptions } from "@tanstack/react-query";
import { DateTime } from "luxon";

import { http } from "../api/http";
import { misses_targets, missed_text } from "../metrics/missed";
import { commitQuery } from "../api/queries";
import { path_segment, stringify_query, other_refs_to_query } from "../routing/selection";
import { show_reference, add_reference, is_default_name } from "../comparison/references";
import { pretty_label } from "../utils/batchName";
import { match_query } from "../utils/runFilters";
import { ref, REF_PATTERN, parse_ref } from '../publicIds';
import { toRelative } from '../utils/dates';


// What lookups need, computed once per answer: by id, by commit, and those with a short commit id (rare)
// favorite_groups: [{section: mine|shared, group}], the groups of milestones in the user's favorites
export const index_milestones = (list = [], favorite_groups = []) => {
  const by_id = {};
  const by_commit = {};
  for (const m of list) {
    by_id[m.id] = m;
    if (m.public_id) by_id[m.public_id] = m;
    (by_commit[m.commit] ??= []).push(m);
  }
  const short = list.filter(m => (m.commit?.length ?? 40) < 40);
  return { list, by_id, by_commit, short, favorite_groups };
};
export const no_milestones = index_milestones([]);

export const milestonesQuery = project => queryOptions({
  queryKey: ['milestones', project],
  queryFn: async ({ signal }) => {
    const { milestones, favorite_groups } = (await http.get('/api/v1/milestones', { params: { project }, signal })).data;
    return index_milestones(milestones, favorite_groups);
  },
  enabled: !!project,
  staleTime: 60 * 1000,
});

// `id`: from a link, its number in `project` (else its public id, or integer id from older links)
export const milestoneQuery = (project, id) => queryOptions({
  queryKey: ['milestone', project, String(id)],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/milestones/${id}`, { params: { project }, signal })).data,
  enabled: id !== undefined && id !== null,
  retry: false,
});
// How links and `#12` references name a milestone: its number in the project (backend/milestone_numbers.py), else
// its public id (saved by an older server), else its integer id
export const link_ref = m => m?.number ?? ref(m);
// its cached answer, for milestoneQuery
export const milestone_key = m => ['milestone', m.project, String(link_ref(m))];


// Where its results are
export const results_project = m => m.commit_project ?? m.project;

// e.g. "/acme/vision/milestone/12-best-denoiser": its number in the project. Links with its public id, or its global
// integer id from before numbers (older milestones' number is that id), keep working. Only the number matters:
// renaming keeps its links.
export const milestone_path = m => `/${path_segment(m.project)}/milestone/${link_ref(m)}${m.slug ? `-${m.slug}` : ''}`;
export const milestone_url = m => `${window.location.origin}${milestone_path(m)}`;
// "12-best-denoiser". Numbers are those of the page's project: another project's milestone by its public id
const milestone_ref = (m, project) => `${m.project === project ? link_ref(m) : ref(m)}${m.slug ? `-${m.slug}` : ''}`;
// A milestone compared with others: /<project>/milestone/12-best-denoiser?vs=14-release-1-0&vs=15-release-1-1
// `references`: a milestone or a list, the first is the reference shown, the others are stacked after it
export const comparison_path = (m, references) => `${milestone_path(m)}?${[references].flat().map(r => `vs=${encodeURIComponent(milestone_ref(r, m.project))}`).join('&')}`;
export const comparison_url = (m, references) => `${window.location.origin}${comparison_path(m, references)}`;
// "12-best-denoiser" => 12, "x7kq2m4rtb5vnc3p-best-denoiser" => "x7kq2m4rtb5vnc3p"
export const milestone_id_from_path = name => {
  const match = new RegExp(`^(${REF_PATTERN})(-|$)`).exec(name ?? '');
  return match ? parse_ref(match[1]) : null;
};
// "12-best-denoiser" => "best denoiser": what a link says about a milestone, e.g. once it's deleted
export const milestone_name_from_path = name => (new RegExp(`^(?:${REF_PATTERN})-(.+)$`).exec(name ?? '')?.[1] ?? '').replace(/-/g, ' ');

// Older milestones may have no label
export const milestone_name = m => m.label || [m.branch ?? m.commit?.slice(0, 8), m.batch !== 'default' ? pretty_label({ label: m.batch }) : null].filter(Boolean).join(' · ');

export const owner_name = m => m.owner?.full_name || m.owner?.user_name || null;

export const relative_date = (date, options) => date ? toRelative(DateTime.fromISO(date), options) : null;

const same_commit = (a, b) => !!a && !!b && (a === b || (a.length >= 7 && b.startsWith(a)) || (b.length >= 7 && a.startsWith(b)));

// The milestones of a commit, maybe only those of a batch (and filter), in the project whose results they are.
// The user's own milestones first.
export const milestones_of = (index, { project, commit, batch, filter }) => {
  if (!commit) return [];
  // milestones may have a short commit id
  // milestones with a short id, or all of them if we're given a short id: commit lists call this for each row
  const maybe_same = commit.length < 40 ? index.list : (index.short ?? index.list);
  const candidates = [...(index.by_commit[commit] ?? []), ...maybe_same.filter(m => m.commit !== commit && same_commit(m.commit, commit))];
  return candidates
    .filter(m => !project || results_project(m) === project)
    .filter(m => batch === undefined || (m.batch ?? 'default') === batch)
    .filter(m => filter === undefined || (m.filter ?? '') === (filter ?? ''))
    .sort((a, b) => Number(b.is_mine) - Number(a.is_mine));
};

// The commit page that shows a milestone's results, as the new commit, maybe compared with other milestones:
// `references`, a milestone or a list. The first is the reference shown, the others are stacked after it.
export const milestone_location = (m, references) => {
  const [reference, ...others] = [references ?? []].flat().filter(Boolean);
  return {
    pathname: `/${path_segment(m.project)}/commit/${path_segment(m.commit)}`,
    search: stringify_query({
      new_project: results_project(m) !== m.project ? results_project(m) : undefined,
      batch: m.batch && m.batch !== 'default' ? m.batch : undefined,
      filter: m.filter || undefined,
      ...(reference ? {
        reference: reference.commit,
        ref_project: results_project(reference) !== m.project ? results_project(reference) : undefined,
        batch_ref: reference.batch && reference.batch !== 'default' ? reference.batch : undefined,
        filter_ref: reference.filter || undefined,
      } : {}),
      compare: other_refs_to_query(others.map(milestone_side), m.project),
    }),
  };
};

// Starts loading a milestone's results: when it's picked, before the page re-renders for the new URL, or a moment
// after users hover it. The commit page asks for them with the same key (useCommit). Very big batches are only
// loaded once picked: hovering a list shouldn't download thousands of runs.
export const prefetch_milestone = (queryClient, m, { hover = false } = {}) => {
  if (!m?.commit || (hover && (m.runs?.count ?? 0) > 5000)) return;
  queryClient.prefetchQuery(commitQuery({ project: results_project(m), id: m.commit }));
};

// What the commit page compares, to say where milestones are: the new results, then each reference.
// `comparison`: useComparison(), null outside the commit pages' providers. [] when no commit page is shown.
// Each is {project, commit_id, batch, filter, role: "new", "compared" (the reference compared) or "reference", color (CSS), title, is_shown}
export const comparison_sides = comparison => {
  const { selected, compared, references } = comparison ?? {};
  if (!selected?.route?.is_commit || !compared) return [];
  const several = references.length > 1;
  return [
    {
      project: compared[0].project, commit_id: compared[0].commit?.id ?? selected.new_commit_id, batch: selected.selected_batch_new, filter: selected.filter_batch_new,
      role: 'new', color: compared[0].color?.css, title: 'The new results, in the first row',
    },
    ...references.map((r, i) => ({
      project: r.project, commit_id: r.commit_id ?? r.commit?.id, batch: r.batch, filter: r.filter,
      role: several && i === selected.ref_index ? 'compared' : 'reference', color: r.color?.css, is_shown: i === selected.ref_index, is_reference: true,
      title: i === selected.ref_index ? `The reference${several ? ' compared' : ''}, ${r.display_label ?? 'in its row'}`
        : `Another reference, ${r.display_label ?? ''}${r.together ? ', shown together' : ''}`,
    })),
  ];
};

// A milestone as a side of the comparison (src/routing/selection.js)
export const milestone_side = m => ({ project: results_project(m), commit_id: m.commit, batch: m.batch || 'default', filter: m.filter ?? '' });

// The same results as a reference? Its commit id may be short.
export const is_milestone_side = (m, side) => !!side && results_project(m) === side.project && same_commit(m.commit, side.commit_id)
  && (m.batch || 'default') === (side.batch || 'default') && (m.filter ?? '') === (side.filter ?? '');

// What to change in the selection (src/routing/selection.js) to show a milestone as the new or the reference results.
// `selected`: the selection, with its `references`. Without it, we only change the commit, batch, filter and project.
// - A milestone already among the references is shown: we don't add it twice.
// - The results it replaces may have a name users gave them: it said what those were, the milestone has its own name.
//   The names we give ("ref 2") stay, so that the other references keep theirs.
export const milestone_selection_changes = (m, side, selected) => {
  if (side === 'ref') {
    const index = (selected?.references ?? []).findIndex(r => is_milestone_side(m, r));
    if (index >= 0) return index === selected.ref_index ? {} : show_reference(selected, index);
  }
  const changes = side === 'ref'
    ? { ref_project: results_project(m), ref_commit_id: m.commit, selected_batch_ref: m.batch || 'default', filter_batch_ref: m.filter ?? '' }
    : { new_project: results_project(m), new_commit_id: m.commit, selected_batch_new: m.batch || 'default', filter_batch_new: m.filter ?? '' };
  const label = selected?.[`label_${side}`];
  return label && !is_default_name(label) ? { ...changes, [`label_${side}`]: '' } : changes;
};

// What to change in the selection to add a milestone to the references, and show it (shown if it's one already).
// `keep`: next to the one compared, that stays (add_reference)
export const stack_milestone_changes = (m, selected, options) => add_reference(selected, milestone_side(m), options);

// e.g. "tuning/denoiser" => ["tuning", "denoiser"]
export const group_parts = group => (group ?? '').split('/').map(part => part.trim()).filter(Boolean);
// " tuning / denoiser/" => "tuning/denoiser", like the server
export const normalize_group = group => group_parts(group).join('/');

// The groups of the milestones people see in their lists, by name: [{name, count}]
export const groups_of = list => {
  const counts = new Map();
  for (const m of list) if (m.group && (m.is_mine || m.shared)) counts.set(m.group, (counts.get(m.group) ?? 0) + 1);
  return [...counts].map(([name, count]) => ({ name, count })).sort((a, b) => a.name.localeCompare(b.name));
};


// -- Changes. They answer the milestone as the server saved it.
export const createMilestone = async fields => (await http.post('/api/v1/milestones', fields)).data;
export const updateMilestone = async (id, fields) => (await http.post(`/api/v1/milestones/${id}`, fields)).data;
export const deleteMilestone = async id => (await http.delete(`/api/v1/milestones/${id}`)).data;
export const setGroupFavorite = async (project, section, group, is_favorite) => (await http.post('/api/v1/milestones/groups/favorite', { project, section, group, is_favorite })).data;
export const setFavorite = async (id, is_favorite) => (await (is_favorite ? http.put(`/api/v1/milestones/${id}/favorite`) : http.delete(`/api/v1/milestones/${id}/favorite`))).data;
// {project: {key: milestone}}, as older versions saved them in browsers
export const importMilestones = async milestones => (await http.post('/api/v1/milestones/import', { milestones })).data;


// -- What a milestone's runs used, saved with it (backend/milestones.py, summarize_runs):
// {count, failed, missed, inputs, databases: [{name, runs}], batches: [{name, runs}], platforms: [{name, runs}]}
// "120 runs, 3 failed, 2 miss their targets"
export const runs_count_text = runs => !runs ? null
  : !runs.count ? 'no runs'
  : `${runs.count} run${runs.count > 1 ? 's' : ''}${runs.failed ? `, ${runs.failed} failed` : ''}${runs.missed ? `, ${missed_text(runs.missed)}` : ''}`;

// "/data/indoor/2024" => "indoor/2024": the end of a database's path says which dataset it is
export const dataset_label = database => {
  const parts = String(database).split(/[\\/]/).filter(Boolean);
  return parts.slice(-2).join('/') || String(database);
};

// "dataset:/data/indoor qa-batch:nightly...": the search boxes match those, e.g. `dataset:indoor` or `qa-batch:nightly`
// "/data/indoor/2024" => "dataset:/data/indoor/2024 dataset:indoor/2024 dataset:data dataset:indoor dataset:2024",
// so that `dataset:indoor` finds it
const dataset_search_text = name => [name, dataset_label(name), ...String(name).split(/[\\/]/).filter(Boolean)].map(n => `dataset:${n}`).join(' ');

const runs_search_text = m => [
  ...(m.runs?.databases ?? []).map(d => dataset_search_text(d.name)),
  ...(m.runs?.batches ?? []).map(b => `qa-batch:${b.name}`),
  ...(m.runs?.platforms ?? []).map(p => `platform:${p.name}`),
].join(' ');

const own_search_text = m => [
  m.label, m.group, m.notes, m.branch, m.batch, pretty_label({ label: m.batch || 'default' }), m.filter, m.commit, m.message,
  m.committer_name, m.owner?.full_name, m.owner?.user_name, m.shared ? 'shared' : 'personal', m.commit_project,
].filter(Boolean).join(' ');

// What the search boxes of the milestones menus and of the Manage dialog match
export const milestone_search_text = m => `${own_search_text(m)} ${runs_search_text(m)}`;

// When a milestone matches a search only because of what its runs used, which datasets or qa batches matched:
// people should see why it's listed. [] otherwise.
export const runs_matches = (m, search) => {
  if (!search?.trim() || match_query(search)(own_search_text(m))) return [];
  const tokens = search.trim().toLowerCase().split(/\s+/).filter(t => !t.startsWith('-'));
  const values = [
    ...(m.runs?.databases ?? []).map(d => ({ kind: 'dataset', name: d.name, text: dataset_search_text(d.name) })),
    ...(m.runs?.batches ?? []).map(b => ({ kind: 'qa batch', name: b.name, text: `qa-batch:${b.name}` })),
    ...(m.runs?.platforms ?? []).map(p => ({ kind: 'platform', name: p.name, text: `platform:${p.name}` })),
  ];
  return values.filter(v => tokens.some(t => match_query(t)(v.text))).map(({ kind, name }) => ({ kind, name }));
};

// Like summarize_runs on the server, from the runs a commit page loaded: what we're about to save.
// outputs: the batch's {id: output}, ids: those that match the filter (all if undefined)
export const summarize_loaded_runs = (outputs, ids) => {
  const runs = (ids ?? Object.keys(outputs ?? {})).map(id => outputs?.[id]).filter(o => o && o.output_type !== 'optim_iteration');
  const counts = key => {
    const values = {};
    for (const o of runs) {
      const value = key(o);
      if (value) values[value] = (values[value] ?? 0) + 1;
    }
    return Object.entries(values).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([name, n]) => ({ name, runs: n }));
  };
  return {
    count: runs.length,
    failed: runs.filter(o => o.is_failed).length,
    missed: runs.filter(misses_targets).length,
    databases: counts(o => o.test_input_database),
    batches: counts(o => o.data?.batch),
    platforms: counts(o => o.platform),
  };
};
