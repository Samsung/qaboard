/**
 * Tests for batches started from QA-Board.
 * Run with: cd webapp && npm test -- submissions
 */
import { act, render, screen, renderHook, waitFor, fireEvent } from '@testing-library/react';

import { batchSubmissions, isStarting, is_final, lastErrorLine, parseExitMarker, submissionState, useSubmissionStatus, whereItRuns } from '../submissions';
import { waitingHint } from '../BatchSubmissions';
import { SubmissionCallout, failureSummary } from '../SubmissionCallout';
import { parseLsfReport } from '../lsf';
import { renderWithProviders } from '../../../test-utils';


const lsf_submission = {
  id: 'abcdef12-0000', created_at: '2026-10-05T10:00:00Z', user: 'roee', runner: 'lsf',
  command: 'qa batch --batch nightly', status: 'submitted', lsf_job_id: '1234', queue: 'normal',
  log_dir_url: '/s/batch/qaboard-batches/20261005-100000-abcdef12',
}
const memlimit = parseLsfReport('Sender: LSF System <a>\nTERM_MEMLIMIT: job killed after reaching LSF memory usage limit.\nExited with exit code 137.\n')


describe('submissionState', () => {
  it('trusts the backend when it knows', () => {
    expect(submissionState({ status: 'failed', exit_code: 2 }).state).toBe('failed')
    expect(submissionState({ status: 'failed', error: 'bsub: not found' }).error).toBe('bsub: not found')
    expect(submissionState({ status: 'done' }).state).toBe('done')
  })

  it('follows LSF jobs', () => {
    expect(submissionState(lsf_submission, { log: { exists: false } }).state).toBe('queued')
    expect(submissionState(lsf_submission, { log: { exists: true, tail: '+ qa batch\n' } }).state).toBe('running')
    expect(submissionState(lsf_submission, { log: { exists: true, tail: '[qaboard] qa batch exited with code 0\n' } }).state).toBe('done')
    const failed = submissionState(lsf_submission, { log: { exists: true, tail: "+ echo '[qaboard] qa batch exited with code 1'\n[qaboard] qa batch exited with code 1\n" } })
    expect(failed).toMatchObject({ state: 'failed', exit_code: 1 })
    // Killed by LSF: the script could not say goodbye
    expect(submissionState(lsf_submission, { log: { exists: true, tail: 'Killed' }, report: memlimit })).toMatchObject({ state: 'failed', exit_code: 137 })
  })

  it('finds the error that made qa batch fail', () => {
    const tail = [
      '+ qa batch', 'WARNING: no server', 'Traceback (most recent call last):', '  File "x.py", line 1', "\x1b[31mModuleNotFoundError: No module named 'sirc'\x1b[0m",
      "+ echo '[qaboard] qa batch exited with code 1'", '[qaboard] qa batch exited with code 1',
    ].join('\n')
    expect(lastErrorLine(tail)).toBe("ModuleNotFoundError: No module named 'sirc'")
    expect(submissionState(lsf_submission, { log: { exists: true, tail } }).last_error).toBe("ModuleNotFoundError: No module named 'sirc'")
    expect(lastErrorLine('all good\n')).toBeNull()
  })

  it('parseExitMarker uses the last marker', () => {
    expect(parseExitMarker(null)).toBeNull()
    expect(parseExitMarker('[qaboard] qa batch exited with code 3\n[qaboard] qa batch exited with code 0')).toBe(0)
  })

  it('batchSubmissions sorts the most recent first', () => {
    const batch = { data: { submissions: { a: { id: 'a', created_at: '2026-10-01T00:00:00Z' }, b: { id: 'b', created_at: '2026-10-05T00:00:00Z' } } } }
    expect(batchSubmissions(batch).map(s => s.id)).toEqual(['b', 'a'])
    expect(batchSubmissions({ data: {} })).toEqual([])
  })

  it('knows when qa batch, started from QA-Board, has not started runs yet', () => {
    const now = Date.parse('2026-10-05T01:00:00Z')
    const isStarting_ = batch => isStarting(batch, now)
    const batch = (status, more = {}) => ({ pending_outputs: 0, data: { submissions: { a: { id: 'a', status, created_at: '2026-10-05T00:00:00.123456Z' } } }, ...more })
    expect(isStarting_(batch('submitting'))).toBe(true)
    // LSF and Kubernetes submissions stay "submitted": `qa batch` records its command when it starts
    expect(isStarting_(batch('submitted'))).toBe(true)
    expect(isStarting_(batch('submitted', { data: { ...batch('submitted').data, commands: { a: {} } } }))).toBe(false)
    expect(isStarting_(batch('submitted', { pending_outputs: 3 }))).toBe(false)
    expect(isStarting_(batch('done'))).toBe(false)
    expect(isStarting_(batch('failed'))).toBe(false)
    expect(isStarting_({ pending_outputs: 0, data: {} })).toBe(false)
    expect(isStarting_(undefined)).toBe(false)
    // a `qa batch` that didn't start after 3 days (it died, or doesn't record its command) never will
    expect(isStarting(batch('submitted'), Date.parse('2026-10-07T23:00:00Z'))).toBe(true)
    expect(isStarting(batch('submitted'), Date.parse('2026-10-08T01:00:00Z'))).toBe(false)
    expect(isStarting_({ pending_outputs: 0, data: { submissions: { a: { id: 'a', status: 'submitted' } } } })).toBe(false)
  })

  it('says where qa batch runs', () => {
    expect(whereItRuns(lsf_submission)).toBe('LSF job 1234 (normal)')
    expect(whereItRuns({ runner: 'kubernetes', kubernetes_job: 'qa-abcdef12-driver', namespace: 'algo-qa' })).toBe('Kubernetes job qa-abcdef12-driver in namespace algo-qa')
    expect(whereItRuns({ runner: 'local', pid: 4321 })).toBe('on the QA-Board server (pid 4321)')
    expect(whereItRuns({ runner: 'celery', pid: 4321 })).toBe('on the QA-Board server (pid 4321), runs sent to Celery workers')
    // older submissions: qa batch ran during the request
    expect(whereItRuns({ runner: 'local', status: 'done' })).toBeNull()
  })

  it('says why qa batch waits', () => {
    expect(waitingHint(lsf_submission)).toBe("LSF hasn't started the job yet. The cluster may be busy.")
    // the server reads what the runner said, e.g. why the driver pod is pending
    const pending_note = 'The pod waits for a node: 0/3 nodes are available: 3 Insufficient nvidia.com/gpu.'
    expect(waitingHint({ runner: 'kubernetes', status: 'submitted', pending_note })).toBe(pending_note)
    expect(waitingHint({ runner: 'kubernetes', status: 'submitted' })).toBe("Kubernetes hasn't started the pod yet. The cluster may be busy.")
  })

  it('knows stopped batches', () => {
    expect(submissionState({ runner: 'local', status: 'stopped', pid: 1 }).state).toBe('stopped')
    expect(is_final('stopped')).toBe(true)
    // killed on the server: the backend says why
    expect(failureSummary({ runner: 'local', pid: 1 }, { error: 'qa batch stopped without an exit code' })).toBe('qa batch stopped without an exit code')
  })

  it('failureSummary', () => {
    expect(failureSummary(lsf_submission, { report: memlimit })).toMatch(/^LSF: out of memory\. The run used more memory.*definition of the batch/)
    expect(failureSummary(lsf_submission, { exit_code: 1 })).toBe('qa batch exited with code 1.')
    expect(failureSummary({ ...lsf_submission, status: 'failed' }, { exit_code: null })).toBe('Could not submit the job to LSF.')
  })
})


