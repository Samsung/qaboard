/**
 * Tests for the runs in the logs view.
 * Run with: cd webapp && npm test -- RunLogs
 */
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { renderWithProviders } from '../../../test-utils';
import { setupIntersectionMocking, resetIntersectionMocking } from 'react-intersection-observer/test-utils';

import { toaster } from '../../../toaster';
import { RunLogs, configurationSummary } from '../RunLogs';
import { runName } from '../../tags';
import { RunOriginsContext } from '../../runNames';
import { shared_configuration } from '../../../configurations/tokens';


const output = {
  id: 7,
  output_type: 'slam',
  platform: 'linux',
  configurations: ['base', { isp: { denoise: 0.8 }, roi: [1, 2] }],
  extra_parameters: { lr: 0.1 },
  is_failed: false,
  is_pending: false,
  is_running: false,
  data: {},
  output_dir_url: '/s/out/7',
  test_input_database: '/db',
  test_input_path: 'scenes/indoor/sequence_7.mp4',
  test_input_metadata: {},
}

beforeEach(() => {
  setupIntersectionMocking(vi.fn)
  vi.stubGlobal('fetch', vi.fn(async () => new Response('Not Found', { status: 404 })))
})

afterEach(() => {
  resetIntersectionMocking()
  vi.unstubAllGlobals()
})


describe('configurationSummary', () => {
  it('lists the configurations and tuning parameters on one line', () => {
    expect(configurationSummary(output)).toBe('lr=0.1 · base · isp: {"denoise":0.8}')
  })
  it('mentions unusual platforms', () => {
    expect(configurationSummary({ ...output, platform: 'windows', configurations: [], extra_parameters: {} })).toBe('@windows')
  })
  it('handles runs without configurations', () => {
    expect(configurationSummary({})).toBe('')
  })
})


describe('runName', () => {
  it('prefers labels', () => {
    expect(runName(output)).toBe('scenes/indoor/sequence_7.mp4')
    expect(runName({ ...output, test_input_metadata: { label: 'Indoor 7' } })).toBe('Indoor 7')
    expect(runName({ ...output, test_input_database: '/', test_input_path: 'abs/path' })).toBe('/abs/path')
  })
})


