/**
 * Tests for the file browser.
 * Run with: cd webapp && npm test -- files
 */
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { HotkeysProvider } from '@blueprintjs/core';
import copy from 'copy-to-clipboard';

import FileBrowser from '../FileBrowser';
import { navigateTo, signInUrl } from '../api';
import { setPathMappings } from '../../utils/paths';

vi.mock('copy-to-clipboard', () => ({ default: vi.fn(() => true) }))
vi.mock('../../toaster', () => ({ toaster: { show: vi.fn() } }))
// signing in leaves for the web app's sign-in page
vi.mock('../api', async importOriginal => ({ ...await importOriginal(), navigateTo: vi.fn() }))

const now = Date.now() / 1000
const LISTINGS = {
  '/algo/project/': [
    { name: 'outputs', type: 'directory', mtime: now - 3600, owner: 'alice', mode: 'drwxr-xr-x' },
    { name: 'frame10.png', type: 'file', size: 2048, mtime: now - 120, owner: 'bob', mode: '-rw-r--r--' },
    { name: 'frame2.png', type: 'file', size: 1000, mtime: now - 60, owner: 'bob', mode: '-rw-r--r--' },
    { name: '.qaboard', type: 'directory', mtime: now, owner: 'alice', mode: 'drwxr-xr-x' },
    { name: 'latest', type: 'directory', mtime: now, owner: 'alice', mode: 'drwxr-xr-x', link: 'outputs' },
  ],
  '/algo/project/outputs/': [
    { name: 'log.txt', type: 'file', size: 10, mtime: now, owner: 'alice', mode: '-rw-r--r--' },
  ],
  '/algo/': [
    { name: 'project', type: 'directory', mtime: now, owner: 'alice', mode: 'drwxr-xr-x' },
    { name: 'other', type: 'directory', mtime: now, owner: 'alice', mode: 'drwxr-xr-x' },
  ],
}

// The files nginx sends to pages' requests (users' HTML opened in a tab gets this page: QABOARD_FRAME_HTML)
const FILES = {
  '/algo/project/outputs/report.html': ['text/html', '<html><head><title>Report</title></head><body><h1>PSNR</h1><script>draw()</script></body></html>'],
  '/algo/project/outputs/drawing.svg': ['image/svg+xml', '<svg xmlns="http://www.w3.org/2000/svg"></svg>'],
  '/algo/project/outputs/results.xml': ['application/xml; charset=utf-8', '<testsuite name="unit"><testcase name="a"/></testsuite>'],
  '/algo/project/outputs/log.txt': ['text/plain', 'done'],
}

const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })

let server
const makeServer = () => {
  const state = { user: { is_authenticated: false }, restricted: new Set(), run: null, actions: [], files: [], config: { login_type: 'LOCAL', path_mappings: [], docs_root: '/' } }
  state.fetch = vi.fn(async (url, options = {}) => {
    if (url === '/api/v1/config') return json(state.config)
    if (url === '/api/v1/user/me/') return json(state.user)
    if (url.startsWith('/api/v1/agents')) return state.agents ? json(state.agents) : json({ error: 'no' }, 500)
    if (url === '/api/v1/user/auth/') {
      state.user = { is_authenticated: true, user_name: 'alice', full_name: 'Alice' }
      return json({ login_success: true })
    }
    if (url.startsWith('/api/v1/files/authorize')) {
      const path = decodeURIComponent(url.split('path=')[1])
      if (state.restricted.has(path) && !state.user.is_authenticated) return json({ error: 'Only some users can see the project secret. Log in to see these files.', reason: 'login' }, 401)
      return new Response(null, { status: 204 })
    }
    if (url.startsWith('/api/v1/files/run')) {
      const path = decodeURIComponent(url.split('path=')[1])
      const run = state.run && (path === state.run.folder || path.startsWith(`${state.run.folder}/`)) ? state.run : null
      return json({ run })
    }
    if (url.startsWith('/api/v1/output/')) {
      state.actions.push(`${options.method} ${url}`)
      if (!state.user.is_authenticated) return json({ error: 'You need to be logged-in to do this.' }, 401)
      if (url.startsWith('/api/v1/output/redo/')) state.run = { ...state.run, is_failed: false, is_pending: true }
      return json({ status: 'OK' })
    }
    if (url.startsWith('/s/') && options.headers?.Accept === 'application/json') {
      const path = decodeURIComponent(url.slice(2))
      if (state.restricted.has(path) && !state.user.is_authenticated) {
        // like nginx with auth_request: its error page, not the backend's JSON
        return new Response('<html></html>', { status: 401, headers: { 'Content-Type': 'text/html' } })
      }
      if (!LISTINGS[path]) return json({ error: `${path} is not a folder`, reason: 'not-found' }, 404)
      return json({ path, entries: LISTINGS[path], truncated: false })
    }
    if (url.startsWith('/s/')) {
      const path = decodeURIComponent(url.slice(2))
      if (state.restricted.has(path) && !state.user.is_authenticated)
        return new Response('<html></html>', { status: 401, headers: { 'Content-Type': 'text/html' } })
      state.files.push({ path, options })
      if (FILES[path]) return new Response(FILES[path][1], { headers: { 'Content-Type': FILES[path][0] } })
    }
    return new Response('Not Found', { status: 404 })
  })
  return state
}

