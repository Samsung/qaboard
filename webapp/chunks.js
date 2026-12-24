// The files the first load comes in. Left alone, the bundler makes a file per set of pages that share a module: the app
// started with ~70 of them, most under 3 kB, and nginx serves HTTP/1.1, where browsers ask for 6 at a time.
// Instead, what index.html loads before it shows anything comes in a few files:
// - vendor*: the libraries. They change when we upgrade them: people keep them in their cache when we deploy
// - main: our code, that the file browser (files.html) never loads
// - shared*: our code that it loads too
// The file browser must not load `main`: it starts the web app when it runs. So what the file browser loads too, at once
// (`-files`) or later, e.g. to show a file (`-viewers`), has its own files. fileBrowserApart() checks it in each build.
// The rest isn't concerned: the bundler splits the pages and viewers loaded on demand, and the file browser's own code.

const LIBRARY = /[\\/]node_modules[\\/]/

/** The modules that `entries` load, with those they load on demand when `dynamic` */
export const reachable = (entries, getModuleInfo, { dynamic = false } = {}) => {
  const seen = new Set(entries)
  for (const id of seen) {
    const info = getModuleInfo(id)
    for (const imported of [...info?.importedIds ?? [], ...dynamic ? info?.dynamicallyImportedIds ?? [] : []])
      seen.add(imported)
  }
  return seen
}

/** The file of a module, null when index.html doesn't load it first: `first`, `at_once` and `later` are what index.html
 * and the file browser load at once, and what the file browser may load */
const chunk_name = (id, { first, at_once, later }) => {
  if (!first.has(id)) return null
  const kind = LIBRARY.test(id) ? 'vendor' : 'shared'
  if (at_once.has(id)) return `${kind}-files`
  if (later.has(id)) return `${kind}-viewers`
  return kind === 'vendor' ? 'vendor' : 'main'
}

// The most shared first: a group also takes what its modules import, unless a group before has it
const NAMES = ['vendor-files', 'vendor-viewers', 'shared-files', 'shared-viewers', 'vendor', 'main']

/** For the bundler's codeSplitting.groups. `app` and `file_browser`: the paths of index.html and files.html */
export const firstLoad = ({ app, file_browser }) => {
  // computed once: a build has all its modules when it names their files
  let loads
  return NAMES.map(name => ({
    debugName: name,
    tags: ['$initial'],
    name: (id, context) => {
      const from = (entry, options) => reachable([entry], module => context.getModuleInfo(module), options)
      loads ??= { first: from(app), at_once: from(file_browser), later: from(file_browser, { dynamic: true }) }
      return chunk_name(id, loads) === name ? name : null
    },
  }))
}

/** Fails the build when the web app or the file browser could load, at once or later, the file that starts the other */
export const fileBrowserApart = () => ({
  name: 'qaboard-file-browser-apart',
  generateBundle(options, bundle) {
    const file_of = module => Object.values(bundle)
      .find(file => file.type === 'chunk' && file.moduleIds.some(id => id.replaceAll('\\', '/').endsWith(module)))?.fileName
    const app = file_of('/src/index.jsx')
    const files = file_of('/src/files/index.jsx')
    if (!app || !files) this.error('chunks.js looks for src/index.jsx and src/files/index.jsx: did they move?')
    const loads = (from, to) => reachable([from], name => ({ importedIds: bundle[name]?.imports, dynamicallyImportedIds: bundle[name]?.dynamicImports }), { dynamic: true }).has(to)
    if (loads(files, app)) this.error(`files.html loads ${app}, which starts the web app in the file browser: see chunks.js`)
    if (loads(app, files)) this.error(`index.html loads ${files}, which starts the file browser in the web app: see chunks.js`)
  },
})
