# webapp/CLAUDE.md
The React web app. Setup, env variables (`REACT_APP_QABOARD_HOST`, default `http://localhost:5151`): `README.md`.
Follow-ups: `docs/todo/webapp.md`. Cross-directory rules ("Change together"): root `CLAUDE.md`.

## Commands
```bash
npm start                    # Vite dev server
npm run build                # production build; npm run preview serves it; npm run analyze adds build/stats.html
npm test -- --run            # Vitest + Testing Library (jsdom); `npm test` watches; `npm test -- isolation` one file
npm run lint                 # oxlint
npm run typecheck            # tsc
npm run e2e                  # Playwright smoke tests (e2e/) on the production build, mocked API: run npm run build first
npm run bench                # performance measurements (Playwright, e2e/perf/)
npm run build:image-viewer   # the image viewer as an npm package, see src/image-viewer/README.md
```

## Stack
React 19 (function components, React Compiler), TanStack Query (server state), Zustand (user preferences), the URL for
what's selected (`src/selection.js`), Blueprint 6, React Router 8, D3, Plotly.js 3, Monaco; Vite 8.
- Popovers: always `<PopoverNext>`, never Blueprint's `<Popover>` (it mis-positions content with React 19).
- Tabs: when the content isn't a `<Tab panel>`, render it in `<TabPanels>` (`components/TabPanels.jsx`): each tab names its
  panel for screen readers. Only `Tab`s go in `<Tabs>`: other controls go next to them. Give each `Tab` a
  `disabled` (`disabled={false}`): without it, ← → skip it (React 19 doesn't apply Blueprint's default).
- Headings: one `h1` per page (its name), then levels by structure without skips; the size is a class (`.qa-h4` looks
  like an h4). `<Heading look={4}>` takes the level where it is (`<HeadingLevel>`, `components/headings.jsx`), and so
  do the titles of `Callout` (from `headings.jsx`) and `NonIdealState` (from `states.jsx`): lint refuses Blueprint's.
- Styles: CSS modules for new code. The props of a styled component that aren't HTML attributes start with `$`
  (`$isExpanded`): styled-components forwards the others to the DOM (`src/__tests__/styledProps.test.js`).
- `REACT_COMPILER_LOG=1 npm run build` lists the components the React Compiler skips.
- Blueprint's icons come with the modules that name them (`blueprintIcons.js`: string literals like `icon="add"`, in
  any expression or map), so they're drawn on the first paint. Name icons in code; a name built at runtime
  (`` `${x}-sign` ``) or read from data loads a moment later. There are no icon fonts.
- A full `npm test -- --run` takes ~3 min on 4 idle cores. `findBy*`/`waitFor` wait up to 5 s (`src/setupTests.js`):
  don't add per-call timeouts. Module-level state outlives a test: zustand stores (the prefs too) are reset
  after each test, and fake timers removed; register a new registry with `resetAfterEachTest` (`src/testState.js`).
  To check that something doesn't happen, don't sleep: `vi.useFakeTimers()` before it, then
  `await act(() => vi.advanceTimersByTimeAsync(1000))`. With `findBy*`/`waitFor`: `{ shouldAdvanceTime: true }`.
  CI runs the tests in a random order: `--sequence.shuffle --sequence.seed=N` reproduces one (`docs/ci.md`).

## Standalone viewers
These import only third-party packages and their own files; the app reaches them only through an adapter, loaded
lazily, and their CSS doesn't leak. Don't import the app from them.
- `src/image-viewer/` (OpenSeadragon; adapted in `src/viewers/images/`: runs, image servers, pixel values, regions of
  interest providers). Checked by `src/image-viewer/__tests__/core.test.js`: other apps install it.
- `src/viewers/benchmarks/`, `flamegraph/`, `parallel/`, `audio/`, `transcript/`, `rerun/`: checked by
  `src/viewers/__tests__/isolation.test.js`. Adapters: `viewers/benchmarks-viewer.jsx`, `flame-graph.jsx`,
  `audio-viewer.jsx`, `transcript-viewer.jsx`, `recording-viewer.jsx`; `OutputViewer.jsx` loads them.
