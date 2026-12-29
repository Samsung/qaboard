// @ts-check
// What browser tabs say about the page, and what their icon shows about the runs (see routing/favicon.js).
//
// Titles read "[status] subject · section · project": the most distinctive part first, since tabs truncate from the
// right and the browser's tab search matches their start. Only what users chose names a tab: the names they gave the
// results, their milestone, the batch, the commit. Switching views or filters doesn't rename it, except for the views
// people keep open on purpose (Logs, Tuning analysis), named after the subject.
// The status comes first, only while there is something to say:
//   12/40 ISP v2 vs baseline · isp     runs still pending or running: how many are done
//   3✕ ISP v2 vs baseline · isp        finished, 3 runs failed
//   ✓ ISP v2 vs baseline · isp         finished while the tab was in the background, until users look at it
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { useAppName } from '../hooks/server';
import { useComparison } from '../comparison/useComparison';
import { commitSummaryQuery } from '../api/queries'
import { batchSubmissions, isStarting } from '../components/logs/submissions'
import { is_placeholder_commit, placeholder_title, placeholder_user } from '../utils/commits';
import { pretty_label } from '../utils/batchName';
import { VIEWS } from './views'
import { useFavicon } from './favicon'
import { missed_text, nb_missed } from '../metrics/missed'

/** @import { Batch, Comparison } from "../api/types" */
/** @import { RunsState } from "./favicon" */
/**
 * @typedef {{ project?: string | null, branch?: string | null, committer?: string | null }} ListParts
 * @typedef {{
 *   project?: string | null, commit_id?: string | null, name_new?: string | null, name_ref?: string | null, branch?: string | null,
 *   batch?: Partial<Batch> | null, views?: string[],
 * }} TitleParts
 */



// "isp" for "group/isp"
/** @type {(project: string | null | undefined) => string} */
export const project_name = project => (project ?? '').split('/').filter(Boolean).slice(-1)[0] ?? ''

// Joins the parts of a title, without the empty ones
/** @type {(...parts: Array<string | false | null | undefined>) => string} */
export const join_title = (...parts) => parts.filter(part => part !== undefined && part !== null && part !== '' && part !== false).join(' · ')

// The app's own pages: "Profile · Settings · QA-Board", with the server's name (web.app_name)
/** @type {(app_name: string, ...parts: Array<string | null | undefined>) => string} */
export const app_title = (app_name, ...parts) => join_title(...parts, app_name)

// Commit lists: the branch, else whose commits, else the project's
/** @type {(list: ListParts) => string} */
export const list_title = ({ project, branch, committer }) => join_title(branch || (committer ? `${committer}'s commits` : 'Commits'), project_name(project))

/** @type {(list: ListParts) => string} */
export const history_title = ({ project, branch }) => join_title(branch ? `Trends of ${branch}` : 'Trends', project_name(project))

// The h1 of pages without a visible title, for screen readers: what the tab says, as a sentence with the whole project
/** @type {(list: ListParts) => string} */
export const list_heading = ({ project, branch, committer }) => branch ? `Commits on ${branch} in ${project}`
  : committer ? `${committer}'s commits in ${project}` : `Commits of ${project}`
/** @type {(list: ListParts) => string} */
export const history_heading = ({ project, branch }) => branch ? `Trends of ${branch} in ${project}` : `Trends of ${project}`

// The views that are destinations: people open them in their own tab, so the tab says so (after the subject)
const sections = Object.entries(VIEWS).filter(([, view]) => view.destination).map(([id, view]) => [id, view.label])

// none for the placeholder commit of runs outside git, "<local:alice>"
/** @type {(commit_id: string | null | undefined) => string} */
export const short_id = commit_id => is_placeholder_commit(commit_id) ? '' : (commit_id ?? '').slice(0, 8)

