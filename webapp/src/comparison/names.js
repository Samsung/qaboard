// @ts-check
// What we call the references people didn't name: "main", "main · Sep 2", "strength 0.5", "alice 🏠"...
// The rules, with a table of situations in __tests__/names.test.js:
//  1. A name says the first thing that isn't like the new results: the project, else the batch, else the commit, else
//     the filter. Milestones are called by their name, also while their runs are filtered.
//  2. A commit is called by its branch only if it's the branch's latest commit with results, else by its branch and its date,
//     that stay true: "main" today is "main · Sep 2" in the same link next month. Its id is for commits without a branch.
//  3. Names people gave, and milestones', win. When two references would have the same name, both say the next thing that
//     tells them apart: "nightly · main", "nightly · feat/denoise". One without it stays short: "main", "main · indoor".
//  4. Once shown, a name stays: only another reference with the same name makes it longer, and it doesn't get shorter when that
//     one goes. `shown` remembers it, for as long as people are on commit pages (useReferenceNames.js).
// Links never have these names: they would call an older commit "main". Without a name in the link, we name it again.
import { DateTime } from "luxon";
import { is_placeholder_commit, placeholder_user } from "../utils/commits";
import { pretty_label } from "../utils/batchName";
import { available_batch } from "../selectors/batches";

/** @import { LoadingCommit, Provenance } from "../api/types" */
/** What a name can say @typedef {"milestone" | "same" | "project" | "path" | "batch" | "commit" | "branch" | "sha" | "only_filter" | "filter"} Say */
/** @typedef {{ values: Record<Say, string | undefined>, first: Say, kept: boolean, pending: boolean, commit_id: string | null | undefined }} Facts */
/**
 * @typedef {{
 *   id: string, project: string, batch: string, filter: string, commit_id: string | null, named?: string,
 *   milestone_name?: string, saved_as?: string, error?: string, commit?: LoadingCommit, origin?: Provenance, latest?: boolean | null,
 * }} ReferenceToName
 */
/** @typedef {Facts & { named?: undefined, says: Set<Say> }} Unnamed */
/** @typedef {{ new_label: string, new_project: string, new_batch: string, new_filter: string, milestones_known: boolean, now?: DateTime }} NamingContext */
/** @typedef {Record<string, { latest?: boolean | null, says: Say[] }>} ShownNames */

const separator = ' · ';
/** @param {string | null | undefined} project */
const last_segment = project => (project ?? '').split('/').findLast(Boolean);

// "Sep 2", with the year when it's not this one. As the page writes dates: in people's time zone
/** @type {(date: string | null | undefined, now: DateTime) => string | undefined} */
const day_of = (date, now) => {
  const day = date ? DateTime.fromISO(date, { zone: 'utc' }).setZone(now.zone) : null;
  return day?.isValid ? day.toFormat(day.year === now.year ? 'LLL d' : 'LLL d yyyy') : undefined;
};

// The id people see in the row. Links may ask for a branch or a tag that we didn't find: it, whole
/** @type {(id: string | null | undefined) => string | undefined} */
const id_name = id => /^[0-9a-f]{7,}$/i.test(id ?? '') ? /** @type {string} */ (id).slice(0, 7) : id || undefined;

// What a commit is called. latest: whether it's its branch's latest commit
/** @type {(commit: LoadingCommit, latest: boolean | null | undefined, now: DateTime) => string | undefined} */
const commit_name = (commit, latest, now) => {
  if (is_placeholder_commit(commit.id)) {
    const user = placeholder_user(commit.id);
    return user ? pretty_label({ label: `@${user}| default` }) : 'outside git';
  }
  if (!commit.branch) return id_name(commit.id);
  return latest ? commit.branch : [commit.branch, day_of(commit.authored_datetime, now) ?? id_name(commit.id)].join(separator);
};