- `src/viewers/rerun/` embeds Rerun's web viewer (`@rerun-io/web-viewer`, pinned: its JS API changes between
  versions) for MCAP and .rrd recordings; `sync.js` (tested without a browser) syncs the time and the 3D cameras of two
  viewers and fixes their blueprints. Its WebAssembly is 75 MB (19 MB gzipped), loaded when a recording shows on screen. Headless
  Chromium needs SwiftShader for it (`e2e/recordings.spec.js`), and Playwright's emulated device scale factor breaks
  its UI: screenshots at 2x need a real one (`docs-media/standins/make.py`).
- `src/viewers/junit/JunitReport.jsx` is standalone too; its adapter, `JunitViewer.jsx`, is next to it.
- **The app of `qa mcp`** (`src/mcp-app/`) shows them and the image viewer in chat clients (MCP Apps), with views of
  its own (a comparison, metrics over commits, a text diff). Images stream from QA-Board with a token for them only
  (`images.jsx`; the viewer's `{ iiif, headers }`), else they are the ones sent to the chat. It is built apart, as one HTML file with everything in it
  (`npm run build:mcp-app`, which `npm run build` runs: `build/mcp-app.html`, served next to the web app; `qa mcp`
  asks the server for it). The build fails when a file of the web app gets in the bundle: it imports only its own
  files and the standalone viewers. Results are data of any shape, written by whoever sent them, maybe by a `qa`
  of another version: render them as text (`text()` in `format.js`), never as HTML.
  Checked in a real host, in CI's `webapp` job: `tests/mcp_app/README.md`. Design: `docs/rfcs/mcp-server.md`.
- Their Python counterparts are standalone too (`qaboard/CLAUDE.md`). Parsers shared with Python (benchmarks, series,
  media): root `CLAUDE.md`, "Change together".

## Playgrounds
`npm start`, then open these pages (each is `webapp/<name>.html`), with generated data:

| Page | Shows |
|---|---|
| `/image-viewer.html` (`?images=5`) | The image viewer alone; with N images, the tiles compared with an anchor |
| `/junit-viewer.html?tests=50000` | JUnit test reports (`src/viewers/junit/`) |
| `/benchmark-viewer.html?benchmarks=5000` | Benchmarks (`src/viewers/benchmarks/`) |
| `/flame-graph-viewer.html?stacks=300000` | Flame graphs: a new and a reference profile that differ in known ways (`flamegraph/generate.js`) |
| `/parallel-coordinates.html?rows=2000&columns=30` | Tuning analysis' parallel coordinates (`src/viewers/parallel/`) |
| `/logged-media.html?steps=200&keys=12&shuffle=1` | The card's **Logged media** (`src/viewers/media/`) |
| `/audio-viewer.html` | The audio viewer (`src/viewers/audio/`) |
| `/video-viewer.html` (`?single`, `?dark`, `?width=600`, `?offline`) | The video viewer (`src/viewers/videos/`) on the e2e tests' videos, with made-up server answers |
| `/transcript-viewer.html?turns=40&samples=20` | Conversations with LLMs against a reference (`src/viewers/transcript/`) |
| `/recording-viewer.html` (`?single=1`, `?time=end&camera=above`, `?dark=1`) | Robotics recordings in the Rerun viewer, on `tests/fixtures/recordings/` (`src/viewers/rerun/`) |
| `/metrics-table.html?runs=2000&metrics=30` | The commit page's Metrics table and Metrics diff |
| `/trends.html?commits=100&tests=20000&benchmarks=600` | Trends: tests and benchmarks over a branch's commits (`src/trends/`) |

## Where things are
- **The commit page's views** (`?selected_views=`): `src/views.js` is the one registry of their id, name, icon, hint
  and whether the header shows the references; the sidebar, the page's titles and the tab's title read it. Ids are
  named like the views (`visualizations`, `output-files`, `test-lists`...); `normalize_view` reads the older ones
  (`output-list`, `bit-accuracy`, `groups`...) from URLs, qaboard.yaml and saved preferences: write new ids only.
  The `qa` CLI and the backend still build links with the older ids, which every server knows.
- **Batch names**: `batch_name()` in `utils.js` (and `pretty_label`, with the user of local batches). The CI's
  batch is called `default`, its label, never "CI batch"; a small CI tag can say the CI ran it.
- **Trends** (`src/trends/`, standalone, prototype; checked by `src/trends/__tests__/isolation.test.js`): tests and
  benchmarks on the Trends page (formerly History, `/trends`; `/history` still works) and in a card above a branch's
  commits, drawn from the metrics' definitions (`group`, `aggregation`, `part_of`, `intent`: `qaboard/metrics.py`, set
  by `junit_metrics` and `benchmark_metrics`). Adapter: `src/CommitsTrends.jsx`; its requests use `src/metricGroups.js`.