// The commit page: what users named the results (or their milestones), else the batch, else the commit.
//   name_new, name_ref: what the new results and the reference are called, null when nobody named them
/** @param {TitleParts & { prefix?: string }} parts */
export const commit_title = ({ project, name_new, name_ref, commit_id, branch, batch, views = [], prefix = '' }) => {
  const sha = short_id(commit_id)
  const batch_name = batch && batch.label && batch.label !== 'default' ? pretty_label(batch).trim() : null
  // runs outside git: whose runs they are, or the batch when it says more than that ("alice 🏠 lr-sweep")
  const own_default = !batch?.label || batch.label === 'default' || batch.label === `@${placeholder_user(commit_id)}| default`
  let subject
  if (is_placeholder_commit(commit_id) && !name_new && !name_ref) subject = own_default ? placeholder_title(commit_id) : batch_name
  else if (name_new) subject = name_ref ? `${name_new} vs ${name_ref}` : name_new
  else if (name_ref) subject = `${sha || 'commit'} vs ${name_ref}`
  else if (batch_name) subject = sha ? `${batch_name} on ${sha}` : batch_name
  else subject = [sha, branch].filter(Boolean).join(' ') || 'Commit'
  const section = sections.find(([view]) => views.includes(view))?.[1]
  return `${prefix}${join_title(subject, section, project_name(project))}`
}


// The runs of a batch, for the tab's status. null when there is nothing to say (no runs).
//   starting: `qa batch` was started from QA-Board and hasn't submitted runs yet
//   failed_to_start: it failed before submitting any
/** @typedef {{ pending: number, running: number, failed: number, missed: number, done: number, total: number, starting: boolean, failed_to_start: boolean }} RunsStatus */
/** @type {(batch: Partial<Batch> | null | undefined) => RunsStatus | null} */
export const runs_status = batch => {
  if (!batch) return null
  const pending = batch.pending_outputs ?? 0
  const running = batch.running_outputs ?? 0
  const failed = batch.failed_outputs ?? 0
  const valid = batch.valid_outputs ?? 0
  const total = valid + failed + pending
  const submission = batchSubmissions(batch)[0]
  const starting = isStarting(batch)
  const failed_to_start = total === 0 && submission?.status === 'failed'
  if (total === 0 && !starting && !failed_to_start) return null
  return { pending, running, failed, missed: nb_missed(batch), done: valid + failed, total, starting, failed_to_start }
}

// What the tab shows about the runs: {prefix, state}, state is 'running' | 'failed' | 'finished' | null.
//   unseen: the runs finished while the tab was in the background, and nobody looked at it since
/** @type {(status: RunsStatus | null, options?: { unseen?: boolean }) => { prefix: string, state: RunsState | null }} */
export const status_badge = (status, { unseen = false } = {}) => {
  if (!status) return { prefix: '', state: null }
  if (status.failed_to_start) return { prefix: '✕ ', state: 'failed' }
  if (status.starting) return { prefix: '', state: 'running' }
  // failures show first, like in the sidebar: red while the others still run
  if (status.pending > 0) return { prefix: `${status.done}/${status.total} `, state: status.failed > 0 ? 'failed' : 'running' }
  if (status.failed > 0) return { prefix: `${status.failed}✕ `, state: 'failed' }
  return unseen ? { prefix: '✓ ', state: 'finished' } : { prefix: '', state: null }
}

// "40 runs: 37 passed, 3 failed", "12 of 40 runs done, 2 failed"... for link previews. '' without runs.
/** @type {(status: RunsStatus | null) => string} */
export const runs_summary = status => {
  if (!status) return ''
  if (status.failed_to_start) return 'failed to start'
  if (status.starting) return 'starting'
  /** @type {(n: number) => string} */
  const runs = n => `${n} run${n === 1 ? '' : 's'}`
  const failed = status.failed > 0 ? `, ${status.failed} failed` : ''
  if (status.pending > 0) return `${status.done} of ${runs(status.total)} done${failed}`
  const passed = status.total - status.failed - status.missed
  const missed = status.missed > 0 ? `, ${missed_text(status.missed)}` : ''
  return `${runs(status.total)}: ${passed} passed${missed}${failed}`
}


// Sets the tab's title. Every page calls it: a page that doesn't keeps the title of the previous one.
/** @type {(title: string | null | undefined) => void} */
export const usePageTitle = title => {
  useEffect(() => {
    if (title) document.title = title
  }, [title])
}


// The tab's title on the app's own pages: usePageTitle(app_title(...)) with the server's name
/** @type {(...parts: Array<string | null | undefined>) => void} */
export const useAppPageTitle = (...parts) => {
  const app_name = useAppName()
  usePageTitle(app_title(app_name, ...parts))
}


/** @type {(callback: () => void) => () => void} */
const subscribe_visibility = callback => {
  document.addEventListener('visibilitychange', callback)
  return () => document.removeEventListener('visibilitychange', callback)
}
const is_hidden = () => document.visibilityState === 'hidden'
export const useDocumentHidden = () => useSyncExternalStore(subscribe_visibility, is_hidden, () => false)