describe('useSubmissionStatus', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('polls until qa batch is done', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const files = {}
    vi.stubGlobal('fetch', vi.fn(async url => {
      const name = url.split('/').pop()
      if (!(name in files)) return new Response('Not Found', { status: 404 })
      const bytes = new TextEncoder().encode(files[name])
      return new Response(bytes, { status: 206, headers: { 'Content-Range': `bytes 0-${bytes.byteLength - 1}/${bytes.byteLength}` } })
    }))
    const { result } = renderHook(() => useSubmissionStatus(lsf_submission, { interval: 10 }))
    expect(result.current.state).toBe('queued')
    files['log.txt'] = '+ qa batch\n'
    await waitFor(() => expect(result.current.state).toBe('running'))
    files['log.lsf.txt'] = 'Sender: LSF System <a>\nSuccessfully completed.\n'
    await waitFor(() => expect(result.current.state).toBe('done'))
    const calls = fetch.mock.calls.length
    await act(() => vi.advanceTimersByTimeAsync(1000))
    expect(fetch.mock.calls.length).toBe(calls)
  })
})


describe('pending Kubernetes drivers', () => {
  afterEach(() => vi.unstubAllGlobals())
  const driver = { id: 'abcdef12-0001', created_at: '2026-11-05T10:00:00Z', user: 'roee', runner: 'kubernetes', status: 'submitted',
    kubernetes_job: 'qa-abcdef12-driver', namespace: 'algo-qa', log_dir_url: '/s/batch/qaboard-batches/20261105-100000-abcdef12' }

  it('says why the pod waits, from log.pending.txt, until qa batch writes logs', async () => {
    const files = { 'log.pending.txt': 'The pod waits: 0/3 nodes are available: 3 Insufficient nvidia.com/gpu.\n' }
    vi.stubGlobal('fetch', vi.fn(async url => {
      const name = url.split('/').pop()
      if (!(name in files)) return new Response('Not Found', { status: 404 })
      const bytes = new TextEncoder().encode(files[name])
      return new Response(bytes, { status: 206, headers: { 'Content-Range': `bytes 0-${bytes.byteLength - 1}/${bytes.byteLength}` } })
    }))
    const { result } = renderHook(() => useSubmissionStatus(driver, { interval: 10 }))
    await waitFor(() => expect(result.current.pending).toBe('The pod waits: 0/3 nodes are available: 3 Insufficient nvidia.com/gpu.'))
    expect(result.current.state).toBe('queued')
    files['log.txt'] = '+ qa batch\n'
    await waitFor(() => expect(result.current.state).toBe('running'))
    expect(result.current.pending).toBeUndefined()
  })

  it('shows it in the callout, or what the server says', () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('Not Found', { status: 404 })))
    const batch = { data: { submissions: { a: { ...driver, pending_note: 'Pulling the image registry.example.com/qa:1' } } } }
    render(<SubmissionCallout batch={batch} has_runs={false} />)
    expect(screen.getByText('Your batch is waiting for Kubernetes')).toBeInTheDocument()
    expect(screen.getByText('Pulling the image registry.example.com/qa:1')).toBeInTheDocument()
  })
})