- **Several references**: the commit page's header (`components/ComparisonHeader.jsx`) has a row per result, each
  saying why it's there (`comparison/provenance.js`). The results shown (new, then the references ticked: `together` in
  `src/selection.js`) and their one anchor ⚓ (`base` there: the reference compared, or new) are computed once,
  `useComparison().sides` (`src/comparison/sides.js`): the header, the image viewer's tiles (`image-viewer/tiles.jsx`,
  `grid.js`, `comparePanel.jsx`), the run cards' line and matrices (`comparison/RunComparison.jsx`), the Metrics table's
  columns and the header's match counts read them; don't decide who is shown, the anchor or a reference's run anywhere
  else. A file picked in the image viewer's **vs** menu, of new or of a reference shown, is one more tile: it never
  replaces a side. Summary, Diff and the two-sided viewers keep the compared reference. The UI and docs say "anchor", never "base".
- **Flame graphs**: the formats read are in `viewers/flamegraph/formats.js`; `qaboard/flamegraphs.py` converts
  `perf script` and pprof.
- **Tuning analysis**: `components/tuning/TuningAnalysis.jsx`: `OptimizationReport.jsx` for `qa optimize` batches,
  `TuningReport.jsx` for the others (logic in `optimization.js`, `analysis.js`; explanations in `learn.jsx`).
  `ParallelCoordinatesPlot.jsx` loads `viewers/parallel/` lazily (canvas, no Plotly).
- **By parameters** (`?by_parameters=1` on Visualizations): `components/tuning/ParameterCards.jsx`, one card per test
  with a slider per parameter; the card stays, only its run changes (`keep_files` keeps the previous run's file list
  while the next one loads, so the image viewer keeps its zoom). Grouping and the closest run: `explore.js`, on
  `analysis.js`'s parameter sets; settings that describe the input (crops, ROIs, per-image command lines) are part of
  the test, not parameters (`input_like` there; `params_to_run` leaves them out of what Tuning analysis' Run buttons
  fill the form with). The tuning banner on every view of the results, Tuning analysis' header and its Test by test link to it.
