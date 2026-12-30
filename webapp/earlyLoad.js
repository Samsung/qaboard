// What a page needs next is asked for as soon as index.html arrives, while the app's code downloads and starts. Else
// each waits for the one before: the app, then the page's code, and the commit (the slowest request, for big ones).
// index.html runs load_early() in its <head>, with the files of the pages below, known once they are built. It only
// adds hints (<link rel="preload">): when one is wrong or fails, the app asks as usual.
// Not with `npm start`: the pages have no files of their own, and Vite compiles the app for seconds.

// The pages opened most from links, by the module src/routing/routes.js loads for them
const PAGES = { project: 'src/runs/ProjectHome.jsx', commits: 'src/commitLists/CiCommitList.jsx', commit: 'src/commitPage/CiCommitResults.jsx' }

// Runs in index.html, before the app: its source is written there, so it uses nothing from this module.
// A hint must match the request it stands for, else browsers download twice: the URLs are exactly those the app
// asks (siteConfigQuery, userQuery, projectQuery, anyBatchQuery and commitQuery in src/api/queries.js), and `crossOrigin` is how Vite and fetch() ask.
// Checked by src/__tests__/earlyLoad.test.js, and in browsers by e2e/early-load.spec.js
export function load_early(files, { pathname, search } = window.location, { vendor } = window.navigator) {
  const hint = attributes => document.head.append(Object.assign(document.createElement('link'), attributes))
  const [, listed, listed_page, id] = /^\/(.+?)\/(commits?)(?:\/(.*))?$/.exec(pathname) ?? []
  // a project's home, /<project>: not the app's pages, people's, nor the projects' other pages (src/routing/route_paths.js). Those
  // of groups look the same: the app asks for the project too, to know
  const home = /^\/(?!(?:settings|admin|storage|activity|login|setup|verify-email|signup|reset-password|device|oauth|projects|~[^/]*|%7E[^/]*)(?:\/|$))(.+?)\/*$/i.exec(pathname)?.[1]
  const is_home = !listed_page && home && !/\/(committer|dashboard|trends|history|milestone|admin|access|inputs|annotations|collections|runs)(\/|$)/.test(home)
  const page = listed_page ?? (is_home ? 'project' : undefined), project = listed ?? home
  if (!page) return
  for (const href of files[page] ?? [])
    hint(href.endsWith('.css') ? { rel: 'preload', as: 'style', crossOrigin: 'anonymous', href } : { rel: 'modulepreload', href })
  // WebKit (Safari, and every browser on iPhones) never gives fetch() what was preloaded: it asks for the commits twice
  if (vendor?.startsWith('Apple')) return
  const project_id = decodeURIComponent(project)
  const project_query = new URLSearchParams({ project: project_id })
  const ask = href => hint({ rel: 'preload', as: 'fetch', crossOrigin: 'anonymous', href })
  // the pages wait for them: which buttons the server offers, the metrics' names, the visualizations
  ask('/api/v1/config')
  ask(`/api/v1/project?${project_query}`)
  const query = new URLSearchParams(search)
  if (page !== 'commit') {
    // lists wait to know whose commits to show
    ask('/api/v1/user/me/')
    if (id) return // a branch's: everyone's
    // and, unless the link or people's preferences say it, whether they ran something there: to show batches or commits
    // (useListView in src/commitLists/commitsList.js), with the CI's or not (useHideCi). Signed out, the server says no at once
    let prefs = {}
    try { prefs = JSON.parse(localStorage.getItem('qaboard-prefs') ?? '{}').state ?? {} } catch { /* the defaults */ }
    const ran = filters => ask(`/api/v1/batches?${new URLSearchParams({ project: project_id, scope: 'mine', ...filters, limit: 1, offset: 0, with_deleted: true })}`)
    if (!prefs.listView && !['batches', 'commits'].includes(query.get('view'))) ran({})
    if (prefs.listHideCi?.[project_id] === undefined && !/^([01]|true|false)$/.test(query.get('hide_ci'))) ran({ origin: 'webapp,local' })
    return
  }
  // comparisons between projects are rare: the app asks for them
  if (query.has('new_project') || query.has('ref_project')) return
  // by their hash only: branches and tags are written in several ways
  for (const commit of new Set([id, query.get('reference')]))
    if (/^[0-9a-f]+$/.test(commit ?? ''))
      ask(`/api/v1/commit/${commit}?${project_query}`)
  // the page waits for its reference too: without one in the link, the latest of the reference branch (`?reference=`: none)
  if (!query.has('reference')) ask(`/api/v1/commit/?${project_query}`)
}

/** The files to load for a page's module, without those index.html loads already */
export const page_files = (bundle, module, loaded) => {
  const chunks = Object.values(bundle).filter(file => file.type === 'chunk')
  const files = new Set()
  const add = chunk => {
    if (!chunk || files.has(chunk.fileName) || loaded.includes(chunk.fileName)) return
    files.add(chunk.fileName)
    chunk.viteMetadata?.importedCss?.forEach(css => files.add(css))
    chunk.imports.forEach(name => add(bundle[name]))
  }
  const page = chunks.find(chunk => chunk.facadeModuleId?.replaceAll('\\', '/').endsWith(`/${module}`))
  if (!page) throw new Error(`No file for ${module}: is it still a page loaded on demand? (earlyLoad.js)`)
  add(page)
  return [...files].map(file => `/${file}`)
}

export const earlyLoad = () => ({
  name: 'qaboard-early-load',
  apply: 'build',
  transformIndexHtml: {
    order: 'post',
    handler: (html, { path, bundle }) => {
      if (path !== '/index.html') return
      const loaded = Object.keys(bundle).filter(file => html.includes(`/${file}"`))
      const files = Object.fromEntries(Object.entries(PAGES).map(([page, module]) => [page, page_files(bundle, module, loaded)]))
      // before the app's files: after its stylesheets, browsers wait for them to run a script, and the hints for a round trip
      const script = `<script>(${load_early})(${JSON.stringify(files)})</script>\n    `
      const first = html.search(/<(script[^>]* src=|link rel="(modulepreload|stylesheet)")/)
      if (first === -1) throw new Error('No file of the app in index.html (earlyLoad.js)')
      return html.slice(0, first) + script + html.slice(first)
    },
  },
})