// What a reference can say, and what it says at first: { values, says, kept, pending }
//   values: by what they are about, those it doesn't have are undefined
//   kept: a name people gave (a milestone's), longer only if others have it too
//   pending: we don't know enough yet, its name would change
/** @type {(reference: ReferenceToName, context: NamingContext & { now: DateTime }) => Facts} */
const facts_of = (reference, { new_project, new_batch, new_filter, milestones_known, now }) => {
  const { milestone_name, saved_as, error, commit, commit_id, origin, latest, project } = reference;
  const batch = reference.batch || 'default', filter = reference.filter ?? '';
  const other_project = !!new_project && !!project && project !== new_project;
  const same_commit = origin?.kind === 'same-runs' || origin?.kind === 'same-commit';
  // the page shows another batch when the commit doesn't have the one asked for
  const shown = commit ? available_batch(commit, batch) ?? batch : batch;
  // (a refresh that fails doesn't rename it)
  const failed = !!error && commit?.branch === undefined;
  const values = {
    milestone: milestone_name ?? saved_as,
    same: origin?.kind === 'same-runs' ? 'same runs' : undefined,
    project: other_project ? last_segment(project) : undefined,
    path: other_project ? project : undefined,
    batch: same_commit || (shown === batch && batch !== 'default') ? pretty_label({ label: shown }) : undefined,
    // of new's own commit: nothing to say
    commit: same_commit ? undefined : failed || !commit ? id_name(commit_id ?? commit?.id) : commit_name(commit, latest, now),
    branch: commit?.branch || undefined,
    sha: same_commit || !commit?.branch ? undefined : id_name(commit.id),
    only_filter: filter ? `filter ${filter}` : 'no filter',
    filter: filter || undefined,
  };
  const first = values.milestone ? 'milestone'
    : values.same ? 'same'
    : other_project ? 'project'
    : values.batch && batch !== (new_batch || 'default') ? 'batch'
    : same_commit && filter !== (new_filter ?? '') ? 'only_filter'
    : same_commit ? 'batch'
    : 'commit';
  const pending = commit_id !== '' && !failed && !milestone_name
    && (!milestones_known || !commit || (!same_commit && !!commit.branch && latest === undefined));
  return { values, first, kept: !!milestone_name, pending, commit_id: commit?.id ?? commit_id };
};

/** @type {(facts: Facts, says: Set<Say>) => string} */
const written = ({ values }, says) => [
  says.has('milestone') && values.milestone,
  says.has('same') && values.same,
  says.has('path') ? values.path : says.has('project') && values.project,
  says.has('batch') && values.batch,
  // the id instead of the date
  says.has('sha') ? `${values.branch}${separator}${values.sha}` : says.has('commit') && values.commit,
  says.has('only_filter') ? values.only_filter : says.has('filter') && values.filter,
].filter(Boolean).join(separator);

// What is added to names that are the same, in order. A milestone's runs differ by their filter first
/** @type {(one: Facts) => Say[]} */
const more = one => one.first === 'milestone' ? ['filter', 'batch', 'commit', 'sha'] : ['path', 'batch', 'commit', 'filter', 'sha'];

// references: [{ id, project, batch, filter, commit_id, named, milestone_name, saved_as, error, commit, origin, latest }]
//   named: what people called it. saved_as: the milestone whose runs these are, filtered. commit: undefined until we know it
//   latest: is it its branch's latest commit: true, false, null (we can't know), undefined (we're asking)
// context: { new_label, new_project, new_batch, new_filter, milestones_known, now }
// shown: { [id]: { latest, says } }, what the names shown so far say
// => { names: [{ name, pending }], shown }. The same `shown` when it has nothing new.
/** @type {(references: ReferenceToName[], context: NamingContext, shown?: ShownNames) => { names: Array<{ name?: string, pending: boolean }>, shown: ShownNames }} */
export const name_references = (references, context, shown = {}) => {
  const now = context.now ?? DateTime.now();
  /** @type {Array<{ named: string } | Unnamed>} */
  const all = references.map(reference => {
    if (reference.named) return { named: reference.named };
    const facts = facts_of(reference, { ...context, now });
    return { ...facts, says: new Set([facts.first]) };
  });
  const taken = new Set([context.new_label, ...all.map(one => one.named)].filter(Boolean));
  const unnamed = /** @type {Unnamed[]} */ (all.filter(one => !one.named));
  /** @param {Unnamed} one */
  const name_of = one => written(one, one.says);

  for (let changed = true; changed;) {
    changed = false;
    for (const group of Map.groupBy(unnamed, name_of).values()) {
      const name = name_of(group[0]);
      if (!name || (group.length < 2 && !taken.has(name))) continue;
      // names people gave don't change, the others do
      const is_taken = taken.has(name);
      const ours = group.filter(one => !one.kept);
      const longer = ours.length ? ours : group;
      // batches and commits are the same by what they are, not by what they're called
      /** @type {(one: Facts, key: Say) => string | null | undefined} */
      const value = (one, key) => key === 'commit' || key === 'sha' ? one.commit_id : one.values[key];
      const key = more(longer[0]).find(key => longer.some(one => !one.says.has(key) && one.values[key])
        && (is_taken || new Set(group.map(one => value(one, key))).size > 1));
      if (!key) continue;
      for (const one of longer) if (one.values[key]) one.says.add(key);
      changed = true;
    }
  }

  // what their names said before, in this visit
  references.forEach(({ id }, index) => shown[id]?.says.forEach(key => /** @type {Unnamed} */ (all[index]).values?.[key] && /** @type {Unnamed} */ (all[index]).says.add(key)));

  // nothing tells them apart: copies
  const used = new Set(taken);
  const names = all.map(one => {
    if (one.named) return { name: undefined, pending: false };
    if (/** @type {Unnamed} */ (one).pending) return { name: undefined, pending: true };
    const name = name_of(/** @type {Unnamed} */ (one));
    if (!name) return { name: undefined, pending: false };
    let unique = name;
    for (let number = 2; used.has(unique); number++) unique = `${name} (${number})`;
    used.add(unique);
    return { name: unique, pending: false };
  });

  let next = shown;
  references.forEach((reference, index) => {
    const one = all[index];
    if (one.named || /** @type {Unnamed} */ (one).pending || !names[index].name) return;
    const before = shown[reference.id];
    const says = [.../** @type {Unnamed} */ (one).says].filter(key => key !== /** @type {Unnamed} */ (one).first);
    const latest = before?.latest ?? reference.latest;
    if (before && before.latest === latest && says.every(key => before.says.includes(key))) return;
    next = next === shown ? { ...shown } : next;
    next[reference.id] = { latest, says };
  });
  return { names, shown: next };
};

