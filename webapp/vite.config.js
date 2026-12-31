/// <reference types="vitest/config" />
import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineConfig, searchForWorkspaceRoot } from 'vite'
import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import babel from '@rolldown/plugin-babel'
import { visualizer } from 'rollup-plugin-visualizer'
import { sentryVitePlugin } from '@sentry/vite-plugin'
import { releaseNotes } from './releaseNotes.js'
import { with_narrow_window_query } from './src/narrowWindow.js'
import { blueprintIcons } from './blueprintIcons.js'
import { fileBrowserApart, firstLoad } from './chunks.js'
import { earlyLoad } from './earlyLoad.js'

// The JSON schemas of qaboard.yaml and the batch files, shared with the `qa` package and the docs website
const schemas = fileURLToPath(new URL('../qaboard/schemas', import.meta.url))
// the recording viewer's playground opens the fixtures' recordings (src/viewers/rerun/playground.jsx)
const recordings = fileURLToPath(new URL('../tests/fixtures/recordings', import.meta.url))

// Where the development server relays API/data requests. The variable names predate Vite, we keep them.
// By default we assume you run QA-Board on localhost
const QABOARD_SERVER_URL = process.env.REACT_APP_QABOARD_HOST || 'http://localhost:5151'
// the api server doesn't serve the static content
const QABOARD_API_HOST = process.env.REACT_APP_QABOARD_API_HOST || QABOARD_SERVER_URL

// changeOrigin rewrites the Host header: the backend checks that the Origin of cookie-authenticated writes is our own
// host, so we send the original one in X-Forwarded-Host (xfwd, which also sets X-Forwarded-For/Proto/Port)
const proxy = {
  '^/api/': { target: QABOARD_API_HOST, changeOrigin: true, xfwd: true },
  '^/s/': { target: QABOARD_SERVER_URL, changeOrigin: true },
  '^/iiif/': { target: QABOARD_SERVER_URL, changeOrigin: true },
  '^/docs/': { target: QABOARD_SERVER_URL, changeOrigin: true },
  // OAuth's metadata, and the remote MCP server (`tests/scripts/dev.py up --mcp`): the app's URL is the OAuth issuer
  '^/\\.well-known/oauth-': { target: QABOARD_SERVER_URL, changeOrigin: true, xfwd: true },
  '^/mcp$': { target: QABOARD_SERVER_URL, changeOrigin: true, xfwd: true },
}

// Sentry's release: the version of the image, e.g. the commit it was built from (see Dockerfile)
const release = process.env.QABOARD_VERSION || process.env.SENTRY_RELEASE || null
// With a token, the build uploads the source maps to Sentry (for readable stack traces), then deletes them
// so that they're not served. SENTRY_ORG, SENTRY_PROJECT and, for a self-hosted Sentry, SENTRY_URL say where.
const sentry_upload = !!process.env.SENTRY_AUTH_TOKEN
const sentry = () => sentry_upload && sentryVitePlugin({
  authToken: process.env.SENTRY_AUTH_TOKEN,
  org: process.env.SENTRY_ORG || undefined,
  project: process.env.SENTRY_PROJECT || undefined,
  url: process.env.SENTRY_URL || undefined,
  // Don't report the plugin's own errors and usage to sentry.io
  telemetry: false,
  release: {
    name: release ?? undefined,
    // The SDK gets the release from import.meta.env.QABOARD_RELEASE
    inject: false,
    // There is no git checkout in the docker build
    setCommits: false,
  },
  sourcemaps: { filesToDeleteAfterUpload: ['./build/**/*.map'] },
  // A Sentry server that's down or misconfigured doesn't fail the build: we only lose readable stack traces
  errorHandler: err => console.warn(`WARNING: could not upload the source maps to Sentry: ${err}`),
})

// The pages Vite builds, as the bundler names them (chunks.js)
const page = name => fileURLToPath(new URL(`./${name}`, import.meta.url))

// The icons that the app's modules name come with them (blueprintIcons.js)
const src = fileURLToPath(new URL('./src/', import.meta.url))
const has_icons = id => id.startsWith(src) && /\.[jt]sx?$/.test(id)