const renderAt = url => {
  window.history.replaceState({}, '', url)
  return render(<HotkeysProvider><FileBrowser/></HotkeysProvider>)
}

const rowNames = () => screen.getAllByRole('row').slice(1).map(row => row.querySelector('.fb-name')?.textContent).filter(Boolean)

beforeEach(() => {
  server = makeServer()
  vi.stubGlobal('fetch', server.fetch)
  window.scrollTo = vi.fn()
  setPathMappings([])
})

afterEach(() => {
  vi.unstubAllGlobals()
  copy.mockClear()
  try { localStorage.clear() } catch { /* jsdom */ }
})


describe('FileBrowser', () => {
  it('lists folders first, in natural order, without hidden files', async () => {
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    expect(rowNames()).toEqual(['latest/→ outputs', 'outputs/', 'frame2.png', 'frame10.png'])
    expect(screen.getByText('1 hidden')).toBeInTheDocument()
    expect(screen.getByText(/2 folders · 2 files/)).toBeInTheDocument()
    expect(document.title).toBe('project · QA-Board')
    // links work without JavaScript, in new tabs...
    expect(screen.getByRole('link', { name: 'frame2.png' })).toHaveAttribute('href', '/s/algo/project/frame2.png')
    expect(screen.getByRole('link', { name: 'outputs/' })).toHaveAttribute('href', '/s/algo/project/outputs/')
  })

  it('shows hidden files', async () => {
    renderAt('/s/algo/project/')
    fireEvent.click(await screen.findByRole('button', { name: 'Show hidden files' }))
    expect(rowNames()).toContain('.qaboard/')
  })

  it('filters', async () => {
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    fireEvent.change(screen.getByLabelText('Filter'), { target: { value: '*.png' } })
    expect(rowNames()).toEqual(['frame2.png', 'frame10.png'])
    expect(screen.getByText('2 of 5')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Filter'), { target: { value: 'nothing' } })
    expect(screen.getByText('Nothing matches')).toBeInTheDocument()
  })

  it('sorts', async () => {
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    fireEvent.click(screen.getByRole('button', { name: 'Size' }))
    expect(rowNames().slice(2)).toEqual(['frame10.png', 'frame2.png'])
    expect(screen.getByRole('columnheader', { name: /Size/ })).toHaveAttribute('aria-sort', 'descending')
  })

  it('resizes the columns, and remembers their widths', async () => {
    const { unmount } = renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    const width = name => document.querySelector(`col.fb-col-${name}`).style.width
    const handle = name => screen.getByRole('separator', { name: `Width of the column ${name}` })
    // jsdom has no layout: the names are 500px wide, the other columns 100px
    const rects = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function () {
      return { width: this.matches('.fb-col-name') ? 500 : 100, top: 0, left: 0, right: 0, bottom: 0, height: 0 }
    })
    const drag = (name, dx) => {
      fireEvent.pointerDown(handle(name), { button: 0, clientX: 300 })
      fireEvent.pointerMove(handle(name), { clientX: 300 + dx })
      fireEvent.pointerUp(handle(name))
    }
    drag('Size', -50)
    expect(width('size')).toBe('150px')
    // the names keep some room, and columns can't disappear
    drag('Modified', -1000)
    expect(width('mtime')).toBe('504px')
    drag('Owner', 1000)
    expect(width('owner')).toBe('32px')
    // nor sorted, nor moved to the parent folder
    fireEvent.keyDown(handle('Size'), { key: 'ArrowLeft' })
    expect(width('size')).toBe('112px')
    expect(screen.getByRole('columnheader', { name: /Name/ })).toHaveAttribute('aria-sort', 'ascending')
    expect(screen.getByText('frame2.png')).toBeInTheDocument()

    unmount()
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    expect(width('mtime')).toBe('504px')
    fireEvent.doubleClick(handle('Modified'))
    expect(width('mtime')).toBe('')
    expect(width('size')).toBe('112px')
    rects.mockRestore()
  });

  it('navigates without reloading the page, and back', async () => {
    renderAt('/s/algo/project/')
    fireEvent.click(await screen.findByRole('link', { name: 'outputs/' }))
    await screen.findByText('log.txt')
    expect(window.location.pathname).toBe('/s/algo/project/outputs/')
    expect(screen.getByRole('navigation', { name: 'Path' })).toHaveTextContent('algoprojectoutputs')

    // breadcrumbs
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Path' })).getByRole('link', { name: 'algo' }))
    await screen.findByText('other/')
    // we select the folder we come from
    expect(screen.getByRole('row', { name: /project/ })).toHaveAttribute('aria-selected', 'true')

    window.history.back()
    await waitFor(() => expect(window.location.pathname).toBe('/s/algo/project/outputs/'))
    await screen.findByText('log.txt')
  })

  it('has keyboard shortcuts', async () => {
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    fireEvent.keyDown(document.body, { key: 'j' })
    fireEvent.keyDown(document.body, { key: 'j' })
    expect(screen.getByRole('row', { name: /^outputs/ })).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(document.body, { key: 'c' })
    expect(copy).toHaveBeenCalledWith('/algo/project/outputs', expect.anything())
    fireEvent.keyDown(document.body, { key: 'Enter' })
    await screen.findByText('log.txt')
    fireEvent.keyDown(document.body, { key: 'Backspace' })
    await screen.findByText('frame2.png')
    expect(window.location.pathname).toBe('/s/algo/project/')
    expect(screen.getByRole('row', { name: /^outputs/ })).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(document.body, { key: '/' })
    expect(screen.getByLabelText('Filter')).toHaveFocus()
  })

  it('copies Linux and Windows paths', async () => {
    server.config.path_mappings = [['\\\\netapp\\algo', '/algo']]
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    await screen.findAllByRole('button', { name: /Copy the Windows path of/ })
    fireEvent.click(screen.getByRole('button', { name: 'Copy the path of frame2.png' }))
    expect(copy).toHaveBeenLastCalledWith('/algo/project/frame2.png', expect.anything())
    fireEvent.click(screen.getByRole('button', { name: 'Copy the Windows path of frame2.png' }))
    expect(copy).toHaveBeenLastCalledWith('\\\\netapp\\algo\\project\\frame2.png', expect.anything())
    fireEvent.click(screen.getByRole('button', { name: 'Windows' }))
    expect(copy).toHaveBeenLastCalledWith('\\\\netapp\\algo\\project', expect.anything())
  })

  it('only offers Windows paths when the server knows them', async () => {
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    expect(screen.queryByRole('button', { name: /Copy the Windows path/ })).not.toBeInTheDocument()
  })

  it("copies links, not paths, where people don't open the server's folders", async () => {
    server.config.storage = { shared_folders: false, shared_paths: false }
    server.config.path_mappings = [['\\\\netapp\\algo', '/algo']]
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    await screen.findByRole('button', { name: 'Copy link' })
    expect(screen.queryByRole('button', { name: /Copy the (Windows )?path/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy path' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Windows' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy the link to frame2.png' }))
    expect(copy).toHaveBeenLastCalledWith(`${window.location.origin}/s/algo/project/frame2.png`, expect.anything())
    fireEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(copy).toHaveBeenLastCalledWith(`${window.location.origin}/s/algo/project/`, expect.anything())
    // "c" copies the selected folder's link, "w" nothing
    fireEvent.keyDown(document.body, { key: 'j' })
    fireEvent.keyDown(document.body, { key: 'c' })
    expect(copy).toHaveBeenLastCalledWith(`${window.location.origin}/s/algo/project/latest/`, expect.anything())
    copy.mockClear()
    fireEvent.keyDown(document.body, { key: 'w' })
    expect(copy).not.toHaveBeenCalled()

    // the path editor speaks of links, and goes to them
    fireEvent.click(screen.getByRole('button', { name: 'Paste a link' }))
    const input = screen.getByLabelText('Go to a path')
    expect(input).toHaveValue(`${window.location.origin}/s/algo/project/`)
    expect(input.getAttribute('placeholder')).not.toMatch(/mnt|\\/)
    fireEvent.change(input, { target: { value: `${window.location.origin}/s/algo/` } })
    fireEvent.submit(input.closest('form'))
    await screen.findByText('other/')
    expect(window.location.pathname).toBe('/s/algo/')
  })

  it('goes to pasted paths', async () => {
    server.config.path_mappings = [['\\\\netapp\\algo', '/algo']]
    renderAt('/s/algo/project/outputs/')
    await screen.findByText('log.txt')
    fireEvent.click(screen.getByRole('button', { name: 'Type or paste a path' }))
    const input = screen.getByLabelText('Go to a path')
    expect(input).toHaveValue('/algo/project/outputs')
    fireEvent.change(input, { target: { value: '\\\\netapp\\algo\\project' } })
    fireEvent.submit(input.closest('form'))
    await screen.findByText('frame2.png')
    expect(window.location.pathname).toBe('/s/algo/project/')
  })

  it('explains missing folders', async () => {
    renderAt('/s/algo/missing/')
    expect(await screen.findByText('Could not find this folder')).toBeInTheDocument()
    // servers that hide private projects answer the same for their folders: signed out, it may be one
    expect(screen.getByText("If it belongs to a private project, sign in to see it.")).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Sign in' }).at(-1))
    expect(navigateTo).toHaveBeenLastCalledWith('/login?next=%2Fs%2Falgo%2Fmissing%2F')
    // the toolbar has the same button
    fireEvent.click(screen.getAllByRole('button', { name: 'Parent folder' }).at(-1))
    await screen.findByText('other/')
  })

  it('explains missing folders to signed-in users', async () => {
    server.user = { is_authenticated: true, user_name: 'alice' }
    renderAt('/s/algo/missing/')
    expect(await screen.findByText('Could not find this folder')).toBeInTheDocument()
    expect(screen.queryByText("If it belongs to a private project, sign in to see it.")).not.toBeInTheDocument()
  })

  it('asks users to log in for restricted folders', async () => {
    server.restricted.add('/algo/project/')
    renderAt('/s/algo/project/')
    expect(await screen.findByText('Sign in to see these files')).toBeInTheDocument()
    // the server's message, without what the button says
    expect(screen.getByText('Only some users can see the project secret.')).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Sign in' }).at(-1))
    // the sign-in page (single sign-on or a password), then back here
    expect(navigateTo).toHaveBeenLastCalledWith('/login?next=%2Fs%2Falgo%2Fproject%2F')
  })

  it('comes back to the file and its query after signing in', () => {
    expect(signInUrl({ pathname: '/s/algo/a b.png', search: '?view=nginx' })).toBe('/login?next=%2Fs%2Falgo%2Fa+b.png%3Fview%3Dnginx')
    expect(new URLSearchParams(signInUrl({ pathname: '/s/algo/x.png' }).split('?')[1]).get('next')).toBe('/s/algo/x.png')
  })

  it('explains why nginx refused to send a file', async () => {
    server.restricted.add('/algo/project/secret.txt')
    renderAt('/s/algo/project/secret.txt')
    expect(await screen.findByText('Sign in to see these files')).toBeInTheDocument()
  })

  it('renders only the visible rows of huge folders', async () => {
    LISTINGS['/algo/huge/'] = Array.from({ length: 5000 }, (_, i) => ({ name: `frame${i}.png`, type: 'file', size: i, mtime: now }))
    renderAt('/s/algo/huge/')
    await screen.findByText('frame0.png')
    const rows = screen.getAllByRole('row').length
    expect(rows).toBeLessThan(200)
    expect(screen.getByText(/5,000 files/)).toBeInTheDocument()
    // the filter still sees everything
    fireEvent.change(screen.getByLabelText('Filter'), { target: { value: 'frame4999.png' } })
    expect(rowNames()).toEqual(['frame4999.png'])
    await act(async () => {})
  })
})


describe('runs', () => {
  const RUN = {
    id: 42, folder: '/algo/project/outputs', is_failed: true, is_pending: false, is_running: false, deleted: false,
    input: 'recordings/a.raw', batch: 'tuning', platform: 'linux', user: 'bob', configurations: ['base'],
    project: 'group/project', commit: 'abc', url: '/group/project/commit/abc?batch=tuning&filter=recordings%2Fa.raw&selected_views=logs',
  }
  const signedIn = () => { server.user = { is_authenticated: true, user_name: 'alice' } }

  it("shows the run of the folder, with a link to its results", async () => {
    server.run = RUN
    renderAt('/s/algo/project/outputs/')
    const bar = await screen.findByRole('region', { name: 'Run' })
    expect(within(bar).getByText('Failed')).toBeTruthy()
    expect(within(bar).getByText('recordings/a.raw')).toBeTruthy()
    expect(within(bar).getByText('Results').closest('a').getAttribute('href')).toBe(RUN.url)
  })

  it("says when the run misses its targets", async () => {
    server.run = { ...RUN, is_failed: false, missed: [{ reason: 'too dark' }] }
    renderAt('/s/algo/project/outputs/')
    const bar = await screen.findByRole('region', { name: 'Run' })
    expect(within(bar).getByText('Misses its targets')).toBeTruthy()
    expect(within(bar).queryByText('Done')).toBeNull()
  })

  it("doesn't show a run for other folders", async () => {
    server.run = RUN
    renderAt('/s/algo/project/')
    await screen.findByText('frame2.png')
    expect(screen.queryByRole('region', { name: 'Run' })).toBeNull()
  })

  it('redoes the run after a confirmation', async () => {
    server.run = RUN
    signedIn()
    renderAt('/s/algo/project/outputs/')
    const bar = await screen.findByRole('region', { name: 'Run' })
    fireEvent.click(within(bar).getByRole('button', { name: /Redo/ }))
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Redo' }))
    await waitFor(() => expect(server.actions).toEqual(['POST /api/v1/output/redo/42/']))
    await waitFor(() => expect(within(bar).getByText('Pending')).toBeTruthy())
  })

  describe('when the server starts no batches', () => {
    const no_runner = { start: 'no_runner', redo: 'no_runner' }
    const agent = { name: 'bench', online: true }
    const redo = async () => within(await screen.findByRole('region', { name: 'Run' })).getByRole('button', { name: /Redo/ })
    const asked = () => server.fetch.mock.calls.map(([url]) => url).filter(url => url.startsWith('/api/v1/agents'))
    beforeEach(() => {
      server.run = RUN
      server.config = { ...server.config, batches: no_runner }
      signedIn()
    })

    it("grays out Redo and says why, without agents of the project", async () => {
      server.agents = { enabled: true, exclusive: true, agents: [] }
      renderAt('/s/algo/project/outputs/')
      await waitFor(async () => expect(await redo()).toHaveAttribute('aria-disabled', 'true'))
      fireEvent.mouseEnter((await redo()).parentElement)
      expect(await screen.findByText("This QA-Board server doesn't redo runs itself, and no agent runs this project's.")).toBeInTheDocument()
      fireEvent.click(await redo())
      expect(screen.queryByRole('alertdialog')).toBeNull()
      expect(asked()).toEqual(['/api/v1/agents?project=group%2Fproject'])
      // what else people do with the run stays
      expect(screen.getByRole('button', { name: /Delete/ })).toBeEnabled()
    })

    it("follows the project's agents when people refresh", async () => {
      server.agents = { enabled: true, exclusive: true, agents: [{ ...agent, online: false }] }
      renderAt('/s/algo/project/outputs/')
      await waitFor(async () => expect(await redo()).toHaveAttribute('aria-disabled', 'true'))
      server.agents = { enabled: true, exclusive: true, agents: [agent] }
      fireEvent.click(screen.getByRole('button', { name: /Refresh/ }))
      await waitFor(async () => expect(await redo()).not.toHaveAttribute('aria-disabled', 'true'))
    })

    it("leaves it to the server when the agents aren't known", async () => {
      server.agents = null
      renderAt('/s/algo/project/outputs/')
      await waitFor(() => expect(asked()).toHaveLength(1))
      expect(await redo()).toBeEnabled()
      expect(await redo()).not.toHaveAttribute('aria-disabled', 'true')
    })

    it("grays it out for LSF without its bridge, without asking for agents", async () => {
      server.config = { ...server.config, batches: { start: null, redo: 'no_lsf_bridge' } }
      renderAt('/s/algo/project/outputs/')
      await waitFor(async () => expect(await redo()).toHaveAttribute('aria-disabled', 'true'))
      expect(asked()).toEqual([])
    })
  })

  it('deletes only the files if asked', async () => {
    server.run = RUN
    signedIn()
    renderAt('/s/algo/project/outputs/')
    const bar = await screen.findByRole('region', { name: 'Run' })
    fireEvent.click(within(bar).getByRole('button', { name: /Delete/ }))
    fireEvent.click(await screen.findByLabelText(/Only delete its files/))
    fireEvent.click(screen.getByRole('button', { name: 'Delete its files' }))
    await waitFor(() => expect(server.actions).toEqual(['DELETE /api/v1/output/42/?soft=true']))
  })

  it('asks to log in before changing runs', async () => {
    server.run = RUN
    renderAt('/s/algo/project/outputs/')
    const bar = await screen.findByRole('region', { name: 'Run' })
    fireEvent.click(within(bar).getByRole('button', { name: /Redo/ }))
    await waitFor(() => expect(navigateTo).toHaveBeenCalledWith('/login?next=%2Fs%2Falgo%2Fproject%2Foutputs%2F'))
    expect(server.actions).toEqual([])
  })
})


describe("users' HTML opened in a tab", () => {
  const RUN = {
    id: 42, folder: '/algo/project/outputs', is_failed: false, is_pending: false, is_running: false, deleted: false,
    input: 'recordings/a.raw', batch: 'default', platform: 'linux', user: 'bob', sent_by: 'bob', configurations: ['base'],
    project: 'group/project', commit: 'abc', url: '/group/project/commit/abc?filter=recordings%2Fa.raw&selected_views=logs',
  }

  it('shows the file in a sandboxed frame, under a header that says whose it is', async () => {
    server.run = RUN
    renderAt('/s/algo/project/outputs/report.html')
    const header = await screen.findByRole('region', { name: 'About this file' })
    expect(within(header).getByRole('note').textContent).toBe(
      "A file uploaded to group/project by bob, hosted by QA-Board. QA-Board didn't write it: don't type passwords or personal details in it.")
    expect(within(header).getByText('Results').closest('a').getAttribute('href')).toBe(RUN.url)
    expect(within(header).getByText('Folder').closest('a').getAttribute('href')).toBe('/s/algo/project/outputs/')
    expect(within(header).getByText('Download').closest('a').getAttribute('href')).toBe('/s/algo/project/outputs/report.html?download')
    // no link to report it until admins say where
    expect(within(header).queryByText('Report')).toBeNull()
    const frame = screen.getByTitle('report.html')
    // its scripts run in an origin of their own, like in the run cards
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
    expect(frame.getAttribute('sandbox')).toContain('allow-scripts')
    expect(frame.getAttribute('srcdoc')).toContain('<base href="http://localhost:3000/s/algo/project/outputs/" target="_blank">')
    expect(frame.getAttribute('srcdoc')).toContain('<h1>PSNR</h1>')
    // the file, not this page from the browser's cache
    expect(server.files.find(f => f.path === '/algo/project/outputs/report.html').options.cache).toBe('no-store')
    // the last crumb is the file: not a link to a folder of its name
    expect(within(screen.getByRole('navigation', { name: 'Path' })).getByText('report.html').closest('a')).toBeNull()
  })

  it('says when the run was sent without a token, and offers to report the file', async () => {
    server.run = { ...RUN, sent_by: null }
    server.config = { ...server.config, report_url: 'mailto:admins@example.com' }
    renderAt('/s/algo/project/outputs/report.html')
    const header = await screen.findByRole('region', { name: 'About this file' })
    await within(header).findByText('Report')
    expect(within(header).getByRole('note').textContent).toContain('by bob (unverified)')
    const report = new URL(within(header).getByText('Report').closest('a').getAttribute('href'))
    expect(report.pathname).toBe('admins@example.com')
    expect(report.searchParams.get('body')).toContain('http://localhost:3000/s/algo/project/outputs/report.html')
  })

  it('shows SVG files as images, and XML files as text', async () => {
    renderAt('/s/algo/project/outputs/drawing.svg')
    const image = await screen.findByAltText('drawing.svg')
    expect(image.getAttribute('src')).toBe('/s/algo/project/outputs/drawing.svg')
    // files outside a run
    expect(screen.getByRole('note').textContent).toContain("A file one of QA-Board's users stored on it.")
    renderAt('/s/algo/project/outputs/results.xml')
    expect(await screen.findByText('<testsuite name="unit"><testcase name="a"/></testsuite>')).toBeInTheDocument()
  })

  it('explains files it can\'t show', async () => {
    renderAt('/s/algo/project/outputs/missing.html')
    expect(await screen.findByText('Could not find missing.html')).toBeInTheDocument()
  })

  it('downloads files rather than opening them', async () => {
    renderAt('/s/algo/project/outputs/')
    await screen.findByText('log.txt')
    expect(screen.getByLabelText('Download log.txt').getAttribute('href')).toBe('/s/algo/project/outputs/log.txt?download')
  })
})