describe('SubmissionCallout', () => {
  it('says why the batch failed, and links to the logs', () => {
    window.history.replaceState(null, '', '/p/commit/abc?batch=nightly')
    const batch = { data: { submissions: { a: { ...lsf_submission, runner: 'local', status: 'failed', exit_code: 1 } } } }
    render(<SubmissionCallout batch={batch} has_runs={true} />)
    expect(screen.getByText('The batch you started from QA-Board failed')).toBeInTheDocument()
    expect(screen.getByText('qa batch exited with code 1.')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Show the logs'))
    expect(window.location.pathname).toBe('/p/commit/abc')
    expect(new URLSearchParams(window.location.search).getAll('selected_views')).toEqual(['logs'])
    expect(new URLSearchParams(window.location.search).get('batch')).toBe('nightly')
  })

  it('says nothing when runs show the batch is fine', () => {
    const batch = { data: { submissions: { a: { ...lsf_submission, status: 'done' } } } }
    const { container } = render(<SubmissionCallout batch={batch} has_runs={true} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('explains batches without runs', () => {
    const batch = { data: { submissions: { a: { ...lsf_submission, status: 'done' } } } }
    render(<SubmissionCallout batch={batch} has_runs={false} />)
    expect(screen.getByText("qa batch didn't start any run")).toBeInTheDocument()
  })

  it("says that a batch waits for the project's agents, and until when", async () => {
    // set by the project's owners, 0: forever
    let wait_minutes = 720
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ enabled: true, agents: [], wait_minutes }), { headers: { 'Content-Type': 'application/json' } })))
    const waiting = { id: 'a', created_at: new Date().toISOString(), runner: 'agent', status: 'submitting', agent_status: 'waiting' }
    const { unmount } = renderWithProviders(<SubmissionCallout project="acme/app" batch={{ data: { submissions: { a: waiting } } }} has_runs={false} />)
    expect(screen.getByText('Your batch is waiting for an agent')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId('submission-waits-for-agent')).toHaveTextContent('If no agent asks for work for 12 hours, it expires.'))
    unmount()
    wait_minutes = 0
    renderWithProviders(<SubmissionCallout project="acme/other" batch={{ data: { submissions: { a: { ...waiting, dispatched: 'qaboard-agent.yml of acme/app' } } } }} has_runs={false} />)
    expect(screen.getByTestId('submission-waits-for-agent')).toHaveTextContent('QA-Board started qaboard-agent.yml of acme/app')
    await waitFor(() => expect(screen.getByTestId('submission-waits-for-agent')).toHaveTextContent('It waits until an agent comes.'))
  })

  it('renders nothing for batches not started from QA-Board', () => {
    const { container } = render(<SubmissionCallout batch={{ data: {} }} has_runs={false} />)
    expect(container).toBeEmptyDOMElement()
  })
})