// The branches whose latest commit we need: [{ project, branch }]. One small request each, for the references that a
// branch may name. The reference branch's at once, while the commits load: references are often on it.
/**
 * @type {(references: Array<ReferenceToName & { is_new_commit: boolean }>,
 *   context: { project: string, reference_branch?: string, milestones_known: boolean, shown?: ShownNames }) => Array<{ project: string, branch: string }>}
 */
export const branches_asked = (references, { project, reference_branch, milestones_known, shown = {} }) => {
  if (!milestones_known) return [];
  /** @type {Map<string, { project: string, branch: string }>} */
  const asked = new Map();
  /** @type {(project: string, branch: string) => void} */
  const ask = (project, branch) => asked.set(`${project} ${branch}`, { project, branch });
  for (const { id, named, milestone_name, error, commit, commit_id, project: side_project, is_new_commit } of references) {
    if (milestone_name || is_new_commit || shown[id]?.latest !== undefined) continue;
    // (without an id: it's the reference branch's latest, asked already)
    if (!commit) {
      if (commit_id && !error && reference_branch && side_project === project) ask(project, reference_branch);
    } else if (commit.branch && !is_placeholder_commit(commit.id) && (!named || commit.branch === reference_branch))
      ask(side_project, commit.branch);
  }
  return [...asked.values()];
};


// Names longer than their pill are cut in the middle, "denoise str… 0.5": what tells them apart is often at the end.
// => [start, end], the end stays whole: its last words, up to `longest` characters. Short names aren't cut.
/** @type {(name: string, longest?: number) => [string, string]} */
export const name_ends = (name, longest = 8) => {
  if (name.length <= 12) return [name, ''];
  const last = name.lastIndexOf(separator);
  if (last > 0 && name.length - last <= 14) return [name.slice(0, last), name.slice(last)];
  const [end] = name.slice(1).match(new RegExp(`[\\s/_.:=-].{1,${longest}}$`)) ?? [name.slice(-Math.min(longest - 1, name.length - 4))];
  return [name.slice(0, name.length - end.length), end];
};

// For its tooltip, what a reference is, whole: "The latest commit on main when you opened the page: 9f5dcb0, Sep 2, 2026. Batch: nightly"
/**
 * @type {(reference: { commit?: LoadingCommit | null, commit_id?: string | null, latest?: boolean | null, project?: string | null, batch?: string, filter?: string },
 *   options?: { page_project?: string | null }) => string[]}
 */
export const reference_words = ({ commit, commit_id, latest, project, batch, filter }, { page_project } = {}) => {
  const id = id_name(commit?.id ?? commit_id);
  const date = commit?.authored_datetime ? DateTime.fromISO(commit.authored_datetime, { zone: 'utc' }).toLocal().toFormat('LLL d, yyyy') : null;
  const branch = commit?.branch;
  const details = [id, date].filter(Boolean).join(', ');
  const what = !commit || is_placeholder_commit(commit.id) ? commit?.message
    : !branch ? `Commit ${details}`
    : latest ? `The latest commit with results on ${branch} when you opened the page: ${details}`
    : latest === false ? `A commit on ${branch}, not its latest: ${details}`
    : `A commit on ${branch}: ${details}`;
  return /** @type {string[]} */ ([
    what,
    page_project && project && project !== page_project && `Project: ${project}`,
    batch && batch !== 'default' && `Batch: ${pretty_label({ label: batch })}`,
    filter && `Filter: ${filter}`,
  ].filter(Boolean));
};
