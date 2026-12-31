// @ts-check
// Why a reference is there, from what we know about its commit. The comparison header (commitPage/ComparisonHeader.jsx)
// says it next to each reference. What we call them: names.js.
//
// kind:
//   'loading'      we don't have the commit yet, or not the latest commit of the reference branch to tell if it's it
//   'error'        we could not load the commit
//   'milestone'    a milestone (it's called by its name, see side_label in src/comparison/useComparison.js)
//   'same-runs'    the new results themselves: nothing to compare
//   'same-commit'  the new commit, with another batch or filter
//   'latest'       the latest commit of the reference branch
//   'behind'       an older commit of the reference branch
//   'on-branch'    a commit of the reference branch, we don't know its latest commit
//   'experiment'   previous runs of the new results' experiment, on another commit
//   'earlier'      an older commit of the new commit's own branch
//   'later'        a newer commit of the new commit's own branch
//   'commit'       any other commit
import { available_batch } from "../selectors/batches";
import { experiment_of } from "../runs/tree";

/** @import { LoadingCommit, Milestone, Provenance } from "../api/types" */

// links may have short ids
/** @type {(a: string | undefined, b: string | undefined) => boolean} */
const same_id = (a, b) => !!a && !!b && (a === b || (Math.min(a.length, b.length) >= 7 && (a.startsWith(b) || b.startsWith(a))));

// side: { project, batch, filter, milestone, error }.
// context: { commit, new_commit: {id, branch, authored_datetime}, new_project, new_batch, new_filter, reference_branch, latest }
// latest: whether the commit is its branch's latest: true, false, null (we can't know), undefined (we're asking)
/**
 * @param {{ project?: string | null, batch?: string, filter?: string, milestone?: Milestone, error?: string }} side
 * @param {{
 *   commit?: LoadingCommit, new_commit?: { id?: string, branch?: string, authored_datetime?: string | null }, new_project?: string,
 *   new_batch?: string, new_filter?: string, reference_branch?: string, latest?: boolean | null,
 * }} context
 * @returns {Provenance}
 */
export const provenance = (side, { commit, new_commit, new_project, new_batch, new_filter, reference_branch, latest }) => {
  if (side.milestone) return { kind: 'milestone' };
  if (side.error) return { kind: 'error' };
  if (!commit?.id) return { kind: 'loading' };
  const batch = side.batch || 'default';
  // projects of the same repository share their commits
  const same_project = !new_project || !side.project || side.project === new_project;
  if (same_id(commit.id, new_commit?.id)) {
    if (!same_project) return { kind: 'commit', branch: commit.branch };
    // the batches shown: a commit with one batch shows it whatever was asked for, e.g. "default" for "@alice| default"
    /** @param {string} label */
    const shown = label => available_batch(commit, label) ?? label;
    if (shown(batch) === shown(new_batch || 'default') && (side.filter ?? '') === (new_filter ?? ''))
      return { kind: 'same-runs' };
    return { kind: 'same-commit' };
  }
  const on_reference_branch = !!reference_branch && commit.branch === reference_branch;
  if (on_reference_branch && latest === undefined) return { kind: 'loading' };
  const later = !!commit.authored_datetime && !!new_commit?.authored_datetime && commit.authored_datetime > new_commit.authored_datetime;
  const experiment = experiment_of(new_batch);
  if (same_project && experiment !== 'default' && experiment_of(batch) === experiment && !later && !latest)
    return { kind: 'experiment', branch: commit.branch };
  if (on_reference_branch)
    return { kind: latest ? 'latest' : latest === false ? 'behind' : 'on-branch', branch: reference_branch };
  if (new_commit?.branch && commit.branch === new_commit.branch) {
    return { kind: later ? 'later' : 'earlier', branch: commit.branch };
  }
  return { kind: 'commit', branch: commit.branch };
};
