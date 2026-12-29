# QA-Board's web app
A React single-page app that nginx serves, and the standalone viewers. The rules to follow when you change it are in
[CLAUDE.md](CLAUDE.md).

## Setting up a development environment
- To start a server with sample data and the web app at once: `uv run tests/scripts/dev.py up`, from the top level of the
  repository ([what it needs](../CONTRIBUTING.md#start-a-development-server)).

- Or, for the web app alone, install [Node.js](https://nodejs.org) (22.12 or later). Behind a proxy that rewrites TLS certificates,
  point `NODE_EXTRA_CA_CERTS` to its CA.

- Install the third-party packages and run the application:
```bash
cd webapp
npm install
npm start          # dev server with hot reload, on port 3000
npm test           # unit tests (vitest), in watch mode
npm run lint       # oxlint
npm run typecheck  # tsc
npm run build      # production bundle, in build/
npm run analyze    # production bundle + build/stats.html to see what's inside
npm run e2e        # Playwright smoke tests, on the production build with a mocked API
``` 
By default the application will proxy API requests to *http://localhost:5151*. If you prefer something else (e.g. a development server, the production server...), set

```bash
# bash-style environment variables
export REACT_APP_QABOARD_HOST=http://your-server:port
# proxy just for for /api
export REACT_APP_QABOARD_API_HOST=http://your-server:port
```
(those names come from when we used create-react-app, they are read by *vite.config.js*)

The backend's [README](../backend/README.md) explains how to start the full stack with Docker Compose.

## How does it work?
- The toolchain is [Vite](https://vite.dev) (dev server and bundler), [Vitest](https://vitest.dev) (tests) and [oxlint](https://oxc.rs) (linting). Files with JSX use the `.jsx` extension.
- What is the tech stack?
  * Components: [react](https://react.dev/), function components and hooks, optimized by the [React Compiler](https://react.dev/learn/react-compiler)
  * UI/CSS framework: [blueprint](https://blueprintjs.com)
  * Data from the API: [TanStack Query](https://tanstack.com/query) (caching, deduplication, background refresh), through a small `fetch` client (*src/api/*)
  * What is shown (project, commits compared, batches, filters, views...) is derived from the URL (*src/routing/selection.js*): links can be shared, back/forward work
  * Users' preferences (favorites, private milestones, tuning forms): [zustand](https://zustand.docs.pmnd.rs), saved in localStorage (*src/stores/*)
  * Visualization: we leverage quality libraries like [plotly](https://plotly.com/javascript/), the [Monaco Editor](https://microsoft.github.io/monaco-editor/), or [ThreeJS](https://threejs.org/)...
- What is the entrypoint?
  * *index.html* loads *src/index.jsx*, which renders *src/App.jsx*
  * Pages (*src/routing/routes.js*) and heavy libraries (plotly, monaco) are loaded on demand
  * Different URL routes are mapped to be rendered by different components

## Development
- It's best to install the [React developer tools](https://react.dev/learn/react-developer-tools). In development, the TanStack Query devtools (bottom-left button) show what's fetched and cached.
- Components must follow the [Rules of React](https://react.dev/reference/rules) (pure render, never mutate props or data from queries): the React Compiler relies on it. `REACT_COMPILER_LOG=1 npm run build` lists components it couldn't compile.
- Performance: `npm run build && npm run bench` loads big commits (1000 outputs, 300 commits) in Chromium and reports load times, main-thread blocking, memory and how many components rendered (*e2e/perf/*). Its *startup* part (`npm run bench -- startup`, ~1 min) times first and later visits over an office network and a VPN: there, files and requests that wait for each other cost the most. *chunks.js* says which files the app starts from, *earlyLoad.js* what *index.html* asks for before the app runs. For the API, see *backend/benchmarks/*.
- Long lists render or fetch progressively (*src/components/LoadMore.jsx*): the projects list renders 50 projects at a time, lists of commits fetch pages of 50 (`commitsPagesQuery`; branch pages without a search get up to 1000 commits at once, for their metrics chart), and searching commits happens on the server.

## Main components
- *commitLists/CiCommitList.jsx*: lists the latest commits for a given project
- *commitPage/CiCommitResults.jsx*: lists the outputs for a given commit
- *viewers/OutputCard.jsx*: wraps the output visualizations (images, point clouds, trajectories...)

## Data model
It comes from the backend API (*src/api/queries.js*), is normalized once when fetched (*src/api/normalize.js*), and never modified afterwards.
Hooks in *src/comparison/useComparison.js* combine it with the selection from the URL, e.g. `useComparison()` gives the new/reference commits and their batches, filtered and matched (*src/selectors/batches.js*).

It's `project > commit > batch > output`, with lots of metadata. The server's answers are described in
[`openapi.yaml`](../backend/backend/openapi.yaml), which gives the web app its types (*src/api/schema.d.ts*).


## Contributing
Help is welcome! What's left to do is in [docs/todo/webapp.md](../docs/todo/webapp.md), and how to send a change in
[CONTRIBUTING.md](../CONTRIBUTING.md).