const compiler_logger = {
  logEvent(filename, event) {
    if (event.kind === 'CompileError' || event.kind === 'CompileSkip')
      console.log(`[react-compiler] ${event.kind} ${filename}:${event.fnLoc?.start?.line ?? ''} ${event.detail?.reason ?? event.reason ?? ''}`)
  },
}

// In production nginx serves files.html for the folders under /s/ (services/nginx/snippets/qaboard-files.conf),
// we do the same here, so the file browser can be developed with `npm start`. Also for users' HTML, SVG and XML opened
// in a tab (QABOARD_FRAME_HTML, conf.d/qaboard-files.conf), which the file page frames
const USER_PAGES = /\.(html?|shtml|xhtml|xml|svgz?|atom|rss|kml|xspf)$/i
const fileBrowser = () => {
  const middleware = (req, res, next) => {
    const [pathname, search = ''] = req.url.split('?')
    const query = new URLSearchParams(search)
    const isFolder = pathname.startsWith('/s/') && pathname.endsWith('/')
    if (isFolder && (req.headers.accept ?? '').includes('text/html') && !query.has('view'))
      req.url = '/files.html'
    else if (pathname.startsWith('/s/') && USER_PAGES.test(pathname) && req.headers['sec-fetch-dest'] === 'document' && !query.has('download'))
      req.url = '/files.html'
    next()
  }
  return {
    name: 'qaboard-file-browser',
    configureServer: server => { server.middlewares.use(middleware) },
    configurePreviewServer: server => { server.middlewares.use(middleware) },
  }
}

// The app of `qa mcp` is built apart (vite.mcp-app.config.js) into build/mcp-app.html, and `qa mcp` asks the server
// for it: with `npm start`, served from there once built (npm run build:mcp-app)
const mcpApp = () => ({
  name: 'qaboard-mcp-app',
  configureServer: server => {
    for (const [file, type] of [['mcp-app.html', 'text/html'], ['mcp-app-plotly.js', 'text/javascript']]) {
      server.middlewares.use(`/${file}`, (req, res, next) => {
        const built = fileURLToPath(new URL(`./build/${file}`, import.meta.url))
        if (!existsSync(built)) return next()
        res.setHeader('Content-Type', type)
        res.end(readFileSync(built))
      })
    }
  },
})

// index.html collapses the sidebar on narrow windows before the first paint, with the app's own query
const narrowWindow = () => ({
  name: 'qaboard-narrow-window',
  transformIndexHtml: { order: 'pre', handler: with_narrow_window_query },
})