// Whether the runs of `key` finished while the tab was in the background, until users look at the tab again.
//   key: what the tab shows (project, commit, batch), pending: whether runs are still pending
/** @type {(tab: { key: string, pending: boolean }) => boolean} */
export const useFinishedUnseen = ({ key, pending }) => {
  const hidden = useDocumentHidden()
  // the key whose runs finished unseen, and what we knew of the pending runs: [key, pending]
  const [finished, setFinished] = useState(/** @type {string | null} */ (null))
  const [known, setKnown] = useState([key, pending])
  if (known[0] !== key || known[1] !== pending) {
    setKnown([key, pending])
    if (known[0] === key && known[1] === true && pending === false && hidden) setFinished(key)
  }
  if (finished !== null && !hidden) setFinished(null)
  return finished === key
}


// The pieces of the commit page's title, from the comparison: what users named, the batch, the commit...
// `side.label` is what users called the results, else their milestone's name, else "new" or "ref 2"
/** @type {(side: Comparison["compared"][number] | undefined) => string | null | undefined} */
const name_of = side => side && (side.milestone || side.label !== side.default_label) ? side.label : null

/** @type {() => TitleParts & { message: string }} */
export const useCommitTitleParts = () => {
  const { project, selected, new_commit, new_batch, selected_views, compared } = /** @type {Comparison} */ (useComparison())
  const [new_side, ref_side] = compared ?? []
  const commit_id = new_commit?.id ?? selected.new_commit_id
  return {
    project, commit_id,
    name_new: name_of(new_side), name_ref: name_of(ref_side),
    branch: new_commit?.branch, batch: new_batch, views: selected_views ?? [],
    message: (new_commit?.message ?? '').split('\n')[0].trim(),
  }
}

// Background tabs stop polling the commit (each refresh downloads all its outputs). While runs are pending and the
// tab is hidden, we poll its summary instead (the batches' counts, without outputs), and refresh the commit once
// they are done, or when users come back to the tab.
const background_interval = 30 * 1000
/** @param {{ project?: string | null, commit_id?: string | null, batch_label?: string, pending: boolean }} options */
const useBackgroundBatch = ({ project, commit_id, batch_label, pending }) => {
  const hidden = useDocumentHidden()
  const queryClient = useQueryClient()
  const enabled = hidden && pending && !!project && !!commit_id
  const { data, dataUpdatedAt } = useQuery({
    ...commitSummaryQuery({ project, id: commit_id }),
    enabled,
    refetchInterval: enabled ? background_interval : false,
    refetchIntervalInBackground: true,
  })
  const batch = enabled ? data?.batches?.[/** @type {string} */ (batch_label)] : undefined
  const finished = !!batch && !(batch.pending_outputs > 0)
  // The commit's own queries, with whatever branch or batch they were fetched with
  useEffect(() => {
    if (finished) queryClient.invalidateQueries({ queryKey: ['commit', project, commit_id] })
  }, [finished, project, commit_id, queryClient])
  // Back to the tab: the commit catches up with what the summary saw while it was hidden, once per summary
  const [summary_at, setSummaryAt] = useState(0)
  if (enabled && dataUpdatedAt !== summary_at) setSummaryAt(dataUpdatedAt)
  const caught_up = useRef(0)
  useEffect(() => {
    if (hidden || !summary_at || caught_up.current === summary_at) return
    caught_up.current = summary_at
    queryClient.invalidateQueries({ queryKey: ['commit', project, commit_id] })
  }, [hidden, summary_at, project, commit_id, queryClient])
  return batch
}

// The commit page's tab: its title with the runs' status, and the status in its icon.
export const useCommitTab = () => {
  const parts = useCommitTitleParts()
  const { project, commit_id, batch } = parts
  const own_status = runs_status(batch)
  const background = useBackgroundBatch({ project, commit_id, batch_label: batch?.label, pending: !!own_status && (own_status.pending > 0 || own_status.starting) })
  const status = background ? runs_status({ ...batch, ...background }) : own_status
  const key = `${project}|${commit_id}|${batch?.label}`
  const unseen = useFinishedUnseen({ key, pending: !!status && (status.pending > 0 || status.starting) })
  const { prefix, state } = status_badge(status, { unseen })
  usePageTitle(commit_id ? commit_title({ ...parts, prefix }) : null)
  useFavicon(state)
  // the page's h1: the tab's title, without the runs' status
  return commit_title(parts)
}
