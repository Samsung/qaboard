import { useCallback, useMemo, useSyncExternalStore } from 'react'

import { fetchRange, decodeText } from './fetchRange'
import { fetchLsfReport } from './lsf'
import { lineLevel, stripAnsi } from './logLines'


// Batches started from QA-Board run `qa batch` with a script that ends by printing this
const EXIT_MARKER = /\[qaboard\] qa batch exited with code (\d+)/g

export function parseExitMarker(text) {
  let code = null
  for (const match of (text ?? '').matchAll(EXIT_MARKER))
    code = parseInt(match[1], 10)
  return code
}


// The last error in the logs, e.g. "ModuleNotFoundError: No module named 'foo'"
export function lastErrorLine(text) {
  const lines = (text ?? '').split('\n').map(line => stripAnsi(line).trim())
  for (let index = lines.length - 1; index >= 0; index--) {
    const line = lines[index]
    // bash's `set -x` echoes commands
    if (line.startsWith('+ ') || EXIT_MARKER_LINE.test(line)) continue
    if (lineLevel(line) === 'error') return line
  }
  return null
}
const EXIT_MARKER_LINE = /\[qaboard\] qa batch exited with code/


// The submissions recorded in batch.data, most recent first
export function batchSubmissions(batch) {
  return Object.values(batch?.data?.submissions ?? {})
    .sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))
}


// After this long, a `qa batch` that didn't start probably never will (the backend's SUBMISSIONS_MAX_AGE, run_activity.py)
export const STARTING_MAX_AGE = 3 * 24 * 60 * 60 * 1000

// `qa batch`, started from QA-Board, hasn't started runs yet: its recent submission waits or runs, no runs are
// pending, and `qa batch` didn't record its command in the batch (it does when it starts, before it starts runs)
export function isStarting(batch, now = Date.now()) {
  const submission = batchSubmissions(batch)[0]
  const age = now - Date.parse(submission?.created_at)
  return !(batch?.pending_outputs > 0)
    && ['submitting', 'submitted'].includes(submission?.status)
    && !batch?.data?.commands?.[submission.id]
    && age < STARTING_MAX_AGE
}


/**
 * Where is `qa batch` at, for a batch started from QA-Board?
 * - queued: LSF didn't start the job yet
 * - running
 * - done: `qa batch` exited successfully
 * - failed: we could not submit the job, `qa batch` failed, or LSF killed it
 *
 * `report` is LSF's job report (from log.lsf.txt), `log` what we know of log.txt: {exists, tail}, `pending` why
 * its runner says it waits (log.pending.txt, e.g. its Kubernetes pod is pending), else the server's `pending_note`.
 */
export function submissionState(submission, { report = null, log = null, pending = null } = {}) {
  // users stopped the batch
  if (submission.status === 'stopped')
    return { state: 'stopped', report }
  if (submission.status === 'failed')
    return { state: 'failed', exit_code: submission.exit_code ?? null, error: submission.error ?? null, report }
  if (submission.status === 'done')
    return { state: 'done', exit_code: 0, report }
  if (report?.successful)
    return { state: 'done', exit_code: 0, report }
  if (report?.exited)
    return { state: 'failed', exit_code: report.exit_code, report, last_error: lastErrorLine(log?.tail) }
  const exit_code = parseExitMarker(log?.tail)
  if (exit_code !== null)
    return { state: exit_code === 0 ? 'done' : 'failed', exit_code, report, last_error: exit_code ? lastErrorLine(log?.tail) : null }
  if (log?.exists || submission.status === 'submitting')
    return { state: 'running', report }
  return { state: 'queued', report, pending: pending || submission.pending_note || null }
}

export const is_final = state => state === 'done' || state === 'failed' || state === 'stopped'


// Where `qa batch` runs, in a few words, e.g. "LSF job 1234 (normal)"
export function whereItRuns(submission) {
  if (submission.lsf_job_id)
    return `LSF job ${submission.lsf_job_id}${submission.queue ? ` (${submission.queue})` : ''}`
  if (submission.kubernetes_job)
    return `Kubernetes job ${submission.kubernetes_job}${submission.namespace ? ` in namespace ${submission.namespace}` : ''}`
  if (submission.pid && (submission.runner === 'local' || submission.runner === 'celery'))
    return `on the QA-Board server (pid ${submission.pid})${submission.runner === 'celery' ? ', runs sent to Celery workers' : ''}`
  return null
}


// We only need the end of log.txt
const TAIL_BYTES = 4096

async function readLogTail(url, signal) {
  try {
    const { bytes } = await fetchRange(url, `bytes=-${TAIL_BYTES}`, { signal })
    return { exists: true, tail: decodeText(bytes) }
  } catch (error) {
    if (error.status === 404) return { exists: false, tail: '' }
    throw error
  }
}

async function readReport(url, signal) {
  try {
    return await fetchLsfReport(url, { signal })
  } catch (error) {
    if (error.status === 404) return null
    throw error
  }
}


// Several components show the status of the same submission: they share the polling.
const stores = new Map()

const storeKey = submission => `${submission.status} ${submission.log_dir_url} ${submission.pending_note ?? ''}`

function getStore(submission) {
  const key = storeKey(submission)
  if (!stores.has(key))
    stores.set(key, { status: submissionState(submission), listeners: new Set(), controller: null, timer: null })
  return stores.get(key)
}

function startPolling(store, submission, interval) {
  const { log_dir_url, status: backend_status } = submission
  if (store.controller || is_final(store.status.state) || !log_dir_url || ['failed', 'done', 'stopped'].includes(backend_status)) return
  const controller = new AbortController()
  store.controller = controller
  const is_lsf = submission.runner === 'lsf'
  const check = async () => {
    try {
      const [log, report] = await Promise.all([
        readLogTail(`${log_dir_url}/log.txt`, controller.signal),
        is_lsf ? readReport(`${log_dir_url}/log.lsf.txt`, controller.signal) : null,
      ])
      // Until `qa batch` writes logs, the kubernetes runner says why its pod waits
      const pending = !log.exists && submission.runner === 'kubernetes'
        ? (await readLogTail(`${log_dir_url}/log.pending.txt`, controller.signal)).tail.trim() || null
        : null
      store.status = submissionState({ status: backend_status, pending_note: submission.pending_note }, { log, report, pending })
      store.listeners.forEach(listener => listener())
      if (is_final(store.status.state)) {
        store.controller = null
        return
      }
    } catch {
      if (controller.signal.aborted) return
    }
    store.timer = setTimeout(check, interval)
  }
  check()
}

function stopPolling(store) {
  store.controller?.abort()
  clearTimeout(store.timer)
  store.controller = null
}


/**
 * Follows the status of a batch started from QA-Board, until `qa batch` is done.
 */
export function useSubmissionStatus(submission, { interval = 10000 } = {}) {
  // The submission object changes with each refresh of the batch, not the fields we need
  const { status, log_dir_url, runner, exit_code, error, pending_note } = submission
  const fields = useMemo(() => ({ status, log_dir_url, runner, exit_code, error, pending_note }), [status, log_dir_url, runner, exit_code, error, pending_note])
  const subscribe = useCallback(listener => {
    const store = getStore(fields)
    store.listeners.add(listener)
    startPolling(store, fields, interval)
    return () => {
      store.listeners.delete(listener)
      if (!store.listeners.size) stopPolling(store)
    }
  }, [fields, interval])
  const getSnapshot = useCallback(() => getStore(fields).status, [fields])
  return useSyncExternalStore(subscribe, getSnapshot)
}