export default defineConfig(({ mode }) => ({
  plugins: [
    react(),
    narrowWindow(),
    earlyLoad(),
    // Automatic memoization of components and hooks https://react.dev/learn/react-compiler
    // Components that break the Rules of React are skipped: `REACT_COMPILER_LOG=1 npm run build` lists them.
    babel({ presets: [reactCompilerPreset({ logger: process.env.REACT_COMPILER_LOG ? compiler_logger : undefined })] }),
    fileBrowser(),
    mcpApp(),
    // the release notes, from website/release-notes/
    releaseNotes(),
    blueprintIcons({ include: has_icons }),
    fileBrowserApart(),
    // npm run analyze => build/stats.html
    mode === 'analyze' && visualizer({ filename: 'build/stats.html', gzipSize: true }),
    // Last, to upload the final source maps
    sentry(),
  ],
  resolve: {
    alias: [
      { find: 'qaboard-schemas', replacement: schemas },
    ],
  },
  define: {
    // Not in the tests: they'd depend on the shell's environment (e.g. QABOARD_VERSION set by an .envrc)
    'import.meta.env.QABOARD_RELEASE': JSON.stringify(mode === 'test' ? '' : release ?? ''),
    // With `npm start` the release notes don't pop up: they'd get in the way of development (and of agents
    // driving the app). They still open from the sidebar. `QABOARD_RELEASE_NOTES_POPUP=1 npm start` to work on them.
    'import.meta.env.QABOARD_RELEASE_NOTES_POPUP': JSON.stringify(mode !== 'development' || !!process.env.QABOARD_RELEASE_NOTES_POPUP),
  },
  server: {
    port: 3000,
    strictPort: true,
    host: process.env.HOST,
    // In docker the app is reached via the container's hostname
    allowedHosts: process.env.DANGEROUSLY_DISABLE_HOST_CHECK === 'true' ? true : undefined,
    watch: { usePolling: process.env.CHOKIDAR_USEPOLLING === 'true' },
    proxy,
    // the schemas are outside of webapp/
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), schemas, recordings] },
  },
  // The Rerun viewer finds its WebAssembly next to its module (new URL(..., import.meta.url)): not when pre-bundled
  optimizeDeps: { exclude: ['@rerun-io/web-viewer'] },
  preview: { port: 3000, proxy },
  build: {
    // nginx serves this folder, see Dockerfile
    outDir: 'build',
    // When we upload them to Sentry, the bundles don't link to the source maps, that we delete
    sourcemap: sentry_upload ? 'hidden' : true,
    // plotly, monaco and three are big but lazy-loaded
    chunkSizeWarningLimit: 5000,
    rollupOptions: {
      input: {
        main: 'index.html',
        // the file browser, see src/files/
        files: 'files.html',
      },
      // The icons the app's code names, with their paths (blueprintIcons.js): those of the modules the pages load first
      // in a chunk, the others in another. Else each icon shared by lazy chunks would be a chunk, hundreds of requests
      output: {
        codeSplitting: {
          groups: [
            { name: 'blueprint-icons', test: /^\0virtual:blueprint-icon\//, tags: ['$initial'] },
            { name: 'blueprint-icons-lazy', test: /^\0virtual:blueprint-icon\// },
            // The others, for names that come from data: by size and first letter, not thousands of files
            { name: id => `blueprint-icons-${/(\d+)px[\\/]paths[\\/](.)/.exec(id)?.slice(1).join('-')}`, test: /@blueprintjs[\\/]icons[\\/]lib[\\/]esm[\\/]generated[\\/]\d+px[\\/]paths[\\/](?!index\.js)/ },
            // The rest of what the pages load first, in a few files (chunks.js)
            ...firstLoad({ app: page('index.html'), file_browser: page('files.html') }),
          ],
        },
      },
    },
  },
  worker: { format: 'es' },
  test: {
    environment: 'jsdom',
    // e2e/ has the playwright tests
    include: ['src/**/*.test.{js,jsx,ts,tsx}'],
    globals: true,
    // it loads web-worker, whose version for node takes vitest's threads for its own: the tests mock it, inside geotiff too
    server: { deps: { inline: ['geotiff'] } },
    setupFiles: ['./src/setupTests.js'],
    // above the 5 s of findBy*/waitFor (src/setupTests.js), so that a test with a few of them fits under load
    testTimeout: 20_000,
    reporters: process.env.CI ? ['default', 'junit'] : ['default'],
    outputFile: { junit: 'junit.xml' },
    // By default vitest starts one worker per core (minus one). CI hosts (LSF, shared runners) see all the
    // machine's cores, not the job's slots: dozens of jsdom workers ran out of the job's memory limit.
    // 4 workers peak under 2GB with --coverage. VITEST_MAX_WORKERS overrides it.
    maxWorkers: process.env.CI ? 4 : undefined,
    // Worker threads, not child processes: each test file starts a worker (isolation), and threads start faster.
    // The whole suite: 194 s instead of 233 s on 4 cores. (isolate: false would save more, but tests share module mocks.)
    pool: 'threads',
    coverage: {
      provider: 'v8',
      // not the markdown, css, json... files in src/: they can't be parsed as code
      include: ['src/**/*.{js,jsx,ts,tsx}'],
      exclude: ['src/**/__tests__/**', 'src/**/*.test.{js,jsx,ts,tsx}'],
      reporter: ['text-summary', 'cobertura'],
    },
  },
}))
