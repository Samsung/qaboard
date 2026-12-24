// What a page needs next is asked for as soon as index.html arrives, while the app's code downloads and starts. Else
// each waits for the one before: the app, then the page's code, and the commit (the slowest request, for big ones).
// index.html runs load_early() in its <head>, with the files of the pages below, known once they are built. It only
// adds hints (<link rel="preload">): when one is wrong or fails, the app asks as usual.
// Not with `npm start`: the pages have no files of their own, and Vite compiles the app for seconds.

// The pages opened most from links, by the module src/routes.js loads for them
const PAGES = { commits: 'src/CiCommitList.jsx', commit: 'src/CiCommitResults.jsx' }

// Runs in index.html, before the app: its source is written there, so it uses nothing from this module.
// A hint must match the request it stands for, else browsers download twice: the commits' URLs are exactly those the app
// asks (commitQuery in src/api/queries.js), and `crossOrigin` is how Vite and fetch() ask.
// Checked by src/__tests__/earlyLoad.test.js, and in Chromium by e2e/early-load.spec.js
export function load_early(files, { pathname, search } = window.location) {
  const hint = attributes => document.head.append(Object.assign(document.createElement('link'), attributes))
  const [, project, page, id] = /^\/(.+?)\/(commits?)(?:\/(.*))?$/.exec(pathname) ?? []
  if (!page) return
  for (const href of files[page] ?? [])
    hint(href.endsWith('.css') ? { rel: 'preload', as: 'style', crossOrigin: 'anonymous', href } : { rel: 'modulepreload', href })
  if (page !== 'commit') return
  const query = new URLSearchParams(search)
  // comparisons between projects are rare: the app asks for them
  if (query.has('new_project') || query.has('ref_project')) return
  // by their hash only: branches and tags are written in several ways
  for (const commit of new Set([id, query.get('reference')]))
    if (/^[0-9a-f]+$/.test(commit ?? ''))
      hint({ rel: 'preload', as: 'fetch', crossOrigin: 'anonymous', href: `/api/v1/commit/${commit}?${new URLSearchParams({ project: decodeURIComponent(project) })}` })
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
      return [{ tag: 'script', injectTo: 'head', children: `(${load_early})(${JSON.stringify(files)})` }]
    },
  },
})
