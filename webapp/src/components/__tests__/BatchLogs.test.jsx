/**
 * Tests for the logs of a batch: where the logs of the commands that started it are.
 * Run with: cd webapp && npm test -- BatchLogs
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { setupIntersectionMocking, resetIntersectionMocking } from 'react-intersection-observer/test-utils';

import { MemoryRouter } from 'react-router';
import { renderWithProviders as renderBase } from '../../test-utils';
import { BatchLogs, commandLogs } from '../BatchLogs';


// who sent the runs links to their page
const renderWithProviders = (ui, options) => renderBase(<MemoryRouter>{ui}</MemoryRouter>, options)

const created_at = '2026-10-10T10:00:00'
const commands = {
  'c1000000-ci': { command_created_at_datetime: created_at, argv: ['qa', 'batch', 'ci'], user: 'gitlab', job_url: 'https://gitlab.example.com/job/1', share: false },
  'c2000000-terminal': { command_created_at_datetime: '2026-10-11T10:00:00', argv: ['qa', '--share', 'batch', 'nightly'], user: 'alice', share: true, runner: 'dask' },
}
const makeBatch = (data = {}) => ({
  id: 1,
  label: 'default',
  batch_dir_url: '/s/b',
  data: { commands, ...data },
  // the batch has runs, but none matches the filters
  outputs: { 1: { id: 1 } },
  filtered: { outputs: [] },
})

let files = {}
beforeEach(() => {
  setupIntersectionMocking(vi.fn)
  files = {}
  vi.stubGlobal('fetch', vi.fn(async url => {
    if (!(url in files)) return new Response('Not Found', { status: 404 })
    const bytes = new TextEncoder().encode(files[url])
    return new Response(bytes, { status: 206, headers: { 'Content-Range': `bytes 0-${bytes.byteLength - 1}/${bytes.byteLength}` } })
  }))
})

afterEach(() => {
  delete Element.prototype.scrollIntoView
  resetIntersectionMocking()
  vi.unstubAllGlobals()
})

const renderLogs = batch => renderWithProviders(<BatchLogs batch={batch} project="p" commit={{ id: 'abc' }} />)


describe('commandLogs', () => {
  it('knows where the logs of qa batch are', () => {
    expect(commandLogs('a', { job_url: 'https://ci/1' })).toBe('ci')
    expect(commandLogs('a', {}, { submission_ids: new Set(['a']) })).toBe('qaboard')
    expect(commandLogs('a', { share: true, log: 'qa-batch-logs/20261011-100000-c4000000/log.txt' }, { has_batch_log: true })).toBe('saved')
    // anyone can save commands: we only follow the paths qa batch saves logs to
    expect(commandLogs('a', { share: true, log: '../../../api/v1/user/me/' })).toBe('terminal')
    expect(commandLogs('a', { share: true, log: 'qa-batch-logs/../../../api/v1/x/log.txt' })).toBe('terminal')
    expect(commandLogs('a', { share: false }, { has_batch_log: true })).toBe('batch-log')
    expect(commandLogs('a', { share: true }, { has_batch_log: true })).toBe('terminal')
    expect(commandLogs('a', { share: false })).toBe('unknown')
  })
})


describe('BatchLogs', () => {
  it('says where the logs of each command are', async () => {
    renderLogs(makeBatch())
    expect(screen.getByRole('heading', { name: 'Commands' })).toBeInTheDocument()
    expect(screen.getByLabelText('Open the batch directory')).toHaveAttribute('href', '/s/b/')
    expect(screen.getByLabelText('Copy the path of the batch directory')).toBeInTheDocument()
    // the latest command, the older ones a click away
    expect(screen.queryByText('Logs in the CI job')).toBeNull()
    fireEvent.click(screen.getByText('Show 1 older command'))
    expect(screen.getByText('Logs in the CI job').closest('a')).toHaveAttribute('href', 'https://gitlab.example.com/job/1')
    expect(screen.getByText('Logs not saved')).toBeInTheDocument()
    expect(screen.getByText("Dask workers' logs").closest('a')).toHaveAttribute('href', '/s/b/dask/c2000000/')
    // the most recent first
    const texts = [...document.querySelectorAll('code.bp6-monospace-text')].map(code => code.textContent)
    expect(texts).toEqual(['qa --share batch nightly', 'qa batch ci'])
    // there is no log.txt in the batch directory
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/s/b/log.txt', expect.anything()))
    expect(screen.queryByText('Batch logs')).toBeNull()
  })

  it('shows the log.txt of batches started from QA-Board before 2026-10', async () => {
    files['/s/b/log.txt'] = 'starting the tuning\n'
    renderLogs(makeBatch({ commands: { 'c3000000-tuning': { command_created_at_datetime: created_at, argv: ['qa', 'optimize'], share: false } } }))
    await screen.findByText('Batch logs')
    fireEvent.click(screen.getByText('Show its logs'))
    expect(await screen.findByText('starting the tuning')).toBeInTheDocument()
  })

  it('shows the commands started from QA-Board once, with their logs', async () => {
    const id = 'abcdef12-0000'
    files['/s/b/qaboard-batches/1/log.txt'] = '+ qa batch\n[qaboard] qa batch exited with code 0\n'
    const submission = { id, created_at: '2026-10-12T08:00:00Z', user: 'alice', runner: 'local', command: 'qa batch --batch nightly', status: 'done', log_dir_url: '/s/b/qaboard-batches/1' }
    renderLogs(makeBatch({
      commands: { [id]: { command_created_at_datetime: created_at, argv: ['qa', 'batch', '--batch', 'nightly'], share: false } },
      submissions: { [id]: submission },
    }))
    // the command QA-Board started is its submission
    expect(screen.getAllByText('qa batch').length).toBe(1)
    expect(screen.getByText(/from QA-Board · by alice/)).toBeInTheDocument()
    expect(screen.getByLabelText("Open the folder with qa batch's script and logs")).toHaveAttribute('href', '/s/b/qaboard-batches/1/')
    expect(screen.queryByText('[qaboard] qa batch exited with code 0')).toBeNull()
    fireEvent.click(screen.getAllByLabelText('Show the logs')[0])
    await screen.findByText('[qaboard] qa batch exited with code 0')
  })

  it('shows what ran, and how to run it again', async () => {
    const yaml = '# The batches this command ran\nnightly:\n  inputs: [a]\n'
    const command = {
      command_created_at_datetime: created_at, argv: ['/venv/bin/qa', '--share', 'batch', '--batches-file', 'qa/b.yaml', 'nightly'], user: 'alice', share: true,
      batches_snapshot: { yaml, batches: ['nightly'], aliases: [], files: ['qa/b.yaml'], inputs: [], names: ['nightly'], reproduce: ['qa', '--share', 'batch', '--batches-file', 'batches.yaml', 'nightly'] },
    }
    renderWithProviders(<BatchLogs batch={{ ...makeBatch({ commands: { c5: command } }), label: 'night' }} project="p" commit={{ id: 'abc', hexsha: 'abcdef1234567', batches: { night: {} } }} />)
    // what people typed, from QA-Board's file
    expect(screen.getByText('qa --share batch --batches-file qa/b.yaml nightly')).toBeInTheDocument()
    expect(screen.getByText(/from qa\/b\.yaml/)).toBeInTheDocument()
    fireEvent.click(screen.getByText('Run again…'))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByLabelText('The batches as they ran')).toHaveTextContent('nightly:')
    expect(within(dialog).getByText('qa --share batch --batches-file batches.night.yaml nightly')).toBeInTheDocument()
    expect(within(dialog).getByText('qa --label night-again batch --commit abcdef1234 --batches-file batches.night.yaml nightly')).toBeInTheDocument()
  })

  it('says which batch files the batches started from QA-Board come from', async () => {
    const one = { id: 's1', created_at: '2026-10-12T08:00:00Z', user: 'alice', runner: 'local', command: 'qa batch --batch nightly', status: 'done', log_dir_url: '/s/b/qaboard-batches/1',
      definitions: [{ name: 'nightly', files: ['qa/batches.yaml', 'alice.yml'] }] }
    const two = { ...one, id: 's2', created_at: '2026-10-11T08:00:00Z', log_dir_url: '/s/b/qaboard-batches/2', definitions: [{ name: 'ci', files: ['qa/batches.yaml'] }] }
    // recorded before the server said where the files come from: alice.yml is alice's private file
    renderWithProviders(<BatchLogs
      batch={makeBatch({ submissions: { s1: one, s2: two } })}
      project="p"
      commit={{ id: 'abc' }}
      available_tests_files={{ gr: 'extra-batches', usr: 'alice' }}
      repo_file_url={path => `https://git/p/blob/abc/${path}`}
    />)
    expect(screen.getByText(/from 2 batch files/)).toBeInTheDocument()
    fireEvent.click(screen.getByText(/^Show \d+ older command/))
    expect(screen.getByText(/from qa\/batches\.yaml/)).toBeInTheDocument()
    fireEvent.click(screen.getAllByLabelText('Show the logs')[0])
    const defined = await screen.findByLabelText('Where the batch is defined')
    expect(defined).toHaveTextContent('Defined in qa/batches.yaml and Your private batches')
    expect(defined).toHaveTextContent('your private batches override nightly')
    expect(within(defined).getByRole('link')).toHaveAttribute('href', 'https://git/p/blob/abc/qa/batches.yaml')
  })

  it('shows the logs of older submissions, hidden by default', async () => {
    const submissions = Object.fromEntries([1, 2, 3, 4, 5, 6].map(day => [`s${day}`, {
      id: `s${day}`, created_at: `2026-10-0${day}T08:00:00Z`, runner: 'local', command: `qa batch ${day}`, status: 'done', log_dir_url: `/s/b/qaboard-batches/${day}`,
    }]))
    files['/s/b/qaboard-batches/1/log.txt'] = 'the oldest\n'
    renderLogs(makeBatch({ commands: { s1: { command_created_at_datetime: created_at, argv: ['qa', 'batch', '1'], share: false } }, submissions }))
    // the most recent is shown (s1 is both a submission and a command)
    expect(screen.getByText('Show 5 older commands')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Show 5 older commands'))
    fireEvent.click(screen.getAllByLabelText('Show the logs').at(-1))
    expect(await screen.findByText('the oldest')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Show less'))
    expect(screen.queryByText('the oldest')).toBeNull()
  })

  it('shows the logs that qa batch saved', async () => {
    const log = 'qa-batch-logs/20261011-100000-c4000000/log.txt'
    files[`/s/b/${log}`] = 'starting 3 runs\n'
    renderLogs(makeBatch({ commands: { 'c4000000-saved': { command_created_at_datetime: created_at, argv: ['qa', '--share', 'batch', 'nightly'], share: true, log } } }))
    expect(screen.queryByText('starting 3 runs')).toBeNull()
    fireEvent.click(screen.getByText('Show its logs'))
    expect(await screen.findByText('starting 3 runs')).toBeInTheDocument()
    // the batch's runs are done
    expect(screen.queryByText('Live')).toBeNull()
    fireEvent.click(screen.getByText('Hide its logs'))
    await waitFor(() => expect(screen.queryByText('starting 3 runs')).toBeNull())
  })

  it('follows the logs of the latest command while runs are pending', async () => {
    const log = 'qa-batch-logs/20261011-100000-c4000000/log.txt'
    files[`/s/b/${log}`] = 'waiting for 3 runs\n'
    renderLogs({
      ...makeBatch({ commands: { 'c4000000-saved': { command_created_at_datetime: created_at, argv: ['qa', 'batch'], share: true, log } } }),
      outputs: { 1: { id: 1, is_pending: true } },
    })
    fireEvent.click(screen.getByText('Show its logs'))
    expect(await screen.findByText('waiting for 3 runs')).toBeInTheDocument()
    expect(screen.getByText('Live')).toBeInTheDocument()
  })

  it('filters the runs by status', () => {
    const run = (id, status = {}) => ({ id, output_type: 'slam', platform: 'linux', configurations: [], extra_parameters: {}, data: {}, output_dir_url: `/s/out/${id}`, test_input_path: `${id}.mp4`, test_input_metadata: { label: `Run ${id}` }, ...status })
    const runs = [run(1), run(2, { is_failed: true }), run(3, { is_pending: true }), run(4, { is_running: true }), run(5, { is_failed: true, is_pending: true })]
    const outputs = Object.fromEntries(runs.map(output => [output.id, output]))
    renderLogs({ ...makeBatch(), outputs, filtered: { outputs: [1, 2, 3, 4, 5] } })
    fireEvent.click(screen.getByRole('radio', { name: 'Successful · 1' }))
    expect(screen.getByText('Run 1')).toBeInTheDocument()
    ;[2, 3, 4, 5].forEach(id => expect(screen.queryByText(`Run ${id}`)).toBeNull())
    fireEvent.click(screen.getByRole('radio', { name: 'Failed · 2' }))
    expect(screen.getByText('Run 2')).toBeInTheDocument()
    expect(screen.getByText('Run 5')).toBeInTheDocument()
    expect(screen.queryByText('Run 1')).toBeNull()
  })

  it('finds the runs that miss their targets, among those that worked', () => {
    const run = (id, status = {}) => ({ id, output_type: 'slam', platform: 'linux', configurations: [], extra_parameters: {}, data: {}, output_dir_url: `/s/out/${id}`, test_input_path: `${id}.mp4`, test_input_metadata: { label: `Run ${id}` }, ...status })
    const missed = [{ reason: 'too dark' }]
    const outputs = { 1: run(1), 2: run(2, { missed }), 3: run(3, { is_failed: true, missed }) }
    renderLogs({ ...makeBatch(), outputs, filtered: { outputs: [1, 2, 3] } })
    expect(screen.getByRole('radio', { name: 'Successful · 2' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'Missed · 1' }))
    expect(screen.getByText('Run 2')).toBeInTheDocument()
    ;[1, 3].forEach(id => expect(screen.queryByText(`Run ${id}`)).toBeNull())
  })

  it('has no filter for missed targets when no run misses them', () => {
    renderLogs({ ...makeBatch(), outputs: { 1: { id: 1, test_input_path: '1.mp4', configurations: [], extra_parameters: {} } }, filtered: { outputs: [1] } })
    expect(screen.queryByRole('radio', { name: /Missed/ })).toBeNull()
  })

  it('can only show successful runs when there are some', () => {
    renderLogs({ ...makeBatch(), outputs: { 1: { id: 1, is_failed: true, test_input_path: '1.mp4', configurations: [], extra_parameters: {} } }, filtered: { outputs: [1] } })
    expect(screen.getByRole('radio', { name: 'Successful · 0' })).toBeDisabled()
  })

  it('says when no command was saved', async () => {
    renderLogs(makeBatch({ commands: {} }))
    expect(await screen.findByText(/command was saved for this batch/)).toBeInTheDocument()
  })
})