- **Run tests / tuning**: `components/tuning/forms.jsx`. The values to try have one model (`model.js`: rows
  `{key, mode, values}`, to and from the text and the server's `tuning_search`, run counts); `values.js` reads what
  people type (an unused `description` argument, for parameters projects will describe); `code.js` runs the JavaScript people
  write instead (helpers, errors), in a worker stopped after 2 s, with an opaque origin: no session (`code_runner.js`); `registers.js` is one site's
  register paste (only real pastes of `key=value` lines), kept apart; `prefill.js` is the one way to fill the form (previous batch, Run again, Tuning
  analysis, a run's parameters, links with `?prefill=`: `prefill_link.js` checks them, `LinkPrefill.jsx` applies
  them). `BatchPicker.jsx` is the field of batches to run (finding them as people type: `batchSearch.js`), `BatchesForThisRun.jsx` sends changed definitions for one run
  (`batches_files`). The previous form is `LegacyTuningForm.jsx`, chosen in `FormVersion.jsx` (usage
  events `tuning_form_feedback`): don't add features to it, remove it once nobody chooses it.
- **Transcripts** (conversations with LLMs): `viewers/transcript/`: `parse.js` reads Inspect's JSON logs and chat
  messages into one shape (Inspect's words: sample, epoch, scores), `diff.js` aligns two conversations. Tested on real
  Inspect logs (`tests/fixtures/transcripts/`). Plan: `docs/evals-and-reviews-plan.md`.
- **Volumes** (NIfTI): `viewers/volume/`: `nifti.js` reads the files (tested on what nibabel writes,
  `tests/fixtures/volumes/`), `slices.js` has the slices' colors, outlines and geometry, `pane.js` draws them.
- **Logged media**: reads the index `qaboard/media.py` writes (*media.jsonl*, *media/*). Design: `docs/design/logged-media.md`.
- **Metrics table / Diff**: `components/tables.jsx`, `components/metricsTable/`.
- **The current run** of the commit page (`?run=`): `src/currentRun.js` has it, the runs shown in their order, next and
  previous, open and close. Views say which runs they show (`useShownRuns`) and mark their elements with `data-run`;
  don't keep a current run or an order anywhere else. The run pane (`components/runPane/`) shows its outputs: its keys
  are in `keys.js` (`j` and `k`, for every view: `src/attention/runKeys.js`, and the run cards': `viewers/runCards.js`), its room next to the View options in `layout.js`, the run in `useRunPane.js`. Rows open their run
  where `OpensRunsContext` has a value (`metricsTable/openRuns.jsx`). Design: `docs/design/exploring-runs.md`.
- **Layouts of the runs** in Visualizations (Cards, Sheet, Tiles, Rows): `src/layouts/`. `layout.js` says which one shows
  (`?layout=`, else the preference `runsLayout`) and where each makes sense; images ask `useContactSheet()`. Tiles and
  rows render by the thousand: no component that measures itself, like Blueprint's `Tag` or `Text`.
- **Local changes** of a run: `components/LocalChanges/`.
- **Agents** of a project (`qa agent run`) and the CI workflow that runs batches when none runs: `access/Agents.jsx`, on
  the Access page; the tuning form's **Run on** reads them with `agents.js`.
- **Server paths** (copy a folder's path, its Windows path) only through `useSharedPaths()` (`hooks.js`) and the
  copy-folder components (`components/logs/DirectoryActions.jsx`): where people don't open the server's folders, links.
- **File types** the viewers recognize: `viewers/fileTypes.js`.
- **Runs** (`src/runs/`, `/<project>/runs/<experiment>`): a project's runs across commits, by experiment (batch labels
  without `@user| `, nested by slashes: `tree.js`). The URL is the state (`state.js`; `qaboard/results.py` `_runs_page`
  reads the same keys), runs are named by their public id there (`api.js`). The plots share `viewers/series/plots.jsx`
  and `comparison.js` with the Summary's comparison; the run panel's files, configuration and links: `files.js`,
  `RunDetails.jsx`. Server: `backend/backend/api/runs.py`, `runs_list.py`. Plan: `docs/rfcs/python-sdk-runs-follow-ups.md`.

## Release notes ("What's new")
- Code: `src/releaseNotes/` (popup, panel, links). Vite reads `website/release-notes/*.md` when it builds, serves or
  tests (`releaseNotes.js`, imported as `virtual:release-notes`): nothing to generate. So the frontend image is built
  from the repo root (`Dockerfile`). `npm start` reloads on a note change; `QABOARD_RELEASE_NOTES_DRAFTS=1 npm start`
  shows drafts. Writing notes: `website/CLAUDE.md`.
- The popup is off with `npm start`, so it doesn't cover the page when you drive the app; `QABOARD_RELEASE_NOTES_POPUP=1
  npm start` turns it on. On a production build (`npm run preview`, e2e, a deployed server) it pops up: mark notes seen
  first, as the e2e tests do: `localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31')` (Playwright:
  `page.addInitScript`).