describe('RunLogs', () => {
  const renderRun = (props = {}) => {
    const onToggle = vi.fn()
    const view = renderWithProviders(<RunLogs id={7} output={output} project="p" commit={{ id: 'abc' }} expanded={false} onToggle={onToggle} {...props} />, { siteConfig: {} })
    return { ...view, onToggle }
  }

  it('shows the run and its configuration as text, without waiting to be on screen', () => {
    renderRun()
    expect(screen.getByText('scenes/indoor/sequence_7.mp4')).toBeInTheDocument()
    expect(screen.getByText('lr=0.1 · base · isp.denoise: 0.8')).toBeInTheDocument()
    // the configuration tags are only rendered for expanded runs
    expect(screen.queryByText('Configuration')).toBeNull()
    expect(screen.getByLabelText('Open the output directory')).toHaveAttribute('href', '/s/out/7/') // the file browser, even if the folder is missing
  })

  it('toggles when clicking the row, not its buttons', () => {
    const { onToggle } = renderRun()
    fireEvent.click(screen.getByText('scenes/indoor/sequence_7.mp4'))
    expect(onToggle).toHaveBeenCalledWith(7)
    onToggle.mockClear()
    fireEvent.click(screen.getByLabelText('Run actions'))
    expect(onToggle).not.toHaveBeenCalled()
  })

  it('starts the name with the batch when runs come from several; clicking it still opens the logs, hovering it says more', async () => {
    const onToggle = vi.fn()
    const night = { ...output, data: { batch: 'night' } }
    const origins = { batches: ['day', 'night'], databases: ['/db'], database_labels: new Map([['/db', 'db']]) }
    renderWithProviders(<RunOriginsContext value={origins}>
      <RunLogs id={7} output={night} project="p" commit={{ id: 'abc' }} expanded={false} onToggle={onToggle} />
    </RunOriginsContext>, { siteConfig: {} })
    const name = screen.getByText('scenes/indoor/sequence_7.mp4')
    expect(name.closest('.run-name')).toHaveTextContent('night › scenes/indoor/sequence_7.mp4')
    fireEvent.click(name)
    expect(onToggle).toHaveBeenCalledWith(7)
    // the same as hovering a run card's name
    fireEvent.mouseEnter(name.closest('.bp6-popover-target'))
    expect(await screen.findByText('Input path')).toBeInTheDocument()
    expect(screen.getByText('Batch & database in names')).toBeInTheDocument()
  })

  it('has the run actions in a menu', async () => {
    renderRun()
    fireEvent.click(screen.getByLabelText('Run actions'))
    expect(await screen.findByText('Redo')).toBeInTheDocument()
    expect(screen.getByText('Delete…')).toBeInTheDocument()
  })

  it('only shows how its configuration differs from the other runs listed', () => {
    const other = { ...output, extra_parameters: { lr: 0.2 } }
    renderRun({ shared: shared_configuration([output, other]) })
    expect(screen.getByText('lr=0.1')).toBeInTheDocument()
    expect(screen.queryByText(/denoise/)).toBeNull()
  })

  it('says how long the run took, and has what we know about it in its menu, with its Trends', async () => {
    renderRun({ expanded: true, output: { ...output, metrics: { compute_time: 125 }, created_date: '2026-09-01T10:00:00Z' }, commit: { id: 'abc', branch: 'main' } })
    expect(screen.getByTitle('Compute time')).toHaveTextContent('2min5s')
    fireEvent.click(screen.getByLabelText('Run actions'))
    const history = (await screen.findByTitle("See this input's results over time")).closest('a')
    expect(new URL(history.href, 'http://localhost').pathname).toBe('/p/trends/main')
    expect(screen.getByText('compute time')).toBeInTheDocument()
    expect(screen.getByText('Run info')).toBeInTheDocument()
    expect(screen.getByText('Redo')).toBeInTheDocument()
  })

  it('shows the full configuration with the logs', async () => {
    renderRun({ expanded: true })
    // on demand: the row says it already
    expect(screen.queryByText('base', { selector: '.bp6-tag *' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Configuration' }))
    expect(screen.getByText('base', { selector: '.bp6-tag *' })).toBeInTheDocument()
    expect(screen.getByLabelText('Download')).toHaveAttribute('href', '/s/out/7/log.txt')
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/s/out/7/log.dask.txt', expect.anything()))
    await screen.findByText('No log.txt')
    expect(screen.getByText('The run may have failed before it started, or its files were deleted.')).toBeInTheDocument()
  })

  it('looks again for log.lsf.txt while the run is pending: LSF jobs create it when they start', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let started = false
      vi.stubGlobal('fetch', vi.fn(async url => url === '/s/out/7/log.lsf.txt' && started
        ? new Response('', { status: 200 }) : new Response('Not Found', { status: 404 })))
      const lsf_looks = () => fetch.mock.calls.filter(([url]) => url === '/s/out/7/log.lsf.txt').length
      renderRun({ expanded: true, output: { ...output, is_pending: true } })
      await waitFor(() => expect(lsf_looks()).toBe(1))
      await act(() => vi.advanceTimersByTimeAsync(10000))
      await waitFor(() => expect(lsf_looks()).toBe(2))
      started = true
      await act(() => vi.advanceTimersByTimeAsync(10000))
      expect(await screen.findByText('log.lsf.txt')).toBeInTheDocument()
      // found: no more looks
      const looks = lsf_looks()
      await act(() => vi.advanceTimersByTimeAsync(30000))
      expect(lsf_looks()).toBe(looks)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the logs of the kubernetes runner when there are', async () => {
    vi.stubGlobal('fetch', vi.fn(async url => ['/s/out/7/log.k8s.txt', '/s/out/7/log.pending.txt'].includes(url)
      ? new Response('', { status: 200 }) : new Response('Not Found', { status: 404 })))
    renderRun({ expanded: true })
    expect(await screen.findByText('log.k8s.txt')).toBeInTheDocument()
    expect(screen.getByText('log.pending.txt')).toBeInTheDocument()
    expect(screen.queryByText('log.dask.txt')).not.toBeInTheDocument()
  })

  it('offers the logs of the earlier attempts of a run that was done again', async () => {
    renderRun({ expanded: true, output: { ...output, data: { attempt: 3, attempt_logs: [1, 2] } } })
    // the latest first, after the run's own log
    expect(screen.getAllByRole('radio').map(radio => radio.textContent)).toEqual(['log.txt', 'log.attempt2.txt', 'log.attempt1.txt'])
    fireEvent.click(screen.getByRole('radio', { name: 'log.attempt1.txt' }))
    await waitFor(() => expect(screen.getByLabelText('Download')).toHaveAttribute('href', '/s/out/7/log.attempt1.txt'))
  })

  it("offers the runners' logs of the earlier attempts", async () => {
    // e.g. LSF's job report of an attempt it killed because it used too much memory
    renderRun({ expanded: true, output: { ...output, data: { attempt: 2, attempt_logs: [1], attempt_log_files: ['log.attempt1.lsf.txt', 'log.attempt1.txt'] } } })
    expect(screen.getAllByRole('radio').map(radio => radio.textContent)).toEqual(['log.txt', 'log.attempt1.txt', 'log.attempt1.lsf.txt'])
  })

  it('says what the run used of its machine, and plots it', async () => {
    const series = JSON.stringify({ format: 'qaboard-series', version: 1, started_at: 0, series: { memory_mb: { points: 2, step: [0, 1], time: [0, 5], value: [100, 6963] } } })
    const fetch = vi.fn(async url => url === '/s/out/7/system.series.json' ? new Response(series, { status: 200 }) : new Response('Not Found', { status: 404 }))
    vi.stubGlobal('fetch', fetch)
    renderRun({ expanded: true, output: { ...output, data: { resources: { memory: { peak_mb: 6963 }, cpu: { mean_cores: 1 } } } } })
    expect(await screen.findByText('6.8 GiB peak memory · 1.0 core')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Plot' }))
    expect(await screen.findByRole('button', { name: 'Hide the plots' })).toHaveAttribute('aria-expanded', 'true')
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => String(url).endsWith('/system.series.json'))).toBe(true))
  })

  it('says when the output files of a run were deleted', async () => {
    renderRun({ expanded: true, output: { ...output, deleted: true } })
    expect(await screen.findByText("The run's output files were deleted.")).toBeInTheDocument()
  })

  it('copies the path of the output directory', async () => {
    const writeText = vi.fn(async () => {})
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    vi.stubGlobal('isSecureContext', true)
    try {
      const { onToggle } = renderRun({ output: { ...output, output_dir_url: '/s/out/7%20b%2311' } })
      fireEvent.click(screen.getByLabelText('Copy the path of the output directory'))
      expect(onToggle).not.toHaveBeenCalled()
      await waitFor(() => expect(writeText).toHaveBeenCalledWith('/out/7 b#11'))
      // in the toast (mocked in setupTests.js)
      await waitFor(() => expect(toaster.show).toHaveBeenCalled())
      render(toaster.show.mock.calls.at(-1)[0].message)
      expect(screen.getByText('/out/7 b#11')).toBeInTheDocument()
    } finally {
      delete navigator.clipboard
    }
  })

  it('has no run actions for the batch logs', () => {
    renderRun({ title: 'Batch logs', output: { ...output, output_type: 'batch', id: undefined } })
    expect(screen.getByText('Batch logs')).toBeInTheDocument()
    expect(screen.queryByLabelText('Run actions')).toBeNull()
    // the batch's section has them
    expect(screen.queryByLabelText('Open the output directory')).toBeNull()
    expect(screen.queryByText(/lr=0\.1/)).toBeNull()
  })
})
